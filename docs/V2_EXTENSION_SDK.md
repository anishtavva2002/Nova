# Nova v2.0 — Extension SDK foundation

This release adds manifest-based discovery, explicit trust, manifest-hash binding, capability grants, command registration, loading and revocation.

## Install layout

Place a reviewed extension under %USERPROFILE%\.nova\extensions\sample_tool\ with manifest.json and plugin.py. Manifest fields: name, version, api_version (1), description, publisher, entrypoint (plugin.py:create_extension), and capabilities (a list of Nova capability strings). The factory receives ExtensionAPI and registers commands with api.register_command(command_id, description, Capability, handler).

## CLI

Run nova --unified, then use: extensions list; extensions inspect sample_tool; extensions trust sample_tool personal; extensions load sample_tool; extensions commands sample_tool; extensions run sample_tool hello {"name":"Nova"}; extensions revoke sample_tool.

## Security warning

Discovery validates manifests and does not import code. Trust is stored locally and bound to the SHA-256 hash of the manifest; changing the manifest invalidates the trust record. Loading requires explicit trust and grants. Revocation removes grants and unloads the extension.

Python extensions execute in-process with the current user's operating-system privileges. Capability checks are cooperative API boundaries, not a sandbox: malicious Python can bypass them. Only load source you have reviewed and trust. No marketplace, signature verification, automatic installation or Aegis isolation is included yet. Aegis integration must provide real process/container isolation before Nova supports untrusted extensions.
