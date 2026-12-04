"""Human approval gate: the owner signs off on money, publishing and launches."""

from __future__ import annotations

import threading
import time
from typing import Callable

from .config import Settings
from .store import Store


class ApprovalGate:
    def __init__(self, store: Store, settings: Settings,
                 prompt: Callable[[str], str] = input,
                 printer: Callable[[str], None] = print):
        self.store = store
        self.settings = settings
        self._prompt = prompt
        self._print = printer
        self._cli_lock = threading.Lock()  # one question on the terminal at a time

    def request(self, run_id: int | None, requester: str, action: str, details: str,
                amount_usd: float = 0.0) -> tuple[bool, str]:
        aid = self.store.create_approval(run_id, requester, action, details, amount_usd)
        self.store.audit(run_id, requester, "approval_requested",
                         {"id": aid, "action": action, "amount_usd": amount_usd})
        mode = self.settings.approval_mode
        if mode == "auto-approve":
            self.store.decide_approval(aid, True, "policy:auto-approve")
        elif mode == "auto-deny":
            self.store.decide_approval(aid, False, "policy:auto-deny")
        elif mode == "cli":
            self._ask_cli(aid, requester, action, details, amount_usd)
        else:
            self._wait_for_dashboard(aid)
        row = self.store.get_approval(aid) or {}
        ok = row.get("status") == "approved"
        self.store.audit(run_id, row.get("decided_by") or "owner",
                         "approval_" + ("granted" if ok else "denied"), {"id": aid})
        return ok, row.get("note") or ""

    def _ask_cli(self, aid: int, requester: str, action: str, details: str,
                 amount: float) -> None:
        with self._cli_lock:
            self._print("\n" + "=" * 60)
            self._print(f"🔐 طلب موافقة #{aid} من {requester}")
            self._print(f"الإجراء: {action}")
            self._print(f"التفاصيل: {details}")
            if amount:
                self._print(f"المبلغ: ${amount:,.2f}")
            try:
                answer = self._prompt("هل توافق؟ approve? [y/N]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = ""
            ok = answer in ("y", "yes", "نعم", "ن")
            note = "" if ok else "Owner did not approve."
            self.store.decide_approval(aid, ok, "owner:cli", note)
            self._print("=" * 60 + "\n")

    def _wait_for_dashboard(self, aid: int) -> None:
        deadline = time.monotonic() + self.settings.approval_timeout_s
        while time.monotonic() < deadline:
            row = self.store.get_approval(aid)
            if row and row["status"] != "pending":
                return
            time.sleep(0.5)
        self.store.decide_approval(aid, False, "timeout", "No decision before the timeout.")
