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
- Callers must perform independent Nova policy checks before memory access.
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
from nova.knowledge import KnowledgeGraph, MemoryRetriever

graph = KnowledgeGraph(Path.home() / ".nova" / "nova.db")
source = graph.add_source("user_statement", source_reference="conversation:local")
project = graph.upsert_node("project", "Nova")
graph.add_fact(project, "storage", "SQLite is the authoritative memory store",
               source_id=source)
context = MemoryRetriever(graph).retrieve("SQLite", max_items=10)
```

## v1 scope and non-goals

Included: schema versioning, typed records, provenance, sensitivity labels,
fact supersession, controlled relationships, bounded retrieval, deletion audit
and tests.

NovaApp exposes the graph as `app.knowledge` and bounded retrieval as
`app.memory_retriever`. Existing notes, tasks and intelligence facts are not yet
backfilled into the graph; the legacy APIs remain available during staged migration.

Not included: automatic conversation ingestion, LLM-based extraction, embeddings,
vector databases, automatic action planning, Neo4j synchronization or migration
of existing MemoryStore / IntelligenceStore data. Those require explicit
compatibility and migration work in a later stage.
