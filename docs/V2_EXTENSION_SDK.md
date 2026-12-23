# Nova v2.0 — Extension SDK foundation

This release adds manifest-based discovery, explicit trust, content-hash binding (manifest and every source file), capability grants, command registration, loading and revocation.

## Install layout

Place a reviewed extension under %USERPROFILE%\\.nova\\extensions\\sample_tool\\ with manifest.json and plugin.py. Manifest fields: name, version, api_version (1), description, publisher, entrypoint (plugin.py:create_extension), and capabilities (a list of Nova capability strings). The factory receives ExtensionAPI and registers commands with api.register_command(command_id, description, Capability, handler).

## CLI

Run nova --unified, then use: extensions list; extensions inspect sample_tool; extensions trust sample_tool personal; extensions load sample_tool; extensions commands sample_tool; extensions run sample_tool hello {"name":"Nova"}; extensions revoke sample_tool.

## Security warning

Discovery validates manifests and does not import code. Trust is stored locally and bound to a SHA-256 digest of every file in the extension folder (``__pycache__`` excluded); changing the manifest or any source file invalidates the trust record. Symlinks inside an extension are rejected. Loading requires explicit trust and grants. Revocation removes grants and unloads the extension.

By default, extensions execute in separate restricted worker processes, not inside Nova's main process. The compatibility option `NOVA_EXTENSIONS_INPROCESS=1` (or `isolated=False`) disables this separation and should only be used for reviewed, trusted code. Capability checks and Python audit hooks are defense-in-depth, not a hardened sandbox. Only load source you have reviewed and trust. No marketplace, publisher-signature verification or automatic installation is included. Nova's extension security remains independent of Aegis.

## Isolation

Loaded extensions run in a restricted worker process (see SECURITY.md). The worker executes a digest-verified private snapshot, receives a scrubbed environment, and waits for a parent bootstrap handshake. On Windows, a Job Object is assigned before extension code runs, enforcing a 512 MiB process-memory cap, 50% CPU hard cap, 8-process limit and kill-on-job-close. POSIX resource limits cap address space at 2 GiB and file size at 16 MiB. Handlers receive and return JSON-serializable data, `print` output is discarded, and persistent data belongs in `api.data_dir`. Commands time out after 30 seconds. Python audit hooks deny network, process and out-of-folder write operations unless the extension requested and was granted the matching capability. These controls are not a substitute for an OS sandbox when running untrusted code.
