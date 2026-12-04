"""Tools available to agents, and the per-role permission rules.

Every agent gets the base tools. Extra tools are granted per role in
org.yaml (least privilege). Managers automatically get ``delegate_task``,
limited to their own direct reports.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from .company import Company
    from .org import Role

BASE_TOOLS = ["memory_search", "memory_write", "send_message", "read_inbox",
              "read_file", "list_files"]
SERVER_TOOLS = {
    "web_search": {"type": "web_search_20260209", "name": "web_search", "max_uses": 5},
}
MAX_FILE_BYTES = 200_000


class ToolError(Exception):
    """A tool failed in a way the agent should see and recover from."""


@dataclass
class ToolContext:
    company: "Company"
    role: "Role"
    run_id: int
    task_id: int
    depth: int


@dataclass
class Tool:
    name: str
    description: str
    properties: dict
    handler: Callable[[ToolContext, dict], str]

    def definition(self, properties: dict | None = None) -> dict:
        props = properties if properties is not None else self.properties
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": {
                "type": "object",
                "properties": props,
                "required": list(props),
                "additionalProperties": False,
            },
            "strict": True,
        }


def _s(desc: str) -> dict:
    return {"type": "string", "description": desc}


# ---------------------------------------------------------------------------
# handlers
# ---------------------------------------------------------------------------
def _memory_search(ctx: ToolContext, inp: dict) -> str:
    rows = ctx.company.store.memory_search(inp["query"])
    if not rows:
        return "No matching memory."
    return "\n\n".join(f"[{r['key']}] by {r['author']}: {r['content']}" for r in rows)


def _memory_write(ctx: ToolContext, inp: dict) -> str:
    mid = ctx.company.store.memory_write(ctx.role.id, inp["key"], inp["content"], inp["tags"])
    return f"Saved to shared memory (id {mid})."


def _send_message(ctx: ToolContext, inp: dict) -> str:
    to = inp["to"]
    if to not in ctx.company.org.roles:
        raise ToolError(f"Unknown role '{to}'.")
    ctx.company.store.send_message(ctx.run_id, ctx.role.id, to, inp["content"])
    return f"Message delivered to {to}."


def _read_inbox(ctx: ToolContext, inp: dict) -> str:
    rows = ctx.company.store.read_inbox(ctx.role.id)
    if not rows:
        return "Inbox is empty."
    return "\n".join(f"From {r['sender']}: {r['content']}" for r in rows)


def _safe_path(ctx: ToolContext, rel: str) -> Path:
    root = ctx.company.settings.workspace.resolve()
    p = (root / rel).resolve()
    if p != root and not p.is_relative_to(root):
        raise ToolError("Path is outside the company workspace.")
    return p


def _read_file(ctx: ToolContext, inp: dict) -> str:
    p = _safe_path(ctx, inp["path"])
    if not p.is_file():
        raise ToolError(f"No such file: {inp['path']}")
    data = p.read_text(encoding="utf-8", errors="replace")
    return data[:MAX_FILE_BYTES]


def _list_files(ctx: ToolContext, inp: dict) -> str:
    root = ctx.company.settings.workspace.resolve()
    base = _safe_path(ctx, inp["directory"] or ".")
    if not base.exists():
        return "Directory is empty."
    files = sorted(str(f.relative_to(root)) for f in base.rglob("*") if f.is_file())
    return "\n".join(files[:300]) or "Directory is empty."


def _write_file(ctx: ToolContext, inp: dict) -> str:
    content = inp["content"]
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise ToolError("File too large.")
    p = _safe_path(ctx, inp["path"])
    if p == ctx.company.settings.workspace.resolve():
        raise ToolError("Give a file path, not the workspace root.")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {inp['path']} ({len(content)} chars)."


def _delegate_task(ctx: ToolContext, inp: dict) -> str:
    assignee = inp["assignee"]
    reports = {r.id for r in ctx.company.org.direct_reports(ctx.role.id)}
    if assignee not in reports:
        raise ToolError(f"{assignee} does not report to you. Your reports: {sorted(reports)}")
    if ctx.depth + 1 > ctx.company.settings.max_depth:
        raise ToolError("Delegation depth limit reached; do this yourself.")
    return ctx.company.run_agent(
        role_id=assignee, title=inp["title"], instructions=inp["instructions"],
        run_id=ctx.run_id, parent_task_id=ctx.task_id, created_by=ctx.role.id,
        depth=ctx.depth + 1)


def _request_approval(ctx: ToolContext, inp: dict) -> str:
    ok, note = ctx.company.approvals.request(
        run_id=ctx.run_id, requester=ctx.role.id, action=inp["action"],
        details=inp["details"], amount_usd=float(inp["amount_usd"]))
    verdict = "APPROVED" if ok else "DENIED"
    return f"Owner decision: {verdict}." + (f" Note: {note}" if note else "")


def _record_expense(ctx: ToolContext, inp: dict) -> str:
    amount = float(inp["amount_usd"])
    if amount < 0:
        raise ToolError("Amount must be positive.")
    eid = ctx.company.store.record_expense(ctx.run_id, ctx.role.department,
                                           inp["description"], amount, ctx.role.id)
    return f"Expense recorded (id {eid}): ${amount:.2f}."


def _budget_report(ctx: ToolContext, inp: dict) -> str:
    st = ctx.company.store
    limit = ctx.company.settings.max_cost_usd
    spent = st.total_cost()
    lines = [f"AI spend so far: ${spent:.4f} of ${limit:.2f} limit."]
    for d in st.usage_by_department():
        lines.append(f"- {d['department']}: ${d['cost_usd']:.4f} over {d['calls']} calls")
    exp = st.list_expenses(20)
    if exp:
        lines.append("Recorded expenses:")
        lines += [f"- {e['department']}: {e['description']} ${e['amount_usd']:.2f}" for e in exp]
    return "\n".join(lines)


def _company_status(ctx: ToolContext, inp: dict) -> str:
    st = ctx.company.store
    tasks = st.list_tasks(ctx.run_id)
    lines = [f"Run {ctx.run_id}: {len(tasks)} tasks."]
    for t in tasks[-30:]:
        lines.append(f"- #{t['id']} [{t['status']}] {t['assignee']}: {t['title']}")
    for a in st.list_audit(15, run_id=ctx.run_id):
        lines.append(f"audit: {a['actor']} {a['action']} {a['detail'][:120]}")
    return "\n".join(lines)


def _convene_debate(ctx: ToolContext, inp: dict) -> str:
    q = inp["question"]
    run = ctx.company.run_agent
    common = dict(run_id=ctx.run_id, parent_task_id=ctx.task_id, created_by=ctx.role.id,
                  depth=ctx.depth + 1)
    pro = run(role_id="advocate", title=f"Argue FOR: {q}",
              instructions=f"Make the case for: {q}", **common)
    con = run(role_id="opponent", title=f"Argue AGAINST: {q}",
              instructions=f"Make the case against: {q}\n\nThe advocate said:\n{pro}", **common)
    ruling = run(role_id="judge", title=f"Rule on: {q}",
                 instructions=f"Question: {q}\n\nFOR:\n{pro}\n\nAGAINST:\n{con}", **common)
    return f"FOR:\n{pro}\n\nAGAINST:\n{con}\n\nRULING:\n{ruling}"


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("memory_search", "Search the company's shared memory for notes, findings and decisions.",
         {"query": _s("Keywords to search for.")}, _memory_search),
    Tool("memory_write", "Save a finding or decision to shared memory so other agents can use it.",
         {"key": _s("Short title."), "content": _s("The note."),
          "tags": _s("Comma-separated tags.")}, _memory_write),
    Tool("send_message", "Send a message to another agent's inbox by role id.",
         {"to": _s("Recipient role id."), "content": _s("Message text.")}, _send_message),
    Tool("read_inbox", "Read your unread messages from other agents.", {}, _read_inbox),
    Tool("read_file", "Read a text file from the company workspace.",
         {"path": _s("Path relative to the workspace.")}, _read_file),
    Tool("list_files", "List files in the company workspace.",
         {"directory": _s("Directory relative to the workspace; empty for all.")}, _list_files),
    Tool("write_file", "Create or overwrite a text file in the company workspace.",
         {"path": _s("Path relative to the workspace, e.g. specs/app.md."),
          "content": _s("Full file content.")}, _write_file),
    Tool("delegate_task",
         "Assign a task to one of your direct reports and get their result back. "
         "Several delegate_task calls in one turn run in parallel.",
         {"assignee": _s("Role id of a direct report."), "title": _s("Short task title."),
          "instructions": _s("What to do, context, and what to report back.")}, _delegate_task),
    Tool("request_approval",
         "Ask the human owner to approve an action. Required before spending money, "
         "publishing, sending anything external, deleting, or launching. Blocks until decided.",
         {"action": _s("The action needing approval."), "details": _s("Why, and the risks."),
          "amount_usd": {"type": "number", "description": "Money involved, 0 if none."}},
         _request_approval),
    Tool("record_expense", "Record a company expense in the ledger.",
         {"description": _s("What the money is for."),
          "amount_usd": {"type": "number", "description": "Amount in USD."}}, _record_expense),
    Tool("budget_report", "Show AI spend by department, the budget limit, and expenses.",
         {}, _budget_report),
    Tool("company_status", "Show the task board and recent audit log for the current run.",
         {}, _company_status),
    Tool("convene_debate",
         "Run a formal debate on a decision: the advocate argues for, the opponent against, "
         "and the judge rules. Returns all three.",
         {"question": _s("The yes/no decision to debate.")}, _convene_debate),
]}


def tools_for(company: "Company", role: "Role") -> list[dict]:
    """Tool definitions this role may use, in a stable order (cache-friendly)."""
    names = list(BASE_TOOLS) + [t for t in role.tools if t not in BASE_TOOLS]
    defs: list[dict] = []
    for name in names:
        if name in SERVER_TOOLS:
            continue
        if name not in TOOLS:
            raise ValueError(f"role {role.id} lists unknown tool {name}")
        tool = TOOLS[name]
        if name == "send_message":
            props = dict(tool.properties)
            props["to"] = {"type": "string", "enum": sorted(company.org.roles),
                           "description": "Recipient role id."}
            defs.append(tool.definition(props))
        else:
            defs.append(tool.definition())
    reports = company.org.direct_reports(role.id)
    if reports:
        tool = TOOLS["delegate_task"]
        props = dict(tool.properties)
        props["assignee"] = {"type": "string", "enum": [r.id for r in reports],
                             "description": "Role id of a direct report."}
        defs.append(tool.definition(props))
    for name in role.tools:
        if name in SERVER_TOOLS:
            defs.append(dict(SERVER_TOOLS[name]))
    return defs


def allowed_tool_names(company: "Company", role: "Role") -> set[str]:
    return {d["name"] for d in tools_for(company, role)}


def run_tool(ctx: ToolContext, name: str, inp: Any) -> tuple[str, bool]:
    """Execute a client tool. Returns (result_text, is_error)."""
    if name not in allowed_tool_names(ctx.company, ctx.role) or name not in TOOLS:
        return f"Tool '{name}' is not allowed for your role.", True
    if not isinstance(inp, dict):
        return "Tool input must be a JSON object.", True
    tool = TOOLS[name]
    expected = set(tool.properties)
    missing = expected - set(inp)
    if missing:
        return f"Missing fields: {sorted(missing)}", True
    try:
        return tool.handler(ctx, inp), False
    except ToolError as e:
        return str(e), True
    except Exception as e:  # keep one bad tool from crashing the company
        return f"Tool failed: {type(e).__name__}: {e}", True


def describe_input(inp: Any) -> str:
    s = json.dumps(inp, ensure_ascii=False, default=str)
    return s if len(s) <= 300 else s[:300] + "…"
