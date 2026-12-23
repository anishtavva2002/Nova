"""SQLite-backed persistence for Nova's unified memory graph.

The graph is deliberately data-only: callers must enforce their own capability
checks before reading or writing. Stored memories never confer permissions.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator

from nova.knowledge.models import MemoryFact, MemoryNode, MemoryRelationship

_SCHEMA_VERSION = 1
_NODE_TYPES = {
    "person", "project", "repository", "file", "task", "technology",
    "concept", "organization", "workflow", "event", "document",
}
_SENSITIVITY = {"public", "internal", "private", "restricted"}
_SENSITIVITY_RANK = {"public": 0, "internal": 1, "private": 2, "restricted": 3}
_TRUST = {"user", "approved", "tool", "inferred", "untrusted"}
_RELATION = {
    "BELONGS_TO", "USES", "DEPENDS_ON", "CREATED_BY", "RELATED_TO",
    "REPLACES", "BLOCKED_BY", "DECIDED_IN", "REFERENCES", "HAS_TASK",
}
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:api[_-]?key|access[_-]?token|secret|password)\s*[:=]\s*[^\s]{8,}"),
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _clean(value: str, label: str, maximum: int = 500) -> str:
    value = " ".join(value.strip().split())
    if not value or len(value) > maximum:
        raise ValueError(f"{label} must contain 1–{maximum} characters.")
    return value


def _check_confidence(value: float) -> float:
    value = float(value)
    if not 0.0 <= value <= 1.0:
        raise ValueError("Confidence must be between 0 and 1.")
    return value


def _check_secret(value: str) -> None:
    if any(pattern.search(value) for pattern in _SECRET_PATTERNS):
        raise ValueError("Possible credential detected; store a credential-provider reference instead.")


def _check_timestamp(value: str, label: str) -> str:
    """Accept timezone-aware ISO-8601 timestamps and normalize them to UTC."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a valid ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label} must include a timezone.")
    return parsed.astimezone(UTC).isoformat()


class KnowledgeGraph:
    """Small, bounded, provenance-aware memory graph stored in SQLite."""

    def __init__(self, database_path: str | Path, *, busy_timeout: float = 5.0) -> None:
        raw_path = str(database_path)
        if raw_path == ":memory:":
            raise ValueError("Use a file-backed SQLite path so connections share one durable store.")
        self.path = Path(database_path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.busy_timeout = max(0.1, min(float(busy_timeout), 30.0))
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=self.busy_timeout)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(f"PRAGMA busy_timeout={int(self.busy_timeout * 1000)}")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS kg_schema (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS kg_sources (
                    id TEXT PRIMARY KEY,
                    source_type TEXT NOT NULL,
                    source_reference TEXT,
                    trust_level TEXT NOT NULL CHECK(trust_level IN
                        ('user','approved','tool','inferred','untrusted')),
                    captured_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS kg_nodes (
                    id TEXT PRIMARY KEY,
                    node_type TEXT NOT NULL,
                    canonical_name TEXT NOT NULL,
                    name_key TEXT NOT NULL,
                    sensitivity TEXT NOT NULL CHECK(sensitivity IN
                        ('public','internal','private','restricted')),
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(node_type, name_key)
                );
                CREATE INDEX IF NOT EXISTS idx_kg_nodes_name ON kg_nodes(name_key);
                CREATE TABLE IF NOT EXISTS kg_facts (
                    id TEXT PRIMARY KEY,
                    subject_id TEXT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
                    predicate TEXT NOT NULL,
                    object_value TEXT NOT NULL,
                    source_id TEXT NOT NULL REFERENCES kg_sources(id),
                    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
                    sensitivity TEXT NOT NULL CHECK(sensitivity IN
                        ('public','internal','private','restricted')),
                    valid_from TEXT NOT NULL,
                    valid_until TEXT,
                    supersedes_fact_id TEXT REFERENCES kg_facts(id),
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_kg_facts_subject ON kg_facts(subject_id);
                CREATE INDEX IF NOT EXISTS idx_kg_facts_predicate ON kg_facts(predicate);
                CREATE INDEX IF NOT EXISTS idx_kg_facts_valid ON kg_facts(valid_until);
                CREATE TABLE IF NOT EXISTS kg_edges (
                    id TEXT PRIMARY KEY,
                    source_node_id TEXT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
                    target_node_id TEXT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
                    relation_type TEXT NOT NULL,
                    source_id TEXT NOT NULL REFERENCES kg_sources(id),
                    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
                    created_at TEXT NOT NULL,
                    UNIQUE(source_node_id, target_node_id, relation_type)
                );
                CREATE INDEX IF NOT EXISTS idx_kg_edges_source ON kg_edges(source_node_id);
                CREATE INDEX IF NOT EXISTS idx_kg_edges_target ON kg_edges(target_node_id);
                CREATE TABLE IF NOT EXISTS kg_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    operation TEXT NOT NULL,
                    record_type TEXT NOT NULL,
                    record_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
            """)
            current = db.execute("SELECT MAX(version) AS v FROM kg_schema").fetchone()["v"]
            if current is None:
                db.execute("INSERT INTO kg_schema(version, applied_at) VALUES (?, ?)",
                           (_SCHEMA_VERSION, _now()))
            elif int(current) > _SCHEMA_VERSION:
                raise RuntimeError("Knowledge graph database schema is newer than this Nova version.")
            elif int(current) < _SCHEMA_VERSION:
                raise RuntimeError("Knowledge graph migration required; refusing an implicit downgrade.")

    @staticmethod
    def _audit(db: sqlite3.Connection, operation: str, record_type: str,
               record_id: str, reason: str) -> None:
        db.execute(
            "INSERT INTO kg_audit(operation,record_type,record_id,reason,created_at) VALUES(?,?,?,?,?)",
            (operation, record_type, record_id, reason[:500], _now()),
        )

    def add_source(self, source_type: str, *, source_reference: str | None = None,
                   trust_level: str = "user") -> str:
        source_type = _clean(source_type, "Source type", 80).casefold()
        if trust_level not in _TRUST:
            raise ValueError("Unsupported source trust level.")
        if source_reference is not None:
            source_reference = _clean(source_reference, "Source reference", 1000)
            _check_secret(source_reference)
        source_id = str(uuid.uuid4())
        with self._connect() as db:
            db.execute(
                "INSERT INTO kg_sources(id,source_type,source_reference,trust_level,captured_at) VALUES(?,?,?,?,?)",
                (source_id, source_type, source_reference, trust_level, _now()),
            )
            self._audit(db, "create", "source", source_id, "source registered")
        return source_id

    def upsert_node(self, node_type: str, name: str, *, sensitivity: str = "internal",
                    metadata: dict | None = None) -> str:
        node_type = _clean(node_type, "Node type", 40).casefold()
        name = _clean(name, "Node name", 300)
        if node_type not in _NODE_TYPES:
            raise ValueError("Unsupported node type.")
        if sensitivity not in _SENSITIVITY:
            raise ValueError("Unsupported sensitivity level.")
        if metadata is not None and not isinstance(metadata, dict):
            raise ValueError("Node metadata must be a dictionary.")
        metadata_json = json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True)
        _check_secret(metadata_json)
        if len(metadata_json) > 8000:
            raise ValueError("Node metadata exceeds 8000 characters.")
        node_id, stamp = str(uuid.uuid4()), _now()
        with self._connect() as db:
            existing = db.execute(
                "SELECT sensitivity FROM kg_nodes WHERE node_type=? AND name_key=?",
                (node_type, name.casefold()),
            ).fetchone()
            if existing and _SENSITIVITY_RANK[sensitivity] < _SENSITIVITY_RANK[existing["sensitivity"]]:
                raise ValueError("Node sensitivity cannot be lowered implicitly.")
            db.execute("""
                INSERT INTO kg_nodes(id,node_type,canonical_name,name_key,sensitivity,metadata_json,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(node_type,name_key) DO UPDATE SET
                    canonical_name=excluded.canonical_name,
                    sensitivity=excluded.sensitivity,
                    metadata_json=excluded.metadata_json,
                    updated_at=excluded.updated_at
            """, (node_id, node_type, name, name.casefold(), sensitivity, metadata_json, stamp, stamp))
            row = db.execute(
                "SELECT id FROM kg_nodes WHERE node_type=? AND name_key=?",
                (node_type, name.casefold()),
            ).fetchone()
            actual_id = str(row["id"])
            self._audit(db, "upsert", "node", actual_id, "node metadata updated")
        return actual_id

    @staticmethod
    def validate_legacy_record(
        *, source_type: str, source_reference: str, trust_level: str,
        node_type: str, node_name: str, metadata: dict,
        facts: list[tuple[str, str, str, float]],
    ) -> None:
        """Validate a complete legacy record before any target rows are written."""
        source_type = _clean(source_type, "Source type", 80).casefold()
        source_reference = _clean(source_reference, "Source reference", 1000)
        _check_secret(source_reference)
        if trust_level not in _TRUST:
            raise ValueError("Unsupported source trust level.")
        node_type = _clean(node_type, "Node type", 40).casefold()
        if node_type not in _NODE_TYPES:
            raise ValueError("Unsupported node type.")
        _clean(node_name, "Node name", 300)
        if not isinstance(metadata, dict):
            raise ValueError("Node metadata must be a dictionary.")
        metadata_json = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
        _check_secret(metadata_json)
        if len(metadata_json) > 8000:
            raise ValueError("Node metadata exceeds 8000 characters.")
        if not facts:
            raise ValueError("A legacy record must contain at least one fact.")
        for predicate, value, valid_from, confidence in facts:
            _clean(predicate, "Predicate", 120)
            value = _clean(value, "Fact value", 4000)
            _check_secret(value)
            _check_confidence(confidence)
            _check_timestamp(valid_from, "valid_from")

    def import_legacy_record(
        self, *, migration_key: str, source_kind: str, source_record_id: str,
        source_type: str, source_reference: str, trust_level: str,
        node_type: str, node_name: str, metadata: dict,
        facts: list[tuple[str, str, str, float]],
    ) -> tuple[str, list[str], bool]:
        """Atomically create one migrated record and its idempotency ledger entry."""
        self.validate_legacy_record(
            source_type=source_type, source_reference=source_reference,
            trust_level=trust_level, node_type=node_type, node_name=node_name,
            metadata=metadata, facts=facts,
        )
        source_type = _clean(source_type, "Source type", 80).casefold()
        source_reference = _clean(source_reference, "Source reference", 1000)
        node_type = _clean(node_type, "Node type", 40).casefold()
        node_name = _clean(node_name, "Node name", 300)
        metadata_json = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
        stamp = _now()
        with self._connect() as db:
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
            existing = db.execute(
                "SELECT target_node_id, target_fact_ids FROM kg_migration_ledger WHERE migration_key=?",
                (migration_key,),
            ).fetchone()
            if existing is not None:
                return str(existing["target_node_id"] or ""), [
                    item for item in str(existing["target_fact_ids"]).split(",") if item
                ], True

            source_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO kg_sources(id,source_type,source_reference,trust_level,captured_at) VALUES(?,?,?,?,?)",
                (source_id, source_type, source_reference, trust_level, stamp),
            )
            self._audit(db, "create", "source", source_id, "legacy migration source registered")

            existing_node = db.execute(
                "SELECT id, sensitivity FROM kg_nodes WHERE node_type=? AND name_key=?",
                (node_type, node_name.casefold()),
            ).fetchone()
            if existing_node is not None and _SENSITIVITY_RANK[
                str(existing_node["sensitivity"])
            ] > _SENSITIVITY_RANK["internal"]:
                raise ValueError(
                    "Legacy migration cannot overwrite a more-sensitive existing node."
                )

            node_id = str(uuid.uuid4())
            db.execute("""
                INSERT INTO kg_nodes(id,node_type,canonical_name,name_key,sensitivity,metadata_json,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(node_type,name_key) DO UPDATE SET
                    canonical_name=excluded.canonical_name,
                    metadata_json=excluded.metadata_json,
                    updated_at=excluded.updated_at
            """, (node_id, node_type, node_name, node_name.casefold(), "internal",
                  metadata_json, stamp, stamp))
            node = db.execute(
                "SELECT id FROM kg_nodes WHERE node_type=? AND name_key=?",
                (node_type, node_name.casefold()),
            ).fetchone()
            actual_node_id = str(node["id"])
            self._audit(db, "upsert", "node", actual_node_id, "legacy record imported")

            fact_ids: list[str] = []
            for predicate, value, valid_from, confidence in facts:
                fact_id = str(uuid.uuid4())
                normalized_time = _check_timestamp(valid_from, "valid_from")
                db.execute("""
                    INSERT INTO kg_facts(id,subject_id,predicate,object_value,source_id,confidence,
                        sensitivity,valid_from,valid_until,supersedes_fact_id,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """, (fact_id, actual_node_id, _clean(predicate, "Predicate", 120).casefold(),
                      _clean(value, "Fact value", 4000), source_id, _check_confidence(confidence),
                      "internal", normalized_time, None, None, stamp))
                self._audit(db, "create", "fact", fact_id, "legacy fact imported with provenance")
                fact_ids.append(fact_id)

            db.execute("""
                INSERT INTO kg_migration_ledger
                    (migration_key,source_kind,source_record_id,target_node_id,target_fact_ids)
                VALUES(?,?,?,?,?)
            """, (migration_key, source_kind, str(source_record_id), actual_node_id,
                  ",".join(fact_ids)))
        return actual_node_id, fact_ids, False

    def get_node(self, node_id: str) -> MemoryNode | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM kg_nodes WHERE id=?", (node_id,)).fetchone()
        if row is None:
            return None
        return MemoryNode(row["id"], row["node_type"], row["canonical_name"],
                          row["sensitivity"], json.loads(row["metadata_json"]),
                          row["created_at"], row["updated_at"])

    def add_fact(self, subject_id: str, predicate: str, value: str, *, source_id: str,
                 confidence: float = 1.0, sensitivity: str | None = None,
                 valid_from: str | None = None, valid_until: str | None = None,
                 supersedes_fact_id: str | None = None) -> str:
        predicate = _clean(predicate, "Predicate", 120).casefold()
        value = _clean(value, "Fact value", 4000)
        _check_secret(value)
        confidence = _check_confidence(confidence)
        stamp = _now()
        valid_from = _check_timestamp(valid_from or stamp, "valid_from")
        valid_until = _check_timestamp(valid_until, "valid_until") if valid_until else None
        if valid_until is not None and valid_until <= valid_from:
            raise ValueError("valid_until must be later than valid_from.")
        fact_id = str(uuid.uuid4())
        with self._connect() as db:
            subject = db.execute("SELECT sensitivity FROM kg_nodes WHERE id=?", (subject_id,)).fetchone()
            if subject is None:
                raise ValueError("Fact subject does not exist.")
            if db.execute("SELECT 1 FROM kg_sources WHERE id=?", (source_id,)).fetchone() is None:
                raise ValueError("Fact source does not exist.")
            level = sensitivity or subject["sensitivity"]
            if level not in _SENSITIVITY:
                raise ValueError("Unsupported sensitivity level.")
            if _SENSITIVITY_RANK[level] < _SENSITIVITY_RANK[subject["sensitivity"]]:
                raise ValueError("A fact cannot be less sensitive than its subject node.")
            if supersedes_fact_id:
                prior = db.execute(
                    "SELECT subject_id, valid_from, valid_until FROM kg_facts WHERE id=?",
                    (supersedes_fact_id,),
                ).fetchone()
                if prior is None or prior["subject_id"] != subject_id:
                    raise ValueError("Superseded fact must exist and belong to the same subject.")
                if prior["valid_until"] is not None:
                    raise ValueError("Only a currently valid fact can be superseded.")
                if stamp <= prior["valid_from"]:
                    raise ValueError("A future-dated fact cannot be superseded yet.")
                db.execute("UPDATE kg_facts SET valid_until=? WHERE id=?",
                           (stamp, supersedes_fact_id))
            db.execute("""
                INSERT INTO kg_facts(id,subject_id,predicate,object_value,source_id,confidence,
                    sensitivity,valid_from,valid_until,supersedes_fact_id,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """, (fact_id, subject_id, predicate, value, source_id, confidence, level,
                  valid_from, valid_until, supersedes_fact_id, stamp))
            self._audit(db, "create", "fact", fact_id, "fact recorded with provenance")
        return fact_id

    def add_relationship(self, source_node_id: str, target_node_id: str, relation_type: str,
                         *, source_id: str, confidence: float = 1.0) -> str:
        relation_type = _clean(relation_type, "Relationship type", 60).upper()
        if relation_type not in _RELATION:
            raise ValueError("Unsupported relationship type.")
        confidence = _check_confidence(confidence)
        edge_id = str(uuid.uuid4())
        stamp = _now()
        with self._connect() as db:
            for node_id in (source_node_id, target_node_id):
                if db.execute("SELECT 1 FROM kg_nodes WHERE id=?", (node_id,)).fetchone() is None:
                    raise ValueError("Relationship endpoint does not exist.")
            if db.execute("SELECT 1 FROM kg_sources WHERE id=?", (source_id,)).fetchone() is None:
                raise ValueError("Relationship source does not exist.")
            db.execute("""
                INSERT INTO kg_edges(id,source_node_id,target_node_id,relation_type,source_id,confidence,created_at)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(source_node_id,target_node_id,relation_type) DO UPDATE SET
                    source_id=excluded.source_id, confidence=excluded.confidence
            """, (edge_id, source_node_id, target_node_id, relation_type, source_id, confidence, stamp))
            row = db.execute("""SELECT id FROM kg_edges
                WHERE source_node_id=? AND target_node_id=? AND relation_type=?""",
                (source_node_id, target_node_id, relation_type)).fetchone()
            actual_id = str(row["id"])
            self._audit(db, "upsert", "relationship", actual_id, relation_type)
        return actual_id

    def search_facts(self, query: str, *, limit: int = 20,
                     include_sensitive: bool = False,
                     include_untrusted: bool = False) -> list[MemoryFact]:
        query = query.strip()
        if not query:
            return []
        limit = max(1, min(int(limit), 100))
        sensitivity_clause = "" if include_sensitive else (
            "AND f.sensitivity IN ('public','internal') "
            "AND n.sensitivity IN ('public','internal')"
        )
        trust_clause = "" if include_untrusted else "AND s.trust_level != 'untrusted'"
        with self._connect() as db:
            rows = db.execute(f"""
                SELECT f.*, n.canonical_name, s.source_type, s.trust_level
                FROM kg_facts f
                JOIN kg_nodes n ON n.id=f.subject_id
                JOIN kg_sources s ON s.id=f.source_id
                WHERE (n.name_key LIKE ? ESCAPE '\\' OR f.predicate LIKE ? ESCAPE '\\'
                    OR f.object_value LIKE ? ESCAPE '\\')
                    AND f.valid_from <= ?
                    AND (f.valid_until IS NULL OR f.valid_until > ?)
                    {sensitivity_clause}
                    {trust_clause}
                ORDER BY f.confidence DESC, f.created_at DESC LIMIT ?
            """, (_like(query.casefold()), _like(query.casefold()), _like(query),
                  _now(), _now(), limit)).fetchall()
        return [MemoryFact(
            r["id"], r["subject_id"], r["canonical_name"], r["predicate"], r["object_value"],
            r["source_id"], r["source_type"], r["trust_level"], float(r["confidence"]),
            r["sensitivity"], r["valid_from"], r["valid_until"], r["supersedes_fact_id"],
            r["created_at"],
        ) for r in rows]

    def related(self, node_id: str, *, depth: int = 1, limit: int = 20,
                include_sensitive: bool = False,
                include_untrusted: bool = False) -> list[MemoryRelationship]:
        depth = max(1, min(int(depth), 3))
        limit = max(1, min(int(limit), 100))
        visited = {node_id}
        frontier = {node_id}
        found: list[MemoryRelationship] = []
        seen_edges: set[str] = set()
        with self._connect() as db:
            for _ in range(depth):
                if not frontier or len(found) >= limit:
                    break
                placeholders = ",".join("?" for _ in frontier)
                sensitivity_clause = "" if include_sensitive else (
                    "AND src.sensitivity IN ('public','internal') "
                    "AND dst.sensitivity IN ('public','internal')"
                )
                trust_clause = "" if include_untrusted else "AND s.trust_level != 'untrusted'"
                rows = db.execute(f"""
                    SELECT e.*, s.trust_level
                    FROM kg_edges e
                    JOIN kg_nodes src ON src.id=e.source_node_id
                    JOIN kg_nodes dst ON dst.id=e.target_node_id
                    JOIN kg_sources s ON s.id=e.source_id
                    WHERE (e.source_node_id IN ({placeholders}) OR e.target_node_id IN ({placeholders}))
                    {sensitivity_clause}
                    {trust_clause}
                    ORDER BY e.created_at DESC LIMIT 200
                """, (*frontier, *frontier)).fetchall()
                next_frontier: set[str] = set()
                for row in rows:
                    if row["id"] in seen_edges:
                        continue
                    seen_edges.add(row["id"])
                    found.append(MemoryRelationship(
                        row["id"], row["source_node_id"], row["target_node_id"],
                        row["relation_type"], row["source_id"], float(row["confidence"]),
                        row["created_at"],
                    ))
                    for endpoint in (row["source_node_id"], row["target_node_id"]):
                        if endpoint not in visited:
                            visited.add(endpoint)
                            next_frontier.add(endpoint)
                    if len(found) >= limit:
                        break
                frontier = next_frontier
        return found

    def forget_fact(self, fact_id: str, *, reason: str = "user-requested deletion") -> bool:
        with self._connect() as db:
            cur = db.execute("DELETE FROM kg_facts WHERE id=?", (fact_id,))
            if cur.rowcount:
                self._audit(db, "delete", "fact", fact_id, reason)
                return True
        return False

    def audit_history(self, *, limit: int = 50) -> list[dict]:
        limit = max(1, min(int(limit), 200))
        with self._connect() as db:
            rows = db.execute("SELECT * FROM kg_audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]
