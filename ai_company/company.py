"""The company: wires the org chart, shared store, LLM backend and approvals."""

from __future__ import annotations

import threading
from typing import Callable

from .agent import AgentRunner, BudgetExceeded
from .approvals import ApprovalGate
from .config import Settings
from .llm import AnthropicBackend, Backend, MockBackend
from .org import Org
from .store import Store

EventListener = Callable[[int | None, str, str, str], None]


class Company:
    def __init__(self, settings: Settings | None = None, org: Org | None = None,
                 backend: Backend | None = None, store: Store | None = None,
                 approvals: ApprovalGate | None = None):
        self.settings = settings or Settings.from_env()
        self.settings.validate()
        self.org = org or Org.load()
        self.store = store or Store(self.settings.db_path)
        self.settings.workspace.mkdir(parents=True, exist_ok=True)
        if backend is None:
            backend = MockBackend() if self.settings.backend == "mock" else AnthropicBackend()
        self.backend = backend
        self.approvals = approvals or ApprovalGate(self.store, self.settings)
        self._listeners: list[EventListener] = []
        self._listener_lock = threading.Lock()

    # -- events ----------------------------------------------------------
    def on_event(self, fn: EventListener) -> None:
        self._listeners.append(fn)

    def log(self, run_id: int | None, actor: str, action: str, detail: str) -> None:
        self.store.audit(run_id, actor, action, detail)
        with self._listener_lock:
            for fn in self._listeners:
                try:
                    fn(run_id, actor, action, detail)
                except Exception:
                    pass

    # -- budget ----------------------------------------------------------
    def check_budget(self) -> None:
        spent = self.store.total_cost()
        if spent >= self.settings.max_cost_usd:
            raise BudgetExceeded(
                f"AI budget exhausted: ${spent:.4f} of ${self.settings.max_cost_usd:.2f}")

    # -- work ------------------------------------------------------------
    def run_agent(self, role_id: str, title: str, instructions: str, run_id: int,
                  parent_task_id: int | None, created_by: str, depth: int = 0) -> str:
        role = self.org.roles[role_id]
        task_id = self.store.create_task(run_id, role_id, created_by, title, instructions,
                                         parent_task_id)
        self.store.update_task(task_id, "in_progress")
        self.log(run_id, created_by, "assigned", f"#{task_id} → {role_id}: {title}")
        try:
            result = AgentRunner(self, role, run_id, task_id, depth).run(title, instructions)
            status = "done"
        except BudgetExceeded as e:
            result, status = f"Stopped: {e}", "blocked"
        except Exception as e:  # an API or code failure stays inside this task
            result, status = f"Failed: {type(e).__name__}: {e}", "failed"
        self.store.update_task(task_id, status, result)
        self.log(run_id, role_id, f"task_{status}", f"#{task_id}: {result[:200]}")
        return f"[{role.title} / {role_id}, task #{task_id}, {status}]\n{result}"

    def run_goal(self, goal: str) -> dict:
        run_id = self.store.create_run(goal)
        self.log(run_id, "owner", "goal", goal)
        root = self.org.root
        result = self.run_agent(root.id, title=goal[:120], instructions=goal, run_id=run_id,
                                parent_task_id=None, created_by="owner", depth=0)
        tasks = self.store.list_tasks(run_id)
        status = "done" if tasks and tasks[0]["status"] == "done" else (
            tasks[0]["status"] if tasks else "failed")
        self.store.finish_run(run_id, status, result)
        return {"run_id": run_id, "status": status, "result": result,
                "tasks": len(tasks), "cost_usd": self.store.total_cost(run_id)}
