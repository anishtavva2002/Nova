"""Explicit, repeatable migration from Nova's legacy SQLite stores into NMG.

The migrator is opt-in. Legacy databases are read-only inputs and are never
modified or deleted.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from nova.intelligence import IntelligenceStore
from nova.knowledge.protected import ProtectedMemoryService
from nova.memory import MemoryStore


class LegacyMemoryMigrator:
    """Copy legacy notes, tasks and approved facts into NMG without deleting originals."""

    def __init__(
        self,
        knowledge: ProtectedMemoryService,
        memory_store: MemoryStore,
        intelligence_store: IntelligenceStore | None = None,
    ) -> None:
        self.knowledge = knowledge
        self.memory_store = memory_store
        self.intelligence_store = intelligence_store
        self._initialize_ledger()

    def _initialize_ledger(self) -> None:
        with sqlite3.connect(self.knowledge.path) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS kg_migration_ledger (
                    migration_key TEXT PRIMARY KEY,
                    source_kind TEXT NOT NULL,
                    source_record_id TEXT NOT NULL,
                    target_node_id TEXT,
                    target_fact_ids TEXT NOT NULL DEFAULT '',
                    migrated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)

    def _already_migrated(self, key: str) -> bool:
        with sqlite3.connect(self.knowledge.path) as db:
            return db.execute(
                "SELECT 1 FROM kg_migration_ledger WHERE migration_key=?", (key,)
            ).fetchone() is not None

    def _record_migration(
        self, key: str, kind: str, record_id: str, node_id: str, fact_ids: list[str]
    ) -> None:
        with sqlite3.connect(self.knowledge.path) as db:
            db.execute(
                """INSERT OR IGNORE INTO kg_migration_ledger
                   (migration_key, source_kind, source_record_id, target_node_id, target_fact_ids)
                   VALUES (?, ?, ?, ?, ?)""",
                (key, kind, str(record_id), node_id, ",".join(fact_ids)),
            )

    @staticmethod
    def _timestamp(value: str | None) -> str | None:
        if not value:
            return None
        from datetime import UTC, datetime

        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(UTC).isoformat()

    @staticmethod
    def _read_rows(path, query: str) -> list[sqlite3.Row]:
        # Open source databases read-only; migration must never mutate legacy data.
        uri = f"{path.resolve().as_uri()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as db:
            db.row_factory = sqlite3.Row
            return db.execute(query).fetchall()

    def _migrate_record(
        self, *, key: str, kind: str, record_id: str, node_type: str,
        node_name: str, metadata: dict[str, Any],
        predicate_values: list[tuple[str, str, str | None]],
        source_type: str, trust_level: str,
    ) -> bool:
        if self._already_migrated(key):
            return False
        source_id = self.knowledge.add_source(
            source_type, source_reference=key, trust_level=trust_level
        )
        node_id = self.knowledge.upsert_node(
            node_type, node_name, sensitivity="internal", metadata=metadata
        )
        fact_ids: list[str] = []
        for predicate, value, valid_from in predicate_values:
            if value:
                fact_ids.append(self.knowledge.add_fact(
                    node_id, predicate, value, source_id=source_id,
                    confidence=1.0, sensitivity="internal",
                    valid_from=self._timestamp(valid_from),
                ))
        self._record_migration(key, kind, record_id, node_id, fact_ids)
        return True

    def run(self, *, dry_run: bool = True) -> dict[str, Any]:
        """Preview or perform migration. The default is a non-mutating dry run."""
        report: dict[str, Any] = {
            "dry_run": dry_run,
            "notes": {"found": 0, "migrated": 0, "already_migrated": 0, "skipped": 0},
            "tasks": {"found": 0, "migrated": 0, "already_migrated": 0, "skipped": 0},
            "intelligence_facts": {
                "found": 0, "migrated": 0, "already_migrated": 0, "skipped": 0
            },
        }

        notes = self._read_rows(
            self.memory_store.database_path,
            "SELECT id, content, created_at FROM notes ORDER BY id",
        )
        report["notes"]["found"] = len(notes)
        for row in notes:
            key = f"legacy:notes:{row['id']}"
            if self._already_migrated(key):
                report["notes"]["already_migrated"] += 1
                continue
            if dry_run:
                report["notes"]["migrated"] += 1
                continue
            try:
                changed = self._migrate_record(
                    key=key, kind="note", record_id=str(row["id"]),
                    node_type="document", node_name=f"Legacy note #{row['id']}",
                    metadata={"legacy_store": "MemoryStore", "legacy_id": row["id"]},
                    predicate_values=[("content", row["content"], row["created_at"])],
                    source_type="legacy_memory_note", trust_level="user",
                )
                report["notes"]["migrated" if changed else "already_migrated"] += 1
            except (ValueError, PermissionError):
                report["notes"]["skipped"] += 1

        tasks = self._read_rows(
            self.memory_store.database_path,
            "SELECT id, content, status, created_at, completed_at FROM tasks ORDER BY id",
        )
        report["tasks"]["found"] = len(tasks)
        for row in tasks:
            key = f"legacy:tasks:{row['id']}"
            if self._already_migrated(key):
                report["tasks"]["already_migrated"] += 1
                continue
            if dry_run:
                report["tasks"]["migrated"] += 1
                continue
            values = [
                ("content", row["content"], row["created_at"]),
                ("status", row["status"], row["completed_at"] or row["created_at"]),
            ]
            if row["completed_at"]:
                values.append(("completed_at", row["completed_at"], row["completed_at"]))
            try:
                changed = self._migrate_record(
                    key=key, kind="task", record_id=str(row["id"]),
                    node_type="task", node_name=f"Legacy task #{row['id']}",
                    metadata={"legacy_store": "MemoryStore", "legacy_id": row["id"]},
                    predicate_values=values, source_type="legacy_memory_task",
                    trust_level="user",
                )
                report["tasks"]["migrated" if changed else "already_migrated"] += 1
            except (ValueError, PermissionError):
                report["tasks"]["skipped"] += 1

        if self.intelligence_store is not None:
            rows = self._read_rows(
                self.intelligence_store.path,
                """SELECT id, key, value, category, confidence, source, updated_at
                   FROM facts ORDER BY id""",
            )
            report["intelligence_facts"]["found"] = len(rows)
            for row in rows:
                key = f"legacy:intelligence_facts:{row['id']}"
                if self._already_migrated(key):
                    report["intelligence_facts"]["already_migrated"] += 1
                    continue
                if dry_run:
                    report["intelligence_facts"]["migrated"] += 1
                    continue
                trust = "approved" if row["source"] == "user-approved" else "untrusted"
                try:
                    changed = self._migrate_record(
                        key=key, kind="intelligence_fact", record_id=str(row["id"]),
                        node_type="concept", node_name=f"Legacy fact: {row['key']}"[:300],
                        metadata={
                            "legacy_store": "IntelligenceStore",
                            "legacy_id": row["id"],
                            "category": row["category"],
                            "legacy_source": row["source"][:80],
                        },
                        predicate_values=[
                            ("value", row["value"], row["updated_at"]),
                            ("category", row["category"], row["updated_at"]),
                        ],
                        source_type="legacy_intelligence_fact", trust_level=trust,
                    )
                    report["intelligence_facts"][
                        "migrated" if changed else "already_migrated"
                    ] += 1
                except (ValueError, PermissionError):
                    report["intelligence_facts"]["skipped"] += 1
        return report
