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

## Information and execution boundaries

- The knowledge graph is an unrestricted information layer. All stored facts,
  including private/restricted labels and untrusted-source records, are available
  to knowledge reads, search, retrieval and relationship traversal by default.
- Sensitivity and trust labels remain provenance/classification metadata; they
  do not hide information or require elevated memory grants.
- Knowledge graph reads are open: no login or memory permission is required,
  including for private/restricted sensitivity labels and untrusted provenance.
- Knowledge graph writes, updates, imports and deletions require an authenticated
  local Nova session. The service fails closed if no authentication provider is
  supplied. Memory permissions remain separate from authentication.
- Knowledge is context, never authority. A stored fact cannot grant a capability
  or authorize filesystem, network, process or extension activity.
- File and directory reads remain available without login, subject to the
  existing allowed-root and credential-directory checks. File writes, process
  execution, network actions, graph writes, extension trust/load/run, and workflow
  mutations require an authenticated session as well as the relevant capability
  grant. Broad information access never implies permission to execute a file.
- SQL values are parameterized. Search limits and traversal depth are bounded.
- Fact corrections supersede prior facts instead of silently rewriting history.
- Deletions are audited. Provenance and confidence are retained for interpretation.

## Minimal usage

Knowledge reads do not require authentication:

```python
from pathlib import Path
from nova.knowledge import KnowledgeGraph, ProtectedMemoryService

repository = KnowledgeGraph(Path.home() / ".nova" / "nova.db")
memory = ProtectedMemoryService(repository)
context = memory.retrieve("SQLite", max_items=10)
```

To create or change knowledge, use Nova's authenticated application session.
In the CLI, enter `auth login`; first use prompts for password enrollment.

## v1 scope and non-goals

Included: schema versioning, typed records, provenance, sensitivity labels,
fact supersession, controlled relationships, bounded retrieval, deletion audit
and tests.

NovaApp exposes unrestricted knowledge reads through `app.knowledge` and bounded
retrieval through `app.memory_retriever`. Mutations require the local
`AuthenticationManager` session. Use `auth login` to enroll a password on first
use or authenticate later, `auth status` to inspect session state, and
`auth logout` to lock the session. Password verifiers use salted PBKDF2-HMAC-SHA256; failed-login counters and temporary lockouts are persisted in a separate SQLite sidecar and serialized across processes;
plaintext passwords are never persisted. Sessions expire after 15 minutes. The
authentication credential is stored under the Nova home directory in `auth.json`.
Action capabilities are separately authorized by `PermissionPolicy`; authentication
alone does not grant filesystem, process, network, or graph capabilities. Fact validity timestamps must be timezone-aware
ISO-8601 values and intervals must be ordered. Existing notes, tasks and intelligence
facts remain available through legacy APIs during staged migration.

Legacy migration is available as an explicit opt-in through
`nova.knowledge.migration.LegacyMemoryMigrator`. Its default is a dry run; call
`run(dry_run=False)` only after reviewing the preview. It copies notes and tasks
from `MemoryStore`, and facts from an explicitly supplied `IntelligenceStore`.
The source databases are opened read-only and retained. A migration ledger makes
normal reruns idempotent. Approved legacy facts retain an approved source label;
other legacy fact sources retain their untrusted provenance label and remain
searchable. Aliases, conversation turns, feedback, and audit events are not
migrated in this stage. Each record and its migration ledger entry are committed
atomically.

Not included: automatic conversation ingestion, LLM-based extraction, embeddings,
vector databases, automatic action planning or Neo4j synchronization.
