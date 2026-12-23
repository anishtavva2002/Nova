import sqlite3

import pytest

from nova.auth import AuthenticationManager
from nova.intelligence import IntelligenceStore
from nova.knowledge import KnowledgeGraph, ProtectedMemoryService
from nova.knowledge.migration import LegacyMemoryMigrator
from nova.memory import MemoryStore
from nova.policy import PolicyGate


def authenticated_service(graph, tmp_path):
    manager = AuthenticationManager(tmp_path / "auth.json")
    manager.enroll("correct horse battery staple", "correct horse battery staple")
    return ProtectedMemoryService(graph, PolicyGate(), authenticator=manager)


def test_legacy_migration_dry_run_and_idempotency(tmp_path):
    target = tmp_path / "nova.db"
    legacy = MemoryStore(target)
    note_id = legacy.add_note("Nova keeps memory locally")
    legacy.add_task("Review NMG migration")
    done_task = legacy.add_task("Finish schema tests")
    assert legacy.complete_task(done_task)

    intelligence = IntelligenceStore(tmp_path / "intelligence.db")
    intelligence.remember("preferred_language", "Java", category="preference")
    intelligence.remember(
        "unverified_source_fact", "Imported with inferred provenance",
        source="external-import",
    )

    service = authenticated_service(KnowledgeGraph(target), tmp_path)
    migrator = LegacyMemoryMigrator(service, legacy, intelligence)

    # Construction and dry-run previews must not create the migration ledger.
    with sqlite3.connect(target) as db:
        ledger = "SELECT 1 FROM sqlite_master WHERE type='table' AND name='kg_migration_ledger'"
        assert db.execute(ledger).fetchone() is None

    preview = migrator.run()
    with sqlite3.connect(target) as db:
        assert db.execute(ledger).fetchone() is None
    assert preview["dry_run"] is True
    assert preview["notes"]["migrated"] == 1
    assert preview["tasks"]["migrated"] == 2
    assert preview["intelligence_facts"]["migrated"] == 2

    with sqlite3.connect(target) as db:
        assert db.execute("SELECT COUNT(*) FROM kg_facts").fetchone()[0] == 0

    result = migrator.run(dry_run=False)
    assert result["notes"]["migrated"] == 1
    assert result["tasks"]["migrated"] == 2
    assert result["intelligence_facts"]["migrated"] == 2

    repeated = migrator.run(dry_run=False)
    assert repeated["notes"]["already_migrated"] == 1
    assert repeated["tasks"]["already_migrated"] == 2
    assert repeated["intelligence_facts"]["already_migrated"] == 2

    facts = service.search_facts("Nova keeps memory locally")
    assert len(facts) == 1
    assert facts[0].value == "Nova keeps memory locally"

    done_facts = service.search_facts("done")
    assert any(f.value == "done" for f in done_facts)

    # Legacy stores remain readable and retain their original rows.
    assert legacy.search_notes("Nova")[0]["id"] == note_id
    assert len(legacy.list_tasks(status="all")) == 2


def test_migration_preserves_source_trust_and_can_be_retried(tmp_path):
    target = tmp_path / "nova.db"
    legacy = MemoryStore(target)
    legacy.add_note("A normal note")

    intelligence = IntelligenceStore(tmp_path / "intelligence.db")
    intelligence.remember("trusted", "Approved fact", confidence=0.42)
    intelligence.remember("untrusted", "External fact", source="imported")

    service = authenticated_service(KnowledgeGraph(target), tmp_path)
    migrator = LegacyMemoryMigrator(service, legacy, intelligence)
    migrator.run(dry_run=False)

    approved = service.search_facts("Approved fact")
    assert len(approved) == 1
    assert approved[0].trust_level == "approved"
    assert approved[0].confidence == 0.42

    # Untrusted provenance remains visible; trust is metadata, not an access barrier.
    assert len(service.search_facts("External fact")) == 1
    with sqlite3.connect(target) as db:
        inferred = db.execute(
            "SELECT COUNT(*) FROM kg_sources WHERE trust_level='untrusted'"
        ).fetchone()[0]
    assert inferred == 1



def test_migration_rejects_invalid_timestamps_without_partial_writes(tmp_path):
    target = tmp_path / "nova.db"
    legacy = MemoryStore(target)
    note_id = legacy.add_note("A note with a damaged timestamp")
    with sqlite3.connect(target) as db:
        db.execute("UPDATE notes SET created_at='not-a-timestamp' WHERE id=?", (note_id,))

    service = authenticated_service(KnowledgeGraph(target), tmp_path)
    migrator = LegacyMemoryMigrator(service, legacy)

    preview = migrator.run()
    assert preview["notes"]["skipped"] == 1
    result = migrator.run(dry_run=False)
    assert result["notes"]["skipped"] == 1

    with sqlite3.connect(target) as db:
        assert db.execute("SELECT COUNT(*) FROM kg_sources").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM kg_nodes").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM kg_facts").fetchone()[0] == 0
        assert db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='kg_migration_ledger'"
        ).fetchone() is None


def test_migration_rolls_back_record_when_ledger_write_fails(tmp_path):
    target = tmp_path / "nova.db"
    legacy = MemoryStore(target)
    legacy.add_note("Atomic import rollback")

    service = authenticated_service(KnowledgeGraph(target), tmp_path)
    migrator = LegacyMemoryMigrator(service, legacy)
    with sqlite3.connect(target) as db:
        db.execute("""
            CREATE TABLE kg_migration_ledger (
                migration_key TEXT PRIMARY KEY,
                source_kind TEXT NOT NULL,
                source_record_id TEXT NOT NULL,
                target_node_id TEXT,
                target_fact_ids TEXT NOT NULL DEFAULT '',
                migrated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TRIGGER fail_migration_ledger
            BEFORE INSERT ON kg_migration_ledger
            BEGIN
                SELECT RAISE(ABORT, 'forced ledger failure');
            END
        """)

    with pytest.raises(sqlite3.IntegrityError):
        migrator.run(dry_run=False)

    with sqlite3.connect(target) as db:
        assert db.execute("SELECT COUNT(*) FROM kg_sources").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM kg_nodes").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM kg_facts").fetchone()[0] == 0
        db.execute("DROP TRIGGER fail_migration_ledger")

    retry = migrator.run(dry_run=False)
    assert retry["notes"]["migrated"] == 1
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT COUNT(*) FROM kg_sources").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM kg_nodes").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM kg_facts").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM kg_migration_ledger").fetchone()[0] == 1



def test_migration_can_update_existing_node_sensitivity_metadata(tmp_path):
    target = tmp_path / "nova.db"
    legacy = MemoryStore(target)
    legacy.add_note("A legacy note")

    graph = KnowledgeGraph(target)
    service = authenticated_service(graph, tmp_path)
    protected_node_id = service.upsert_node(
        "document",
        "Legacy note #1",
        sensitivity="restricted",
        metadata={"classification": "do-not-downgrade"},
    )
    migrator = LegacyMemoryMigrator(service, legacy)

    result = migrator.run(dry_run=False)
    assert result["notes"]["migrated"] == 1

    updated_node = service.get_node(protected_node_id)
    assert updated_node is not None
    assert updated_node.sensitivity == "restricted"
    assert updated_node.metadata.get("classification") == "do-not-downgrade"
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT COUNT(*) FROM kg_migration_ledger").fetchone()[0] == 1


def test_migration_write_requires_authentication_before_any_work(tmp_path):
    target = tmp_path / "nova.db"
    legacy = MemoryStore(target)
    legacy.add_note("Must not migrate while locked")
    service = ProtectedMemoryService(KnowledgeGraph(target), PolicyGate())
    migrator = LegacyMemoryMigrator(service, legacy)

    with pytest.raises(PermissionError):
        migrator.run(dry_run=False)

    with sqlite3.connect(target) as db:
        ledger = "SELECT 1 FROM sqlite_master WHERE type='table' AND name='kg_migration_ledger'"
        assert db.execute(ledger).fetchone() is None
        assert db.execute("SELECT COUNT(*) FROM kg_facts").fetchone()[0] == 0
