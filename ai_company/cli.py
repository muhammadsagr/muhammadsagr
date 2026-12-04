"""Command line interface.

    python -m ai_company org                       # print the org chart
    python -m ai_company run "goal" [--mock]       # run the company on a goal
    python -m ai_company dashboard [--mock]        # web dashboard on :8765
    python -m ai_company status [--run ID]         # task board of a run
    python -m ai_company approvals                 # pending approvals
    python -m ai_company approve ID | deny ID      # decide one
"""

from __future__ import annotations

import argparse
import sys
import threading

from .config import APPROVAL_MODES, Settings
from .org import Org

ICONS = {"assigned": "📌", "goal": "🎯", "refused": "⛔", "turn_limit": "⏱️"}


def _settings(args: argparse.Namespace) -> Settings:
    s = Settings.from_env()
    if getattr(args, "mock", False):
        s.backend = "mock"
    if getattr(args, "approval", None):
        s.approval_mode = args.approval
    if getattr(args, "budget", None):
        s.max_cost_usd = args.budget
    if getattr(args, "model", None):
        s.model = args.model
    s.validate()
    return s


def _company(args: argparse.Namespace):
    from .company import Company  # deferred: `org` must work without the SDK

    return Company(_settings(args))


def _printer(org: Org):
    lock = threading.Lock()

    def show(run_id, actor, action, detail):
        name = org.roles[actor].title_ar if actor in org.roles else actor
        if action.startswith("tool:delegate_task"):
            icon = "📨"
        elif action.startswith("tool:"):
            icon = "🔧"
        elif action.startswith("task_done"):
            icon = "✅"
        elif "error" in action or "failed" in action or "blocked" in action:
            icon = "⚠️"
        elif action.startswith("approval"):
            icon = "🔐"
        else:
            icon = ICONS.get(action, "•")
        with lock:
            flat = " ".join(detail.split())
            print(f"{icon} {name:<22} {action:<24} {flat[:110]}", flush=True)

    return show


def cmd_org(args) -> int:
    org = Org.load()
    print(f"{org.name_ar} — {org.name}\n{org.mission}\n")
    print(org.render_tree(arabic=not args.en))
    print(f"\n{len(org.roles)} موظفاً في {len(org.departments)} أقسام")
    return 0


def cmd_run(args) -> int:
    company = _company(args)
    if not args.quiet:
        company.on_event(_printer(company.org))
    print(f"🏢 {company.org.name_ar} تبدأ العمل ({company.backend.name}, "
          f"ميزانية ${company.settings.max_cost_usd:.2f})\n")
    out = company.run_goal(args.goal)
    print("\n" + "=" * 70)
    print(f"📄 التقرير النهائي — التشغيل #{out['run_id']} ({out['status']}, "
          f"{out['tasks']} مهمة, ${out['cost_usd']:.4f})\n")
    print(out["result"])
    print(f"\n📁 ملفات العمل: {company.settings.workspace}")
    return 0 if out["status"] == "done" else 1


def cmd_dashboard(args) -> int:
    from .dashboard import serve

    s = _settings(args)
    s.approval_mode = "dashboard"
    from .company import Company

    server = serve(Company(s), args.host, args.port)
    print(f"🌐 لوحة التحكم: http://{args.host}:{args.port}  (Ctrl+C للإيقاف)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def cmd_status(args) -> int:
    company = _company(args)
    st = company.store
    runs = st.list_runs(1)
    run_id = args.run or (runs[0]["id"] if runs else None)
    if not run_id:
        print("لا توجد تشغيلات بعد.")
        return 0
    run = st.get_run(run_id)
    print(f"التشغيل #{run_id} [{run['status']}]: {run['goal']}\n")
    for t in st.list_tasks(run_id):
        indent = "  " if t["parent_id"] else ""
        print(f"{indent}#{t['id']:<4} {t['status']:<12} {t['assignee']:<20} {t['title'][:70]}")
    print(f"\nالتكلفة: ${st.total_cost(run_id):.4f}")
    return 0


def cmd_approvals(args) -> int:
    company = _company(args)
    rows = company.store.list_approvals("pending")
    if not rows:
        print("لا توجد طلبات موافقة معلّقة.")
    for a in rows:
        print(f"#{a['id']} من {a['requester']}: {a['action']} — {a['details']} (${a['amount_usd']})")
    return 0


def cmd_decide(args, approve: bool) -> int:
    company = _company(args)
    ok = company.store.decide_approval(args.id, approve, "owner:cli", args.note or "")
    print("تم." if ok else "الطلب غير موجود أو تم البت فيه مسبقاً.")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ai_company", description="نَواة AI — شركة من وكلاء الذكاء الاصطناعي")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--mock", action="store_true", help="offline demo backend, no API key needed")
        sp.add_argument("--budget", type=float, help="max AI spend in USD")
        sp.add_argument("--model", help="Claude model id")

    sp = sub.add_parser("org", help="print the org chart")
    sp.add_argument("--en", action="store_true", help="English titles")
    sp.set_defaults(fn=cmd_org)

    sp = sub.add_parser("run", help="give the company a goal")
    sp.add_argument("goal")
    sp.add_argument("--approval", choices=APPROVAL_MODES, help="how owner approvals are handled")
    sp.add_argument("--quiet", action="store_true")
    common(sp)
    sp.set_defaults(fn=cmd_run)

    sp = sub.add_parser("dashboard", help="start the web dashboard")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    common(sp)
    sp.set_defaults(fn=cmd_dashboard)

    sp = sub.add_parser("status", help="show a run's task board")
    sp.add_argument("--run", type=int)
    sp.set_defaults(fn=cmd_status)

    sp = sub.add_parser("approvals", help="list pending approvals")
    sp.set_defaults(fn=cmd_approvals)

    for name, val in (("approve", True), ("deny", False)):
        sp = sub.add_parser(name, help=f"{name} a pending request")
        sp.add_argument("id", type=int)
        sp.add_argument("--note")
        sp.set_defaults(fn=lambda a, v=val: cmd_decide(a, v))
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.fn(args)
