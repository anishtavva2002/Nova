# Nova Unified Memory Graph (NMG)

## v1 boundaries

NMG v1 is a local, provenance-aware memory store built on Python's standard
sqlite3 module. Nova initializes it in the existing `nova.db` file using isolated
`kg_*` tables, so it does not create a second database or replace legacy note/task
APIs. SQLite is authoritative. The existing optional Neo4j graph
continues to describe repository/code structure; it is not replaced by NMG.

NMG stores typed nodes, facts, relationships, sources and an audit trail.
Initial node types include people, projects, repositories, files, tasks,
technologies, concepts, organizations, workflows, events and documents.
Relationships use a controlled vocabulary.

## Security model

- Memory is context, never authority. A stored fact cannot grant a capability or
  authorize filesystem, network, process or extension activity.
- Nova exposes NMG through `ProtectedMemoryService`; every public read, write,
  relationship, audit and delete operation checks the corresponding permission.
- The raw SQLite repository is kept behind the service in `NovaApp`.
- Sensitive and untrusted retrieval require separate grants
  (`memory.sensitive_read` and `memory.untrusted_read`); neither is granted by default.
- Sources retain provenance and a trust label. Confidence and trust are separate.
- Private and restricted facts are excluded from normal retrieval unless the
  caller explicitly requests sensitive context.
- Secret-like values are rejected; store references to a credential provider,
  never raw credentials.
- SQL values are parameterized. Search limits and traversal depth are bounded.
- Fact corrections supersede prior facts instead of silently rewriting history.
- Deletions are audited.

The credential detector is a guardrail, not a guarantee that all secrets can be
identified. Do not ingest credentials or untrusted content without review.

## Minimal usage

```python
from pathlib import Path
from nova.knowledge import KnowledgeGraph, ProtectedMemoryService
from nova.policy import PolicyGate

repository = KnowledgeGraph(Path.home() / ".nova" / "nova.db")
memory = ProtectedMemoryService(repository, PolicyGate())
source = memory.add_source("user_statement", source_reference="conversation:local")
project = memory.upsert_node("project", "Nova")
memory.add_fact(project, "storage", "SQLite is the authoritative memory store",
                source_id=source)
context = memory.retrieve("SQLite", max_items=10)
```

## v1 scope and non-goals

Included: schema versioning, typed records, provenance, sensitivity labels,
fact supersession, controlled relationships, bounded retrieval, deletion audit
and tests.

NovaApp exposes the policy-enforced service as `app.knowledge` and bounded
retrieval through `app.memory_retriever`. The service checks memory.read,
memory.write and memory.delete on each operation. Sensitive and untrusted reads
require their own explicit grants. Fact validity timestamps must be timezone-aware
ISO-8601 values and intervals must be ordered. Existing notes, tasks and intelligence
facts are not yet backfilled into the graph; legacy APIs remain available during staged migration.

Legacy migration is available as an explicit opt-in through
`nova.knowledge.migration.LegacyMemoryMigrator`. Its default is a dry run; call
`run(dry_run=False)` only after reviewing the preview. It copies notes and tasks
from `MemoryStore`, and facts from an explicitly supplied `IntelligenceStore`.
The source databases are opened read-only and retained. A migration ledger makes
normal reruns idempotent. Approved legacy facts retain an approved source label;
other legacy fact sources are classified as untrusted and excluded from normal
retrieval. Aliases, conversation turns, feedback, and audit events are not
migrated in this stage. A process interruption between individual record writes
may leave an incomplete record; inspect the ledger and rerun after reviewing it.

Not included: automatic conversation ingestion, LLM-based extraction, embeddings,
vector databases, automatic action planning or Neo4j synchronization.
