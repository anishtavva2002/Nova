# Nova v1.5 — Unified Workflows

Nova v1.5 introduces persistent multi-step workflows on top of the v1.4 developer intelligence layer.

## Commands

    workflow create inspect <directory>
    workflow create test <directory>
    workflow list
    workflow show <workflow-id>
    workflow run <workflow-id>
    workflow resume <workflow-id>
    workflow approve <workflow-id>
    workflow rollback-records <workflow-id>

Workflow IDs are short local identifiers shown when a workflow is created.

## Workflow types

### inspect

Runs a fixed sequence:
1. Read the project inventory and Git status.
2. Index bounded Python source metadata using AST.
3. Produce a static architecture overview.

All steps are read-only. They do not import or execute repository code.

### test

Runs the inspection steps, previews the fixed pytest command, and pauses at an explicit approval gate. After reviewing the repository, approve the workflow:

    workflow approve <workflow-id>
    workflow resume <workflow-id>

The test runner uses the existing fixed pytest invocation, process capability policy, timeout and output cap. Test code is arbitrary project code and can have side effects. Nova's default policy does not grant process execution; approval records user intent but does not override a denied capability policy.

## Persistence and resumption

Workflow definitions, step states, results, timestamps and rollback/audit records are stored in a local SQLite database at:

    %USERPROFILE%\.nova\workflows.db

If Nova exits unexpectedly while a step is marked running, resumption safely resets that incomplete step to pending and retries it. Completed steps are retained and are not repeated. Failed or blocked steps remain visible and can be retried after the underlying issue is resolved.

## Rollback records and limits

Every completed step receives a persisted rollback/audit record. Read-only steps are marked `not_required_read_only`. The approved test runner is marked `manual_review` because arbitrary test code may have side effects that Nova cannot reliably reverse.

v1.5 does **not** implement automatic rollback of arbitrary project changes, file edits, Git operations or external side effects. It deliberately introduces the audit contract first; reversible mutation adapters require a future capability-specific design.

## Safety boundaries

- Workflow templates are fixed; user text is never interpreted as a shell command.
- The workflow runner delegates actions to Nova's existing capability policy and executor.
- No arbitrary shell command, arbitrary script or source-code modification is supported.
- Project indexing and architecture summaries remain static and bounded.
- Workflow history is local; no source files or workflow state are uploaded by Nova.
