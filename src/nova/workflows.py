"""Persistent, resumable, approval-gated workflow orchestration."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nova.architecture import ActionPlan, Capability, Domain, PlanStep
from nova.execution import ActionExecutor


class WorkflowStore:
    """SQLite-backed workflow state, step history and rollback audit records."""

    def __init__(self, database_path: str | Path | None = None) -> None:
        if database_path is None:
            home = Path(os.environ.get("NOVA_HOME", Path.home() / ".nova")).expanduser()
            database_path = home / "workflows.db"
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database_path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    root TEXT NOT NULL,
                    status TEXT NOT NULL,
                    approved INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    description TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    requires_approval INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    result_json TEXT,
                    started_at TEXT,
                    completed_at TEXT,
                    UNIQUE(workflow_id, position)
                );
                CREATE TABLE IF NOT EXISTS rollback_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
                    step_id INTEGER NOT NULL REFERENCES workflow_steps(id) ON DELETE CASCADE,
                    strategy TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_workflow_steps_state
                    ON workflow_steps(workflow_id, status, position);
                CREATE INDEX IF NOT EXISTS idx_rollback_workflow
                    ON rollback_records(workflow_id, id);
            """)

    @staticmethod
    def now() -> str:
        return datetime.now(UTC).isoformat()

    def create(self, kind: str, root: str | Path) -> str:
        clean_root = str(Path(root).expanduser().resolve())
        if kind not in {"inspect", "test"}:
            raise ValueError("Workflow type must be 'inspect' or 'test'.")
        workflow_id = uuid.uuid4().hex[:12]
        specs = [
            ("project.inspect", "Inspect repository inventory", Capability.PROJECT_INSPECT, False),
            ("developer.index", "Index Python symbols", Capability.PROJECT_INSPECT, False),
            ("developer.explain", "Summarize static project architecture", Capability.PROJECT_INSPECT, False),
        ]
        if kind == "test":
            specs.extend([
                ("tests.preview", "Preview the test command", Capability.PROJECT_INSPECT, False),
                ("tests.run", "Run pytest (executes project code)", Capability.PROCESS_EXECUTE, True),
            ])
        now = self.now()
        with self._connect() as db:
            db.execute(
                "INSERT INTO workflows(id,name,kind,root,status,approved,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (workflow_id, f"{kind.title()} project: {clean_root}", kind, clean_root, "pending", 0, now, now),
            )
            for position, (action, description, capability, needs_approval) in enumerate(specs, 1):
                args = {"path": clean_root}
                db.execute(
                    """INSERT INTO workflow_steps
                    (workflow_id,position,action,description,arguments_json,capability,requires_approval,status)
                    VALUES(?,?,?,?,?,?,?,'pending')""",
                    (workflow_id, position, action, description, json.dumps(args), capability.value, int(needs_approval)),
                )
        return workflow_id

    def get(self, workflow_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM workflows WHERE id=?", (workflow_id,)).fetchone()
            if row is None:
                return None
            steps = db.execute(
                "SELECT * FROM workflow_steps WHERE workflow_id=? ORDER BY position", (workflow_id,)
            ).fetchall()
            rollbacks = db.execute(
                "SELECT * FROM rollback_records WHERE workflow_id=? ORDER BY id", (workflow_id,)
            ).fetchall()
        return {
            **dict(row),
            "approved": bool(row["approved"]),
            "steps": [self._step_dict(item) for item in steps],
            "rollback_records": [dict(item) for item in rollbacks],
        }

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id,name,kind,root,status,approved,created_at,updated_at "
                "FROM workflows ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 100)),)
            ).fetchall()
        return [{**dict(row), "approved": bool(row["approved"])} for row in rows]

    def approve(self, workflow_id: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT kind,status FROM workflows WHERE id=?", (workflow_id,)).fetchone()
            if row is None or row["kind"] != "test" or row["status"] in {"completed", "cancelled"}:
                return False
            db.execute(
                "UPDATE workflows SET approved=1,updated_at=? WHERE id=?",
                (self.now(), workflow_id),
            )
        return True

    def pending_steps(self, workflow_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM workflow_steps WHERE workflow_id=? ORDER BY position", (workflow_id,)
            ).fetchall()
        return [self._step_dict(row) for row in rows]

    def set_step(self, step_id: int, status: str, result: dict[str, Any] | None = None) -> None:
        now = self.now()
        with self._connect() as db:
            db.execute(
                """UPDATE workflow_steps SET status=?,result_json=?,
                started_at=CASE WHEN ?='running' THEN ? ELSE started_at END,
                completed_at=CASE WHEN ? IN ('completed','failed','blocked') THEN ? ELSE completed_at END
                WHERE id=?""",
                (status, json.dumps(result, ensure_ascii=False) if result is not None else None,
                 status, now, status, now, step_id),
            )

    def set_status(self, workflow_id: str, status: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE workflows SET status=?,updated_at=? WHERE id=?",
                (status, self.now(), workflow_id),
            )

    def recover_interrupted(self, workflow_id: str) -> None:
        """A process crash leaves 'running' steps; make them safe to retry."""
        with self._connect() as db:
            db.execute(
                "UPDATE workflow_steps SET status='pending',started_at=NULL "
                "WHERE workflow_id=? AND status='running'", (workflow_id,)
            )

    def add_rollback_record(self, workflow_id: str, step_id: int, strategy: str,
                            status: str, detail: str) -> None:
        with self._connect() as db:
            db.execute(
                """INSERT INTO rollback_records
                (workflow_id,step_id,strategy,status,detail,created_at) VALUES(?,?,?,?,?,?)""",
                (workflow_id, step_id, strategy, status, detail[:1000], self.now()),
            )

    @staticmethod
    def _step_dict(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["arguments"] = json.loads(item.pop("arguments_json"))
        item["result"] = json.loads(item["result_json"]) if item.get("result_json") else None
        item["requires_approval"] = bool(item["requires_approval"])
        return item


class WorkflowManager:
    """Runs predefined, bounded workflows through Nova's existing policy executor."""

    def __init__(self, executor: ActionExecutor, store: WorkflowStore | None = None) -> None:
        self.executor = executor
        self.store = store or WorkflowStore()

    def _require_authentication(self) -> None:
        if self.executor.authenticator is None:
            raise PermissionError("Authentication is required for workflow operations.")
        self.executor.authenticator.require_authenticated()

    def create(self, kind: str, root: str | Path) -> str:
        self._require_authentication()
        # Validate the root before persisting a workflow.
        self.executor.resolve_directory(root)
        return self.store.create(kind, root)

    def approve(self, workflow_id: str) -> bool:
        self._require_authentication()
        return self.store.approve(workflow_id)

    def run(self, workflow_id: str, resume: bool = False) -> dict[str, Any]:
        self._require_authentication()
        workflow = self.store.get(workflow_id)
        if workflow is None:
            raise ValueError(f"Workflow not found: {workflow_id}")
        if workflow["status"] == "completed":
            return workflow
        if workflow["status"] == "cancelled":
            raise ValueError("Cancelled workflows cannot be resumed.")
        self.store.recover_interrupted(workflow_id)
        self.store.set_status(workflow_id, "running")

        for step in self.store.pending_steps(workflow_id):
            if step["status"] == "completed":
                continue
            if step["requires_approval"] and not workflow["approved"]:
                self.store.set_status(workflow_id, "waiting_approval")
                self.store.set_step(step["id"], "blocked", {
                    "message": "Explicit workflow approval is required before running project tests.",
                    "data": {"execution_performed": False},
                })
                break

            self.store.set_step(step["id"], "running")
            plan = ActionPlan(
                domain=Domain.DEVELOPER,
                goal=step["description"],
                steps=(PlanStep(
                    step["action"], step["description"], step["arguments"],
                    Capability(step["capability"]),
                ),),
                requires_confirmation=step["requires_approval"],
                approved=bool(workflow["approved"]),
            )
            report = self.executor.execute(plan)
            outcome = report.outcomes[0] if report.outcomes else None
            result = {
                "success": bool(outcome and outcome.success),
                "message": outcome.message if outcome else "No execution result returned.",
                "data": outcome.data if outcome else {},
                "blocked": report.blocked,
            }
            if outcome and outcome.success:
                self.store.set_step(step["id"], "completed", result)
                # v1.5 workflows are read-only except the separately approved test
                # runner. Record the compensating-action policy rather than claiming
                # an automatic undo exists for arbitrary test side effects.
                if step["action"] == "tests.run":
                    self.store.add_rollback_record(
                        workflow_id, step["id"], "manual_review",
                        "not_automatically_reversible",
                        "Approved test code may have side effects. Review the recorded output and repository state manually; Nova did not modify source files.",
                    )
                else:
                    self.store.add_rollback_record(
                        workflow_id, step["id"], "not_required_read_only",
                        "not_required", "This workflow step was read-only.",
                    )
            else:
                state = "blocked" if report.blocked else "failed"
                self.store.set_step(step["id"], state, result)
                self.store.set_status(
                    workflow_id, "waiting_approval" if report.blocked and step["requires_approval"]
                    else "blocked" if report.blocked else "failed"
                )
                break

        current = self.store.get(workflow_id)
        statuses = [step["status"] for step in current["steps"]]
        if statuses and all(status == "completed" for status in statuses):
            self.store.set_status(workflow_id, "completed")
        elif current["status"] == "running":
            self.store.set_status(workflow_id, "paused")
        return self.store.get(workflow_id)

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.store.list(limit)
