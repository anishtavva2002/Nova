# Neo4j and Nova (design note)

Status: **proposal**. Nova does not use Neo4j today. Its stores are local SQLite files
(`memory.py`, `workflows.py`, `extensions.py`) and a static AST index (`developer.py`). This note records
where a graph database would help, a data model grounded in Nova's real schema, and the guard rails an
integration must keep.

## What Neo4j is

Neo4j is a property-graph database. Data is **nodes** (with labels and properties) connected by typed,
directed **relationships** (also with properties), queried with **Cypher**. It is strong where the question
is about connections and multi-hop traversal ("what depends on what", "what led to this"), and weaker than
SQLite for simple tabular lookups.

## Where a graph fits in Nova

| Nova data today | Why a graph helps |
| --- | --- |
| Developer index (`developer.index`: modules, classes, functions, qualnames) | Call/containment/import structure; "what is affected if I change X" |
| Workflows, steps, rollback records, audit events | Provenance: which step, under which capability, led to which outcome |
| Notes, tasks, aliases | Linking related notes and tasks; alias to intent mapping |
| Extensions and capabilities | Which extension holds which grant and registered which command |

SQLite stays the system of record. Neo4j would be an **optional, derived read model** rebuilt from it, so
Nova keeps working offline with zero extra services.

## Proposed model

Nodes: `Project(root)`, `Module(path)`, `Class(qualname)`, `Function(qualname)`, `Workflow(id, kind, status)`,
`Step(position, action, capability)`, `Note(id)`, `Task(id, status)`, `Extension(name, digest)`,
`Capability(name)`.

Relationships: `(:Project)-[:CONTAINS]->(:Module)`, `(:Module)-[:DEFINES]->(:Class|:Function)`,
`(:Class)-[:HAS_METHOD]->(:Function)`, `(:Module)-[:IMPORTS]->(:Module)`,
`(:Workflow)-[:HAS_STEP {position}]->(:Step)`, `(:Step)-[:REQUIRES]->(:Capability)`,
`(:Extension)-[:GRANTED]->(:Capability)`, `(:Note)-[:MENTIONS]->(:Module|:Function)`.

Constraints and indexes (idempotent loads depend on these):

```cypher
CREATE CONSTRAINT module_path IF NOT EXISTS FOR (m:Module) REQUIRE (m.project, m.path) IS UNIQUE;
CREATE CONSTRAINT workflow_id IF NOT EXISTS FOR (w:Workflow) REQUIRE w.id IS UNIQUE;
CREATE INDEX symbol_name IF NOT EXISTS FOR (f:Function) ON (f.qualname);
```

## Example queries

```cypher
// Everything a module defines
MATCH (:Module {path: $path})-[:DEFINES]->(s) RETURN labels(s)[0] AS kind, s.qualname ORDER BY s.qualname;

// Modules that transitively import a module (blast radius of a change)
MATCH (m:Module)-[:IMPORTS*1..4]->(:Module {path: $path}) RETURN DISTINCT m.path;

// Which workflow steps needed process execution, and how did they end
MATCH (w:Workflow)-[:HAS_STEP]->(s:Step)-[:REQUIRES]->(:Capability {name: 'process.execute'})
RETURN w.id, s.action, w.status ORDER BY w.id;
```

## Running Neo4j locally

```
docker run --name nova-neo4j -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 \
  -e NEO4J_AUTH=neo4j/change-me-now neo4j:5
```

Bind to `127.0.0.1` only. Python access would use the official `neo4j` driver (`bolt://127.0.0.1:7687`),
declared as an optional extra (`pip install -e ".[graph]"`), never a core dependency.

## Integration rules (keep Nova's safety model)

1. **Optional and offline-first.** Nova must start and pass tests with no Neo4j installed.
2. **Capability-gated.** Add a dedicated capability (for example `graph.write`) that is denied by default,
   and route all loads through `PermissionPolicy` like every other action.
3. **Local only.** Default to loopback; never send project code or notes to a remote database unless the
   user configures it explicitly.
4. **Parameterized Cypher only.** Never build queries by string-formatting user text.
5. **No secrets in the graph.** Do not mirror audit payloads or extension data; store identifiers only.
6. **Credentials from the environment** (`NOVA_NEO4J_URI`, `NOVA_NEO4J_USER`, `NOVA_NEO4J_PASSWORD`), never
   from the repository or the audit log. Extensions get no direct access.
7. **Rebuildable.** A `graph rebuild` command drops and recreates the derived graph from SQLite and the
   AST index; nothing is authoritative in Neo4j.

## Suggested rollout

1. A `GraphSink` interface with a no-op default and an in-memory test double.
2. Exporter from `RepositoryIndexer` output to nodes and relationships (modules, symbols, imports).
3. `graph rebuild`, `graph query <preset>` commands behind the new capability.
4. Workflow and audit provenance, then notes and tasks.
