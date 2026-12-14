"""Optional Neo4j code graph: a derived, rebuildable read model of a project's Python structure.

Nova's SQLite files and the AST index remain the source of truth. The graph is loaded only from
Nova's own static index (no project code is executed), only through fixed, parameterized Cypher
(never user-supplied query text), and only when the user has configured Neo4j.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Protocol
from urllib.parse import urlparse

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
BATCH_SIZE = 500
NOT_CONFIGURED = (
    "Neo4j is not configured. Install the driver (pip install \"nova[graph]\") and set "
    "NOVA_NEO4J_PASSWORD (plus optional NOVA_NEO4J_URI, NOVA_NEO4J_USER, NOVA_NEO4J_DATABASE). "
    "See docs/NEO4J.md."
)


class GraphError(RuntimeError):
    """Raised for graph backend failures; messages never include credentials."""


# ---- configuration -----------------------------------------------------------------------

@dataclass(frozen=True)
class GraphConfig:
    uri: str = "bolt://127.0.0.1:7687"
    user: str = "neo4j"
    password: str = field(default="", repr=False)
    database: str = "neo4j"

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> GraphConfig | None:
        env = os.environ if environ is None else environ
        password = env.get("NOVA_NEO4J_PASSWORD", "")
        if not password:
            return None
        config = cls(
            uri=env.get("NOVA_NEO4J_URI", cls.uri), user=env.get("NOVA_NEO4J_USER", cls.user),
            password=password, database=env.get("NOVA_NEO4J_DATABASE", cls.database),
        )
        host = (urlparse(config.uri).hostname or "").casefold()
        if host not in LOOPBACK_HOSTS and env.get("NOVA_NEO4J_ALLOW_REMOTE") != "1":
            raise ValueError(
                f"Refusing non-local Neo4j host '{host}'. Nova keeps project metadata on this "
                "machine; set NOVA_NEO4J_ALLOW_REMOTE=1 to override."
            )
        return config


# ---- graph data ----------------------------------------------------------------------------

@dataclass
class GraphData:
    """Nodes and relationships keyed by fixed labels/types (never taken from user input)."""
    nodes: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)  # label -> id -> props
    relationships: dict[str, set[tuple[str, str]]] = field(default_factory=dict)  # type -> {(from, to)}

    def add_node(self, label: str, node_id: str, **props: Any) -> None:
        self.nodes.setdefault(label, {})[node_id] = {"id": node_id, **props}

    def add_rel(self, rel_type: str, source: str, target: str) -> None:
        self.relationships.setdefault(rel_type, set()).add((source, target))

    @property
    def node_count(self) -> int:
        return sum(len(items) for items in self.nodes.values())

    @property
    def relationship_count(self) -> int:
        return sum(len(items) for items in self.relationships.values())


NODE_LABELS = ("Project", "Module", "Class", "Function")
REL_TYPES = {  # type -> (source label, target label)
    "CONTAINS": ("Project", "Module"),
    "DEFINES": ("Module", "Class|Function"),
    "HAS_METHOD": ("Class", "Function"),
    "CONTAINS_SYMBOL": ("Class|Function", "Class|Function"),
    "IMPORTS": ("Module", "Module"),
}


def _dotted_names(path: str) -> list[str]:
    """Dotted module names a file can be imported as (handles src/ layouts and __init__.py)."""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    names: list[str] = []
    for start in range(len(parts)):
        candidate = parts[start:]
        if candidate:
            names.append(".".join(candidate))
        if parts[start] not in {"src", "lib"}:
            break
    return names


def build_graph(index: dict[str, Any], project: str) -> GraphData:
    """Convert ``RepositoryIndexer.index(..., include_graph_data=True)`` output to graph data."""
    graph = GraphData()
    project_id = project
    graph.add_node("Project", project_id, project=project, root=index.get("root", project))

    module_paths = list(index.get("module_paths") or index.get("modules") or [])
    dotted: dict[str, str] = {}
    for path in module_paths:
        node_id = f"{project}|{path}"
        graph.add_node("Module", node_id, project=project, path=path)
        graph.add_rel("CONTAINS", project_id, node_id)
        for name in _dotted_names(path):
            dotted.setdefault(name, path)

    classes: set[tuple[str, str]] = set()
    for symbol in index.get("symbols", []):
        if symbol["kind"] == "class":
            classes.add((symbol["file"], symbol["qualname"]))
    for symbol in index.get("symbols", []):
        label = "Class" if symbol["kind"] == "class" else "Function"
        node_id = f"{project}|{symbol['file']}|{symbol['qualname']}"
        graph.add_node(label, node_id, project=project, name=symbol["name"],
                       qualname=symbol["qualname"], file=symbol["file"], line=symbol["line"])
        qualname = symbol["qualname"]
        if "." not in qualname:
            graph.add_rel("DEFINES", f"{project}|{symbol['file']}", node_id)
            continue
        parent = qualname.rsplit(".", 1)[0]
        parent_label = "Class" if (symbol["file"], parent) in classes else "Function"
        parent_id = f"{project}|{symbol['file']}|{parent}"
        if parent_label == "Class" and label == "Function":
            graph.add_rel("HAS_METHOD", parent_id, node_id)
        else:
            graph.add_rel("CONTAINS_SYMBOL", parent_id, node_id)

    for item in index.get("imports", []):
        target = _resolve_import(item, dotted, module_paths)
        if target and target != item["file"]:
            graph.add_rel("IMPORTS", f"{project}|{item['file']}", f"{project}|{target}")
    return graph


def _resolve_import(item: dict[str, Any], dotted: dict[str, str], module_paths: list[str]) -> str | None:
    module, names, level = item["module"], item.get("names", []), item.get("level", 0)
    if level:
        package = list(PurePosixPath(item["file"]).parent.parts)
        if level - 1 > len(package):
            return None
        base = package[: len(package) - (level - 1)] if level > 1 else package
        prefix = ".".join(base)
        module = ".".join(part for part in (prefix, module) if part)
        for name in names:  # `from . import sibling`
            hit = _lookup(f"{module}.{name}" if module else name, dotted, module_paths, relative=bool(level))
            if hit:
                return hit
        return _lookup(module, dotted, module_paths, relative=True) if module else None
    for name in names:  # `from pkg import submodule`
        hit = dotted.get(f"{module}.{name}")
        if hit:
            return hit
    # `import a.b.c` or `from a.b import symbol`: longest matching prefix inside the project
    parts = module.split(".")
    for end in range(len(parts), 0, -1):
        hit = dotted.get(".".join(parts[:end]))
        if hit:
            return hit
    return None


def _lookup(name: str, dotted: dict[str, str], module_paths: list[str], relative: bool) -> str | None:
    if name in dotted:
        return dotted[name]
    slash = name.replace(".", "/")
    for candidate in (f"{slash}.py", f"{slash}/__init__.py"):
        if candidate in module_paths:
            return candidate
    return None


# ---- query presets ---------------------------------------------------------------------------

STATS_NODES = "MATCH (n {project: $project}) RETURN labels(n)[0] AS label, count(*) AS count ORDER BY label"
STATS_RELS = (
    "MATCH (a {project: $project})-[r]->(b) RETURN type(r) AS type, count(*) AS count ORDER BY type"
)
DEFINES = (
    "MATCH (:Module {project: $project, path: $path})-[:DEFINES|HAS_METHOD|CONTAINS_SYMBOL*1..3]->(s) "
    "RETURN DISTINCT labels(s)[0] AS kind, s.qualname AS qualname, s.line AS line "
    "ORDER BY line LIMIT 200"
)
IMPACT = (
    "MATCH (m:Module {project: $project})-[:IMPORTS*1..4]->(:Module {project: $project, path: $path}) "
    "RETURN DISTINCT m.path AS path ORDER BY path LIMIT 200"
)
DELETE_PROJECT = "MATCH (n {project: $project}) DETACH DELETE n"
CONSTRAINTS = tuple(
    f"CREATE CONSTRAINT {label.casefold()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
    for label in NODE_LABELS
)


class GraphSink(Protocol):
    name: str

    def ping(self) -> None: ...
    def rebuild(self, project: str, graph: GraphData) -> dict[str, int]: ...
    def stats(self, project: str) -> dict[str, list[dict[str, Any]]]: ...
    def defines(self, project: str, path: str) -> list[dict[str, Any]]: ...
    def impact(self, project: str, path: str) -> list[dict[str, Any]]: ...
    def close(self) -> None: ...


# ---- Neo4j backend ----------------------------------------------------------------------------

class Neo4jSink:
    name = "neo4j"

    def __init__(self, config: GraphConfig, driver: Any = None) -> None:
        self.config = config
        self._driver = driver

    @property
    def driver(self) -> Any:
        if self._driver is None:
            try:
                from neo4j import GraphDatabase  # optional dependency
            except ImportError as exc:
                raise GraphError(NOT_CONFIGURED) from exc
            self._driver = GraphDatabase.driver(
                self.config.uri, auth=(self.config.user, self.config.password))
        return self._driver

    def _run(self, query: str, **params: Any) -> list[dict[str, Any]]:
        try:
            with self.driver.session(database=self.config.database) as session:
                return [dict(record) for record in session.run(query, **params)]
        except GraphError:
            raise
        except Exception as exc:
            raise GraphError(f"Neo4j request failed: {type(exc).__name__}") from exc

    def ping(self) -> None:
        self._run("RETURN 1 AS ok")

    def rebuild(self, project: str, graph: GraphData) -> dict[str, int]:
        for statement in CONSTRAINTS:
            self._run(statement)
        self._run(DELETE_PROJECT, project=project)
        for label in NODE_LABELS:  # labels come from a fixed tuple, never from user input
            rows = list(graph.nodes.get(label, {}).values())
            for start in range(0, len(rows), BATCH_SIZE):
                self._run(f"UNWIND $rows AS r MERGE (n:{label} {{id: r.id}}) SET n += r",
                          rows=rows[start:start + BATCH_SIZE])
        for rel_type, (source_label, target_label) in REL_TYPES.items():
            pairs = [{"a": a, "b": b} for a, b in sorted(graph.relationships.get(rel_type, ()))]
            for start in range(0, len(pairs), BATCH_SIZE):
                self._run(
                    f"UNWIND $rows AS r MATCH (a {{id: r.a, project: $project}}) "
                    f"MATCH (b {{id: r.b, project: $project}}) MERGE (a)-[:{rel_type}]->(b)",
                    rows=pairs[start:start + BATCH_SIZE], project=project)
        return {"nodes": graph.node_count, "relationships": graph.relationship_count}

    def stats(self, project: str) -> dict[str, list[dict[str, Any]]]:
        return {"nodes": self._run(STATS_NODES, project=project),
                "relationships": self._run(STATS_RELS, project=project)}

    def defines(self, project: str, path: str) -> list[dict[str, Any]]:
        return self._run(DEFINES, project=project, path=path)

    def impact(self, project: str, path: str) -> list[dict[str, Any]]:
        return self._run(IMPACT, project=project, path=path)

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()
            self._driver = None


# ---- in-memory backend (tests and offline previews) ---------------------------------------------

class InMemoryGraph:
    """Implements the same presets in Python so the pipeline is testable without a server."""
    name = "memory"

    def __init__(self) -> None:
        self.projects: dict[str, GraphData] = {}

    def ping(self) -> None:
        return None

    def rebuild(self, project: str, graph: GraphData) -> dict[str, int]:
        self.projects[project] = graph
        return {"nodes": graph.node_count, "relationships": graph.relationship_count}

    def stats(self, project: str) -> dict[str, list[dict[str, Any]]]:
        graph = self.projects.get(project, GraphData())
        return {
            "nodes": [{"label": k, "count": len(v)} for k, v in sorted(graph.nodes.items())],
            "relationships": [{"type": k, "count": len(v)} for k, v in sorted(graph.relationships.items())],
        }

    def defines(self, project: str, path: str) -> list[dict[str, Any]]:
        graph = self.projects.get(project, GraphData())
        module_id = f"{project}|{path}"
        by_id = {nid: (label, props) for label, items in graph.nodes.items() for nid, props in items.items()}
        found: dict[str, tuple[str, dict[str, Any]]] = {}
        frontier = {module_id}
        for _ in range(3):
            nxt = set()
            for rel in ("DEFINES", "HAS_METHOD", "CONTAINS_SYMBOL"):
                for a, b in graph.relationships.get(rel, ()):
                    if a in frontier and b in by_id:
                        found[b] = by_id[b]
                        nxt.add(b)
            frontier = nxt
        rows = [{"kind": label, "qualname": props["qualname"], "line": props["line"]}
                for label, props in found.values()]
        return sorted(rows, key=lambda r: r["line"])[:200]

    def impact(self, project: str, path: str) -> list[dict[str, Any]]:
        graph = self.projects.get(project, GraphData())
        target = f"{project}|{path}"
        importers: dict[str, set[str]] = {}
        for a, b in graph.relationships.get("IMPORTS", ()):
            importers.setdefault(b, set()).add(a)
        seen: set[str] = set()
        frontier = {target}
        for _ in range(4):
            frontier = {a for node in frontier for a in importers.get(node, ())} - seen
            seen |= frontier
        modules = graph.nodes.get("Module", {})
        return [{"path": modules[nid]["path"]} for nid in sorted(seen) if nid in modules][:200]

    def close(self) -> None:
        return None


def sink_from_environment() -> tuple[GraphSink | None, str | None]:
    """Return (sink, problem). Never raises: a bad configuration just leaves the graph disabled."""
    try:
        config = GraphConfig.from_env()
    except ValueError as exc:
        return None, str(exc)
    return (Neo4jSink(config), None) if config else (None, None)
