# Nova v2.1.3 — Intelligent Skill Orchestration

Nova v2.1.3 adds a review-first task planning boundary on top of the existing deterministic command router and policy-mediated executor.

## Commands

- `plan <command>` — create a plan without running it.
- `plan <command> then <command>` — compose up to eight installed commands in order.
- `plans list` — list plans created in this Nova session.
- `approve plan <plan-id>` — explicitly approve a pending plan.
- `execute plan <plan-id>` — execute an approved plan.

Example:

```text
plan inspect project . then index project .
approve plan <plan-id>
execute plan <plan-id>
```

## Security and execution guarantees

- Every step must resolve through Nova's existing deterministic `Planner`; unknown steps are rejected.
- Planning does not execute actions or call an LLM.
- Creating, approving and executing plans requires an authenticated Nova session.
- A plan is not executable until the user approves its generated plan ID.
- All step capabilities are preflighted before the first action, preventing partial execution due to a later missing permission.
- Execution uses the existing `ActionExecutor`, fixed action dispatch, and policy checks.
- Approval does not grant capabilities or bypass authentication, filesystem confinement, or execution policy.
- Commands are bounded to eight steps and 2,000 characters.
- There is no shell-string evaluation, Python `eval`, or model-generated executable code.
- Existing workflow approval gates remain in force; a plan approval is an additional explicit approval boundary.

## Current limitations

- Plans are held in memory and are lost when Nova exits. Persistent plan storage and resume semantics are future work.
- Natural-language decomposition is deliberately conservative: steps are separated by the explicit word `then`, and each step must already be a supported Nova command.
- The feature does not yet plan arbitrary personal skills or third-party extension calls.
- Approval authorizes the exact reviewed plan for this session; it does not grant new capabilities or override policy.

Plans are held in memory for the current Nova session and are not resumed after restart.

This milestone favors predictable, auditable execution over pretending that unsupported tasks can be automated.
