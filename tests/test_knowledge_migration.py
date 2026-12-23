import sqlite3

from nova.intelligence import IntelligenceStore
from nova.knowledge import KnowledgeGraph, ProtectedMemoryService
from nova.knowledge.migration import LegacyMemoryMigrator
from nova.memory import MemoryStore
from nova.policy import PolicyGate


def test_legacy_migration_dry_run_and_idempotency(tmp_path):
    target = tmp_path / "nova.db"
    legacy = MemoryStore(target)
    note_id = legacy.add_note("Nova keeps memory locally")
    open_task = legacy.add_task("Review NMG migration")
    done_task = legacy.add_task("Finish schema tests")
    assert legacy.complete_task(done_task)

    intelligence = IntelligenceStore(tmp_path / "intelligence.db")
    intelligence.remember("preferred_language", "Java", category="preference")
    intelligence.remember(
        "unverified_source_fact", "Imported with inferred provenance",
        source="external-import",
    )

    service = ProtectedMemoryService(KnowledgeGraph(target), PolicyGate())
    migrator = LegacyMemoryMigrator(service, legacy, intelligence)

    preview = migrator.run()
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

    done_facts = service.search_facts("completed")
    assert any(f.value == "done" for f in done_facts)

    # Legacy stores remain readable and retain their original rows.
    assert legacy.search_notes("Nova")[0]["id"] == note_id
    assert len(legacy.list_tasks(status="all")) == 2


def test_migration_preserves_source_trust_and_can_be_retried(tmp_path):
    target = tmp_path / "nova.db"
    legacy = MemoryStore(target)
    legacy.add_note("A normal note")

    intelligence = IntelligenceStore(tmp_path / "intelligence.db")
    intelligence.remember("trusted", "Approved fact")
    intelligence.remember("untrusted", "External fact", source="imported")

    service = ProtectedMemoryService(KnowledgeGraph(target), PolicyGate())
    migrator = LegacyMemoryMigrator(service, legacy, intelligence)
    migrator.run(dry_run=False)

    approved = service.search_facts("Approved fact")
    assert len(approved) == 1
    assert approved[0].trust_level == "approved"

    # Inferred legacy sources remain excluded from ordinary retrieval.
    assert service.search_facts("External fact") == []
    with sqlite3.connect(target) as db:
        inferred = db.execute(
            "SELECT COUNT(*) FROM kg_sources WHERE trust_level='inferred'"
        ).fetchone()[0]
    assert inferred == 1
