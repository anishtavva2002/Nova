import pytest

from nova.architecture import Capability
from nova.auth import AuthenticationManager
from nova.developer import RepositoryIndexer
from nova.execution import ActionExecutor, PermissionPolicy
from nova.graph import GraphConfig, GraphError, InMemoryGraph, Neo4jSink, build_graph
from nova.orchestrator import NovaEngine
from nova.planning import Planner

GRAPH_GRANTS = PermissionPolicy.DEFAULT_GRANTED | {Capability.GRAPH_READ, Capability.GRAPH_WRITE}


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "pkg" / "base.py").write_text("class Base:\n    def run(self):\n        pass\n", encoding="utf-8")
    (root / "src" / "pkg" / "util.py").write_text("def helper():\n    def inner():\n        pass\n", encoding="utf-8")
    (root / "src" / "pkg" / "core.py").write_text(
        "from .base import Base\nfrom pkg import util\nimport pkg.base\n\nclass Core(Base):\n    def go(self):\n        pass\n",
        encoding="utf-8")
    (root / "src" / "pkg" / "cli.py").write_text("from pkg.core import Core\nimport os\n", encoding="utf-8")
    return root


def make_executor(tmp_path, sink):
    auth = AuthenticationManager(tmp_path / "auth.json")
    auth.enroll("correct horse battery staple", "correct horse battery staple")
    return ActionExecutor(
        PermissionPolicy(GRAPH_GRANTS, allowed_roots=[tmp_path]),
        graph=sink, authenticator=auth,
    )


def run(executor, text):
    report = executor.execute(Planner().build(text))
    return report


def test_build_graph_resolves_imports_and_structure(project):
    index = RepositoryIndexer().index(project, include_graph_data=True)
    graph = build_graph(index, str(project))
    imports = {(a.split("|")[1], b.split("|")[1]) for a, b in graph.relationships["IMPORTS"]}
    assert ("src/pkg/core.py", "src/pkg/base.py") in imports      # relative import + dotted import
    assert ("src/pkg/core.py", "src/pkg/util.py") in imports      # from pkg import submodule (src layout)
    assert ("src/pkg/cli.py", "src/pkg/core.py") in imports       # from pkg.core import Core
    assert not any(b.endswith("os.py") for _, b in imports)       # stdlib ignored
    assert len(graph.relationships["HAS_METHOD"]) == 2            # Base.run, Core.go
    assert len(graph.relationships["CONTAINS_SYMBOL"]) == 1       # helper -> inner
    assert graph.node_count == 1 + 5 + 2 + 4                      # project, modules, classes, functions


def test_rebuild_and_queries_through_executor(project, tmp_path):
    executor = make_executor(tmp_path, InMemoryGraph())
    assert run(executor, f"graph rebuild {project}").success
    stats = run(executor, f"graph stats {project}").outcomes[0].data
    assert {"label": "Module", "count": 5} in stats["nodes"]
    impact = run(executor, f"graph impact src/pkg/base.py in {project}").outcomes[0].data["rows"]
    assert [row["path"] for row in impact] == ["src/pkg/cli.py", "src/pkg/core.py"]  # transitive
    defines = run(executor, f"graph defines src/pkg/base.py in {project}").outcomes[0].data["rows"]
    assert [row["qualname"] for row in defines] == ["Base", "Base.run"]


def test_graph_actions_blocked_by_default_policy(project, tmp_path):
    executor = ActionExecutor(PermissionPolicy(allowed_roots=[tmp_path]))
    report = run(executor, f"graph rebuild {project}")
    assert report.blocked and "not configured" in report.outcomes[0].message


def test_unconfigured_graph_reports_how_to_enable(project, tmp_path):
    report = run(make_executor(tmp_path, None), "graph status")
    assert "NOVA_NEO4J_PASSWORD" in report.outcomes[0].message


def test_rebuild_respects_allowed_roots(project, tmp_path):
    auth = AuthenticationManager(tmp_path / "auth.json")
    auth.enroll("correct horse battery staple", "correct horse battery staple")
    executor = ActionExecutor(
        PermissionPolicy(GRAPH_GRANTS, allowed_roots=[tmp_path / "other"]),
        graph=InMemoryGraph(), authenticator=auth,
    )
    assert "outside" in run(executor, f"graph rebuild {project}").outcomes[0].message


def test_config_requires_password_and_local_host():
    assert GraphConfig.from_env({}) is None
    config = GraphConfig.from_env({"NOVA_NEO4J_PASSWORD": "s3cret"})
    assert config.uri.startswith("bolt://127.0.0.1") and "s3cret" not in repr(config)
    with pytest.raises(ValueError, match="non-local"):
        GraphConfig.from_env({"NOVA_NEO4J_PASSWORD": "x", "NOVA_NEO4J_URI": "bolt://db.example.com:7687"})
    assert GraphConfig.from_env({"NOVA_NEO4J_PASSWORD": "x", "NOVA_NEO4J_ALLOW_REMOTE": "1",
                                 "NOVA_NEO4J_URI": "bolt://db.example.com:7687"})


class FakeSession:
    def __init__(self, log, fail=False):
        self.log, self.fail = log, fail

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, **params):
        if self.fail:
            raise RuntimeError("boom with password s3cret")
        self.log.append((query, params))
        return [{"ok": 1}]


class FakeDriver:
    def __init__(self, fail=False):
        self.log, self.fail, self.closed = [], fail, False

    def session(self, database=None):
        return FakeSession(self.log, self.fail)

    def close(self):
        self.closed = True


def test_neo4j_sink_uses_parameters_only(project):
    hostile = "x'}) DETACH DELETE (n) //"
    driver = FakeDriver()
    sink = Neo4jSink(GraphConfig(password="p"), driver=driver)
    index = RepositoryIndexer().index(project, include_graph_data=True)
    sink.rebuild(str(project), build_graph(index, str(project)))
    sink.defines(hostile, hostile)
    sink.impact(hostile, hostile)
    queries = [query for query, _ in driver.log]
    assert any(q.startswith("CREATE CONSTRAINT") for q in queries)
    assert any("DETACH DELETE" in q for q in queries[:8])
    assert all(hostile not in q for q in queries)  # user text only ever travels as parameters
    assert driver.log[-1][1] == {"project": hostile, "path": hostile}


def test_neo4j_errors_are_wrapped_without_credentials():
    sink = Neo4jSink(GraphConfig(password="s3cret"), driver=FakeDriver(fail=True))
    with pytest.raises(GraphError) as info:
        sink.ping()
    assert "s3cret" not in str(info.value)


def test_missing_driver_gives_install_hint(monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "neo4j":
            raise ImportError("no neo4j")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(GraphError, match="nova\\[graph\\]"):
        Neo4jSink(GraphConfig(password="p")).ping()


def test_engine_enables_graph_only_when_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("NOVA_NEO4J_PASSWORD", raising=False)
    off = NovaEngine()
    assert off.executor.graph is None and not off.executor.policy.allows(Capability.GRAPH_WRITE)
    monkeypatch.setenv("NOVA_NEO4J_PASSWORD", "pw")
    on = NovaEngine()
    assert on.executor.graph is not None and on.executor.policy.allows(Capability.GRAPH_WRITE)
    monkeypatch.setenv("NOVA_NEO4J_URI", "bolt://db.example.com:7687")
    bad = NovaEngine()
    assert "disabled" in bad.handle("graph status") and "non-local" in bad.handle("graph status")
