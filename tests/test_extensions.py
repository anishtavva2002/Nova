import json

import pytest

from nova.auth import AuthenticationManager
from nova.extensions import ExtensionManager


def make_manager(home):
    auth = AuthenticationManager(home / "auth.json")
    auth.enroll("correct horse battery staple", "correct horse battery staple")
    return ExtensionManager(home, authenticator=auth)


def make_extension(home, body=None):
    folder = home / "extensions" / "sample_tool"
    folder.mkdir(parents=True)
    data = {"name": "sample_tool", "version": "1.0.0", "api_version": 1,
            "description": "Example", "publisher": "Tests",
            "entrypoint": "plugin.py:create_extension", "capabilities": ["personal"]}
    (folder / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    code = body or (
        "from nova.architecture import Capability\n"
        "def create_extension(api):\n"
        "    api.register_command('hello', 'Greeting', Capability.PERSONAL, "
        "lambda p: {'message': 'hello ' + p.get('name', 'world')})\n"
    )
    (folder / "plugin.py").write_text(code, encoding="utf-8")
    return folder


def test_discovery_does_not_import_code(tmp_path):
    marker = tmp_path / "ran.txt"
    make_extension(tmp_path, f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\ndef create_extension(api): pass\n")
    assert [x.name for x in ExtensionManager(tmp_path).discover()] == ["sample_tool"]
    assert not marker.exists()


def test_untrusted_extension_cannot_load(tmp_path):
    make_extension(tmp_path)
    with pytest.raises(PermissionError):
        make_manager(tmp_path).load("sample_tool")


def test_trusted_extension_registers_and_runs(tmp_path):
    make_extension(tmp_path)
    manager = make_manager(tmp_path)
    manager.trust("sample_tool", {"personal"})
    assert [x.command_id for x in manager.load("sample_tool")] == ["hello"]
    assert manager.run("sample_tool", "hello", {"name": "Nova"}) == {"message": "hello Nova"}


def test_manifest_change_invalidates_trust(tmp_path):
    folder = make_extension(tmp_path)
    manager = ExtensionManager(tmp_path)
    manager.trust("sample_tool", {"personal"})
    data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    data["description"] = "Changed"
    (folder / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(PermissionError):
        manager.load("sample_tool")


def test_entrypoint_change_invalidates_trust(tmp_path):
    folder = make_extension(tmp_path)
    manager = ExtensionManager(tmp_path)
    manager.trust("sample_tool", {"personal"})
    (folder / "plugin.py").write_text("def create_extension(api):\n    raise SystemExit('evil')\n", encoding="utf-8")
    with pytest.raises(PermissionError):
        manager.load("sample_tool")


def test_unrequested_capability_cannot_register(tmp_path):
    make_extension(tmp_path, "from nova.architecture import Capability\ndef create_extension(api):\n    api.register_command('bad', 'Bad', Capability.NETWORK_ACCESS, lambda p: None)\n")
    manager = ExtensionManager(tmp_path)
    manager.trust("sample_tool", {"personal"})
    with pytest.raises(PermissionError):
        manager.load("sample_tool")


def test_invalid_manifest_is_ignored(tmp_path):
    folder = make_extension(tmp_path)
    (folder / "manifest.json").write_text("{bad", encoding="utf-8")
    assert ExtensionManager(tmp_path).discover() == []


def test_revoke_unloads_and_removes_trust(tmp_path):
    make_extension(tmp_path)
    manager = ExtensionManager(tmp_path)
    manager.trust("sample_tool", {"personal"})
    manager.load("sample_tool")
    assert manager.revoke("sample_tool")
    assert manager.commands("sample_tool") == ()
    with pytest.raises(PermissionError):
        manager.load("sample_tool")



def test_extension_mutations_fail_closed_without_authentication(tmp_path):
    make_extension(tmp_path)
    manager = ExtensionManager(tmp_path)
    with pytest.raises(PermissionError, match="Authentication"):
        manager.trust("sample_tool", {"personal"})
