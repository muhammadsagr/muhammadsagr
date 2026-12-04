"""Web dashboard: watch the company work, give it goals, approve actions.

Standard library only. Binds to 127.0.0.1 by default.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .company import Company

PAGE = (Path(__file__).with_name("static") / "dashboard.html")


class DashboardApp:
    def __init__(self, company: Company):
        self.company = company
        self._run_thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._run_thread is not None and self._run_thread.is_alive()

    def start_goal(self, goal: str) -> bool:
        with self._lock:
            if self.running:
                return False
            self._run_thread = threading.Thread(
                target=self.company.run_goal, args=(goal,), daemon=True)
            self._run_thread.start()
            return True

    def state(self, run_id: int | None = None) -> dict:
        st = self.company.store
        runs = st.list_runs(20)
        if run_id is None and runs:
            run_id = runs[0]["id"]
        return {
            "org": self.company.org.to_dict(),
            "runs": runs,
            "run_id": run_id,
            "running": self.running,
            "backend": self.company.backend.name,
            "model": self.company.settings.model,
            "tasks": st.list_tasks(run_id) if run_id else [],
            "audit": st.list_audit(150, run_id=run_id) if run_id else [],
            "messages": st.list_messages(50),
            "memory": st.list_memory(50),
            "approvals": st.list_approvals(limit=50),
            "usage": st.usage_by_department(),
            "expenses": st.list_expenses(50),
            "total_cost": st.total_cost(),
            "budget": self.company.settings.max_cost_usd,
        }

    def list_files(self) -> list[str]:
        root = self.company.settings.workspace.resolve()
        if not root.exists():
            return []
        return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())[:500]

    def read_file(self, rel: str) -> str | None:
        root = self.company.settings.workspace.resolve()
        p = (root / rel).resolve()
        if not p.is_relative_to(root) or not p.is_file():
            return None
        return p.read_text(encoding="utf-8", errors="replace")[:200_000]


def make_handler(app: DashboardApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "AICompany/0.1"

        def log_message(self, fmt: str, *args) -> None:  # keep the terminal quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data) -> None:
            self._send(code, json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _body(self) -> dict | None:
            # Requiring a JSON content type blocks simple cross-site form posts.
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return None
            length = min(int(self.headers.get("Content-Length") or 0), 100_000)
            try:
                return json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return None

        def do_GET(self) -> None:
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path in ("/", "/index.html"):
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/state":
                run = q.get("run", [None])[0]
                self._json(200, app.state(int(run) if run and run.isdigit() else None))
            elif url.path == "/api/files":
                self._json(200, {"files": app.list_files()})
            elif url.path == "/api/file":
                content = app.read_file(q.get("path", [""])[0])
                if content is None:
                    self._json(404, {"error": "not found"})
                else:
                    self._json(200, {"content": content})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            url = urlparse(self.path)
            body = self._body()
            if body is None:
                self._json(415, {"error": "send JSON with Content-Type: application/json"})
                return
            if url.path == "/api/runs":
                goal = str(body.get("goal", "")).strip()
                if not goal:
                    self._json(400, {"error": "goal is required"})
                elif not app.start_goal(goal[:4000]):
                    self._json(409, {"error": "a run is already in progress"})
                else:
                    self._json(202, {"ok": True})
            elif url.path.startswith("/api/approvals/"):
                aid = url.path.rsplit("/", 1)[-1]
                decision = body.get("decision")
                if not aid.isdigit() or decision not in ("approve", "deny"):
                    self._json(400, {"error": "decision must be approve or deny"})
                    return
                ok = app.company.store.decide_approval(
                    int(aid), decision == "approve", "owner:dashboard", str(body.get("note", "")))
                self._json(200 if ok else 409, {"ok": ok})
            else:
                self._json(404, {"error": "not found"})

    return Handler


def serve(company: Company, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    app = DashboardApp(company)
    server = ThreadingHTTPServer((host, port), make_handler(app))
    server.app = app  # type: ignore[attr-defined]
    return server
