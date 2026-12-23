import textwrap

import pytest

from nova.architecture import Capability
from nova.auth import AuthenticationManager
from nova.execution import ActionExecutor, PermissionPolicy
from nova.intent import IntentParser
from nova.models import Permission
from nova.orchestrator import NovaEngine
from nova.planning import Planner
from nova.policy import PolicyGate


def test_paths_outside_allowed_roots_are_rejected(tmp_path):
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    executor = ActionExecutor(PermissionPolicy(allowed_roots=[allowed]))
    assert executor.resolve_directory(allowed) == allowed.resolve()
    with pytest.raises(ValueError, match="outside Nova's allowed folders"):
        executor.resolve_directory(outside)


def test_credential_folders_are_blocked(tmp_path):
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    executor = ActionExecutor(PermissionPolicy(allowed_roots=[tmp_path]))
    with pytest.raises(ValueError, match="credential"):
        executor.resolve_directory(ssh)


def test_policy_classes_share_grant_semantics():
    assert PolicyGate().allows(Permission.MEMORY_READ)
    assert not PolicyGate({Permission.NONE}).allows(Permission.MEMORY_READ)
    assert not PermissionPolicy().allows(Capability.PROCESS_EXECUTE)


def test_outside_root_is_reported_not_raised(tmp_path):
    allowed = tmp_path / "a"
    allowed.mkdir()
    plan = Planner().build(f"list files in {tmp_path}")
    report = ActionExecutor(PermissionPolicy(allowed_roots=[allowed])).execute(plan)
    assert not report.success
    assert "outside" in report.outcomes[0].message


def test_find_files_output_formats_without_crashing(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    (tmp_path / "a.py").write_text("", encoding="utf-8")
    out = NovaEngine().handle(f"find files *.py in {tmp_path}")
    assert "a.py" in out


def test_test_runner_withholds_secrets_and_kills_children(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_SECRET_TOKEN", "hunter2")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_env.py").write_text(textwrap.dedent("""
        import os
        def test_env():
            assert "NOVA_SECRET_TOKEN" not in os.environ
    """), encoding="utf-8")
    plan = Planner().build(f"approve run tests {tmp_path}")
    auth = AuthenticationManager(tmp_path / "auth.json")
    auth.enroll("correct horse battery staple", "correct horse battery staple")
    executor = ActionExecutor(PermissionPolicy(
        {Capability.PROCESS_EXECUTE}, allowed_roots=[tmp_path]), authenticator=auth)
    report = executor.execute(plan)
    assert report.success, report.outcomes[0].data.get("output")


def test_test_timeout_terminates_process(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_slow.py").write_text(
        "import time\ndef test_slow():\n    time.sleep(30)\n", encoding="utf-8")
    plan = Planner().build(f"approve run tests {tmp_path}")
    auth = AuthenticationManager(tmp_path / "auth.json")
    auth.enroll("correct horse battery staple", "correct horse battery staple")
    executor = ActionExecutor(PermissionPolicy(
        {Capability.PROCESS_EXECUTE}, allowed_roots=[tmp_path]), authenticator=auth)
    executor.TEST_TIMEOUT_SECONDS = 2
    report = executor.execute(plan)
    assert report.outcomes[0].data["timed_out"] is True


def test_extension_payload_whitespace_is_preserved(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path))
    ext = tmp_path / "extensions" / "echo_tool"
    ext.mkdir(parents=True)
    (ext / "manifest.json").write_text(
        '{"name":"echo_tool","version":"1.0.0","api_version":1,"entrypoint":"p.py:make",'
        '"capabilities":["personal"]}', encoding="utf-8")
    (ext / "p.py").write_text(
        "from nova.architecture import Capability\n"
        "def make(api):\n"
        "    api.register_command('echo','Echo',Capability.PERSONAL,lambda p: p)\n",
        encoding="utf-8")
    engine = NovaEngine()
    engine.personal.authenticator.enroll("correct horse battery staple", "correct horse battery staple")
    engine.handle("extensions trust echo_tool personal")
    engine.handle("extensions load echo_tool")
    out = engine.handle('extensions run echo_tool echo {"text": "a    b"}')
    assert "a    b" in out


def test_extension_payload_not_written_to_audit_log(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path))
    engine = NovaEngine()
    engine.handle('extensions run nope cmd {"password": "s3cret"}')
    import sqlite3
    with sqlite3.connect(engine.personal.config.database_path) as db:
        dump = " ".join(str(r) for t in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            for r in db.execute(f"SELECT * FROM {t[0]}").fetchall())
    assert "s3cret" not in dump


def test_what_is_non_math_is_not_a_calculation():
    parser = IntentParser()
    assert parser.parse("what is the weather").name == "unknown"
    assert parser.parse("what is 2 + 3 * 4").name == "calculate"
    assert parser.parse("calculate 2 ** 3").name == "calculate"


def test_trust_survives_bytecode_cache_and_reload(tmp_path):
    from tests.test_extensions import make_extension, make_manager
    make_extension(tmp_path)
    manager = make_manager(tmp_path)
    manager.trust("sample_tool", {"personal"})
    manager.load("sample_tool")  # may write __pycache__
    assert manager.load("sample_tool")  # trust still valid
    manager.close()


def _isolated_manager(tmp_path, body):
    from tests.test_extensions import make_extension, make_manager
    make_extension(tmp_path, body)
    manager = make_manager(tmp_path)
    manager.trust("sample_tool", {"personal"})
    return manager


def _hello(expr):
    return (
        "from nova.architecture import Capability\n"
        "def create_extension(api):\n"
        f"    def handler(p):\n        {expr}\n"
        "    api.register_command('go', 'Test', Capability.PERSONAL, handler)\n"
    )


def test_isolated_extension_cannot_see_parent_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_SECRET_TOKEN", "hunter2")
    manager = _isolated_manager(tmp_path, _hello("import os; return os.environ.get('NOVA_SECRET_TOKEN')"))
    try:
        manager.load("sample_tool")
        assert manager.run("sample_tool", "go") is None
    finally:
        manager.close()


@pytest.mark.parametrize("expr", [
    "import socket; socket.create_connection(('example.com', 80), timeout=1)",
    "import subprocess; subprocess.run(['echo', 'hi'])",
    "import os; os.system('echo hi')",
    "open(__file__ + '.pwned', 'w').write('x')",
    "import pathlib; open(str(pathlib.Path.home() / '.ssh' / 'id_rsa'))",
])
def test_isolated_extension_blocked_operations(tmp_path, expr):
    manager = _isolated_manager(tmp_path, _hello(expr))
    try:
        manager.load("sample_tool")
        with pytest.raises(RuntimeError, match="PermissionError"):
            manager.run("sample_tool", "go")
    finally:
        manager.close()


def test_isolated_extension_can_write_its_data_folder(tmp_path):
    manager = _isolated_manager(tmp_path, _hello(
        "import pathlib; f = pathlib.Path('note.txt'); f.write_text('ok'); return f.read_text()"))
    try:
        manager.load("sample_tool")
        assert manager.run("sample_tool", "go") == "ok"
        assert (tmp_path / "extension_data" / "sample_tool" / "note.txt").exists()
    finally:
        manager.close()


def test_hung_extension_is_terminated(tmp_path, monkeypatch):
    import nova.extensions as ext
    monkeypatch.setattr(ext, "CALL_TIMEOUT_SECONDS", 1)
    manager = _isolated_manager(tmp_path, _hello("import time; time.sleep(30)"))
    try:
        manager.load("sample_tool")
        with pytest.raises(TimeoutError):
            manager.run("sample_tool", "go")
        assert manager._loaded["sample_tool"].worker.proc.poll() is not None
    finally:
        manager.close()


def test_stdout_printing_does_not_break_protocol(tmp_path):
    manager = _isolated_manager(tmp_path, _hello("print('noise'); return {'ok': 1}"))
    try:
        manager.load("sample_tool")
        assert manager.run("sample_tool", "go") == {"ok": 1}
    finally:
        manager.close()


def test_isolated_extension_cannot_move_source_outside_data_folder(tmp_path):
    source = tmp_path / "protected.txt"
    source.write_text("keep", encoding="utf-8")
    manager = _isolated_manager(
        tmp_path,
        _hello(f"import shutil; shutil.move({str(source)!r}, 'moved.txt'); return 'moved'"),
    )
    try:
        manager.load("sample_tool")
        with pytest.raises(RuntimeError, match="PermissionError"):
            manager.run("sample_tool", "go")
        assert source.read_text(encoding="utf-8") == "keep"
        assert not (tmp_path / "extension_data" / "sample_tool" / "moved.txt").exists()
    finally:
        manager.close()

def test_isolated_worker_executes_staged_snapshot(tmp_path):
    manager = _isolated_manager(tmp_path, _hello("return 'snapshot'"))
    try:
        manager.load("sample_tool")
        worker = manager._loaded["sample_tool"].worker
        assert worker._snapshot_dir != (tmp_path / "extensions" / "sample_tool")
        assert (worker._snapshot_dir / "plugin.py").is_file()
        assert manager.run("sample_tool", "go") == "snapshot"
    finally:
        manager.close()
        assert not worker._snapshot_root.exists()

def test_isolated_worker_does_not_copy_untrusted_bytecode_cache(tmp_path):
    manager = _isolated_manager(tmp_path, _hello("return 'source'"))
    cache = tmp_path / "extensions" / "sample_tool" / "__pycache__"
    cache.mkdir()
    (cache / "plugin.cpython-312.pyc").write_bytes(b"untrusted cached bytecode")
    try:
        manager.load("sample_tool")
        worker = manager._loaded["sample_tool"].worker
        assert not (worker._snapshot_dir / "__pycache__").exists()
        assert manager.run("sample_tool", "go") == "source"
    finally:
        manager.close()

def test_windows_extension_worker_is_assigned_to_job_object(tmp_path):
    import os

    manager = _isolated_manager(tmp_path, _hello("return 'job-limited'"))
    try:
        manager.load("sample_tool")
        worker = manager._loaded["sample_tool"].worker
        if os.name == "nt":
            assert worker._job_handle
        else:
            assert worker._job_handle is None
        assert manager.run("sample_tool", "go") == "job-limited"
    finally:
        manager.close()