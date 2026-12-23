# Security model

Nova is a local-first assistant. It makes no network calls in its core and accepts no
arbitrary shell commands. This file states what it does and does not protect against.

## What Nova enforces

- **Deterministic routing.** User text is matched against fixed patterns and turned into typed
  action plans. Text is never evaluated or passed to a shell.
- **Capability policy.** Every plan step needs a granted capability. `process.execute` is
  **denied by default**; approved test runs additionally require an explicit approval step.
- **Filesystem confinement.** Directory actions are limited to allowed roots: your home folder,
  the working directory, the system temp folder, and any folders in `NOVA_ALLOWED_ROOTS`
  (separate several with `;` on Windows, `:` elsewhere). Credential folders (`.ssh`, `.gnupg`,
  `.aws`, `.kube`, `.docker`, `.azure`) are always blocked.
- **No code execution on inspection.** Indexing uses the AST only. `git status` runs with
  `core.fsmonitor` and hooks disabled so a repository's own config cannot run commands.
- **Test runner limits.** Fixed command (`python -m pytest -q`), 60-second timeout that kills
  the whole process tree, and a scrubbed environment (API keys, tokens and cloud credentials
  are not passed through).
- **Extension trust is content-bound.** The trust record stores a digest of every file in the
  extension folder. Changing the manifest or any source file revokes trust until you trust it again.
- **Extension isolation.** Each loaded extension runs in a separate worker process
  (`python -I`) with a scrubbed environment, a 30-second per-call timeout (process tree killed),
  POSIX resource limits (2 GiB address space, 16 MiB maximum file size), and Windows Job
  Objects (512 MiB process-memory cap, 50% CPU hard cap, maximum 8 processes, and kill-on-job-
  close). A startup handshake ensures Windows limits are assigned before extension code runs.
  The worker verifies and executes a private digest-checked snapshot. An audit hook denies
  network access, process spawning, native-library loading and file writes outside
  `~/.nova/extension_data/<name>` unless the matching capability (`network.access`,
  `process.execute`, `filesystem.write`) was granted.
- **Optional Neo4j graph.** Disabled unless `NOVA_NEO4J_PASSWORD` is set. `graph.read`/`graph.write` are
  separate capabilities, non-loopback servers are refused without `NOVA_NEO4J_ALLOW_REMOTE=1`, only fixed
  parameterized Cypher is run, only structure metadata (never source text) is stored, and driver errors
  are reported without credentials. This is the one place Nova's core opens a network connection.
- **Review-first task plans.** Plan creation, approval and execution require authentication.
  Plans contain at most eight registered deterministic actions; approval does not grant
  capabilities or bypass the executor's policy.
- **Audit log.** Extension payloads are never written to the audit log.

## What Nova does NOT protect against

- **Extension isolation is not a hardened sandbox.** The worker still runs as your user.
  Windows Job Objects constrain process resources and lifetime, but do not provide filesystem
  or network isolation. Python audit hooks are defense-in-depth, not a security boundary; native
  code or OS interfaces may bypass them. Extensions can still read ordinary files your account
  can read (credential folders excepted). Linux/macOS do not yet have namespace/seccomp or
  equivalent OS sandboxing. Only trust code you have reviewed; use a container or VM for
  untrusted code.
- **Approved test runs execute project code.** `conftest.py` and tests can do anything your
  user can, including reading files. The scrubbed environment and timeout are guard rails,
  not isolation. Run untrusted projects in a container or VM.
- **Local attackers.** `~/.nova` (SQLite databases, trust records) is plain, unencrypted
  and writable by anyone with your account.

## Reporting a vulnerability

Please open a private security advisory on the GitHub repository (Security > Report a
vulnerability) rather than a public issue.
