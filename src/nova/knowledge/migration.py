"""Explicit, validated migration from Nova's legacy SQLite stores into NMG.

Legacy databases are read-only inputs. Each target record and its migration
ledger entry are committed in one SQLite transaction.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from nova.intelligence import IntelligenceStore
from nova.knowledge.protected import ProtectedMemoryService
from nova.memory import MemoryStore


class LegacyMemoryMigrator:
    """Copy legacy notes, tasks and intelligence facts without deleting originals."""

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

    @staticmethod
    def _timestamp(value: str | None) -> str:
        """Require a real timezone-aware source timestamp; never substitute now."""
        from datetime import UTC, datetime

        if not isinstance(value, str) or not value.strip():
            raise ValueError("Legacy timestamp is missing.")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Legacy timestamp is not valid ISO-8601.") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("Legacy timestamp must include a timezone.")
        return parsed.astimezone(UTC).isoformat()

    @staticmethod
    def _read_rows(path: str | Path, query: str) -> list[sqlite3.Row]:
        """Read legacy stores in SQLite read-only mode."""
        uri = f"{Path(path).expanduser().resolve().as_uri()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as db:
            db.row_factory = sqlite3.Row
            return db.execute(query).fetchall()

    def _process(
        self,
        *,
        report: dict[str, Any],
        section: str,
        key: str,
        kind: str,
        record_id: str,
        source_type: str,
        trust_level: str,
        node_type: str,
        node_name: str,
        metadata: dict[str, Any],
        facts: list[tuple[str, str, str | None, float]],
        dry_run: bool,
    ) -> None:
        if self._already_migrated(key):
            report[section]["already_migrated"] += 1
            return
        try:
            prepared = [
                (predicate, value, self._timestamp(timestamp), confidence)
                for predicate, value, timestamp, confidence in facts
                if value is not None and str(value).strip()
            ]
            args = {
                "source_type": source_type,
                "source_reference": key,
                "trust_level": trust_level,
                "node_type": node_type,
                "node_name": node_name,
                "metadata": metadata,
                "facts": prepared,
            }
            if dry_run:
                self.knowledge.validate_legacy_record(**args)
                report[section]["migrated"] += 1
                return

            _, _, already = self.knowledge.import_legacy_record(
                migration_key=key,
                source_kind=kind,
                source_record_id=str(record_id),
                **args,
            )
            report[section]["already_migrated" if already else "migrated"] += 1
        except (ValueError, PermissionError):
            report[section]["skipped"] += 1

    def run(self, *, dry_run: bool = True) -> dict[str, Any]:
        """Validate a preview by default, or atomically migrate each valid record."""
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
            self._process(
                report=report, section="notes", key=key, kind="note",
                record_id=str(row["id"]), source_type="legacy_memory_note",
                trust_level="user", node_type="document",
                node_name=f"Legacy note #{row['id']}",
                metadata={"legacy_store": "MemoryStore", "legacy_id": row["id"]},
                facts=[("content", row["content"], row["created_at"], 1.0)],
                dry_run=dry_run,
            )

        tasks = self._read_rows(
            self.memory_store.database_path,
            "SELECT id, content, status, created_at, completed_at FROM tasks ORDER BY id",
        )
        report["tasks"]["found"] = len(tasks)
        for row in tasks:
            key = f"legacy:tasks:{row['id']}"
            facts = [
                ("content", row["content"], row["created_at"], 1.0),
                ("status", row["status"], row["completed_at"] or row["created_at"], 1.0),
            ]
            if row["completed_at"]:
                facts.append(("completed_at", row["completed_at"], row["completed_at"], 1.0))
            self._process(
                report=report, section="tasks", key=key, kind="task",
                record_id=str(row["id"]), source_type="legacy_memory_task",
                trust_level="user", node_type="task",
                node_name=f"Legacy task #{row['id']}",
                metadata={"legacy_store": "MemoryStore", "legacy_id": row["id"]},
                facts=facts, dry_run=dry_run,
            )

        if self.intelligence_store is not None:
            rows = self._read_rows(
                self.intelligence_store.path,
                """SELECT id, key, value, category, confidence, source, updated_at
                   FROM facts ORDER BY id""",
            )
            report["intelligence_facts"]["found"] = len(rows)
            for row in rows:
                key = f"legacy:intelligence_facts:{row['id']}"
                trust = "approved" if row["source"] == "user-approved" else "untrusted"
                confidence = float(row["confidence"])
                self._process(
                    report=report, section="intelligence_facts", key=key,
                    kind="intelligence_fact", record_id=str(row["id"]),
                    source_type="legacy_intelligence_fact", trust_level=trust,
                    node_type="concept",
                    node_name=f"Legacy fact: {row['key']}"[:300],
                    metadata={
                        "legacy_store": "IntelligenceStore",
                        "legacy_id": row["id"],
                        "category": row["category"],
                        "legacy_source": str(row["source"])[:80],
                    },
                    facts=[
                        ("value", row["value"], row["updated_at"], confidence),
                        ("category", row["category"], row["updated_at"], confidence),
                    ],
                    dry_run=dry_run,
                )
        return report
