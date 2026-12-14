# Neo4j and Nova (design note)

Status: **code graph implemented in core** (`src/nova/graph.py`), optional and off by default. Workflow/audit
provenance and notes/tasks (below) are still design only. Nova's stores remain local SQLite files
(`memory.py`, `workflows.py`, `extensions.py`) plus a static AST index (`developer.py`); Neo4j is a derived
read model built from that index.

## Using it

```
pip install -e ".[graph]"                 # optional neo4j driver
export NOVA_NEO4J_PASSWORD=...            # setting this is the opt-in; also NOVA_NEO4J_URI,
                                          # NOVA_NEO4J_USER, NOVA_NEO4J_DATABASE
nova --unified
  graph status
  graph rebuild <directory>               # index (no code executed) and replace this project's graph
  graph stats <directory>
  graph defines <module-path> in <directory>   # e.g. graph defines nova/execution.py in src
  graph impact <module-path> in <directory>    # modules that transitively import it (depth 4)
```

Module paths are relative to the directory you pass. The graph holds `Project`, `Module`, `Class` and
`Function` nodes with `CONTAINS`, `DEFINES`, `HAS_METHOD`, `CONTAINS_SYMBOL` and `IMPORTS` relationships;
imports are resolved to project files only (standard library and third-party imports are ignored). Queries are
fixed presets, so arbitrary Cypher is not accepted from the command line.

The Neo4j backend is verified here with a fake driver and an in-memory implementation of the same presets; it
has not been exercised against a live Neo4j server. Please run `graph rebuild` against a local instance and
report anything unexpected.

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

## Data model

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

## Integration rules (enforced in the implementation)

1. **Optional and offline-first.** Nova must start and pass tests with no Neo4j installed.
2. **Capability-gated.** `graph.read` and `graph.write` are denied by default and granted only when
   `NOVA_NEO4J_PASSWORD` is set; every graph action goes through `PermissionPolicy` like any other action.
3. **Local only.** Non-loopback hosts are refused unless `NOVA_NEO4J_ALLOW_REMOTE=1`. Only structure
   metadata (paths, symbol names, line numbers) is stored, never source text.
4. **Parameterized Cypher only.** Never build queries by string-formatting user text.
5. **No secrets in the graph.** Do not mirror audit payloads or extension data; store identifiers only.
6. **Credentials from the environment** (`NOVA_NEO4J_URI`, `NOVA_NEO4J_USER`, `NOVA_NEO4J_PASSWORD`), never
   from the repository or the audit log. Extensions get no direct access.
7. **Rebuildable.** `graph rebuild` deletes and recreates one project's subgraph from the AST index; nothing
   is authoritative in Neo4j.

## Remaining work

1. Workflow and audit provenance nodes (`Workflow`, `Step`, `Capability`).
2. Notes and tasks, and links from notes to symbols.
3. Call-graph edges (the index records definitions and imports only).
4. Extension and capability grants as graph nodes.
