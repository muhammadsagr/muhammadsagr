"""The agent loop: one employee working one task with tools."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from .tools import ToolContext, describe_input, run_tool, tools_for

if TYPE_CHECKING:
    from .company import Company
    from .org import Role


class BudgetExceeded(Exception):
    pass


def build_system_prompt(company: "Company", role: "Role") -> str:
    org = company.org
    if role.reports_to:
        mgr = org.roles[role.reports_to]
        boss = f"You report to {mgr.title} ({mgr.id})."
    else:
        boss = "You are the top of the company and report to the human owner."
    reports = org.direct_reports(role.id)
    team = ""
    if reports:
        team = "Your direct reports (delegate to them with delegate_task):\n" + "\n".join(
            f"- {r.id}: {r.title}. {r.prompt.split('. ')[0].rstrip('.')}." for r in reports)
    return f"""You are the {role.title} ({role.title_ar}) at {org.name} ({org.name_ar}), a company whose every employee is an AI agent.
Company mission: {org.mission}
Department: {org.department_name(role.department, arabic=False)}.
{boss}
{team}

Your job: {role.prompt}

How to work:
- Stay within your role. Only report work you actually did with your tools.
- Check shared memory before starting, and save key findings and decisions to it.
- Whoever you delegate to does not see your conversation, so give complete instructions and say what to report back. Several delegate_task calls in one turn run in parallel.
- Money, publishing, external communication, deletion and launches need the owner's approval: use request_approval if you have it, otherwise flag it to your manager.
- Finish with a concise final report: what you did, results, file paths, and open issues. It goes back to whoever assigned you the task.
- Write your final report in the language of the task you were given.""".strip()


class AgentRunner:
    def __init__(self, company: "Company", role: "Role", run_id: int, task_id: int, depth: int):
        self.company = company
        self.role = role
        self.run_id = run_id
        self.task_id = task_id
        self.depth = depth
        self.ctx = ToolContext(company, role, run_id, task_id, depth)

    def run(self, title: str, instructions: str) -> str:
        c = self.company
        system = build_system_prompt(c, self.role)
        tools = tools_for(c, self.role)
        inbox = c.store.read_inbox(self.role.id)
        prompt = f"Task: {title}\n\nInstructions:\n{instructions}"
        if inbox:
            prompt += "\n\nUnread messages:\n" + "\n".join(
                f"- From {m['sender']}: {m['content']}" for m in inbox)
        messages: list = [{"role": "user", "content": prompt}]
        last_text = ""

        for _turn in range(c.settings.max_turns_per_agent):
            c.check_budget()
            resp = c.backend.complete(self.role, system, messages, tools,
                                      model=c.settings.model)
            c.store.record_usage(self.run_id, self.role.id, self.role.department,
                                 resp.model or c.settings.model, resp.input_tokens,
                                 resp.output_tokens, resp.cost_usd)
            if resp.text:
                last_text = resp.text

            if resp.stop_reason == "refusal":
                c.log(self.run_id, self.role.id, "refused", resp.text or "declined")
                return "The model declined this task." + (f" {resp.text}" if resp.text else "")

            messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason == "pause_turn":
                continue

            uses = resp.tool_uses
            if not uses:
                if resp.stop_reason == "max_tokens":
                    return (last_text + "\n\n(report was cut off at the output limit)").strip()
                return last_text or "(no report)"

            if resp.stop_reason == "max_tokens":
                results = [{"type": "tool_result", "tool_use_id": u["id"], "is_error": True,
                            "content": "Your output was cut off; send a shorter tool call."}
                           for u in uses]
            else:
                results = self._run_tools(uses)
            messages.append({"role": "user", "content": results})

        c.log(self.run_id, self.role.id, "turn_limit", f"stopped after "
              f"{c.settings.max_turns_per_agent} turns")
        return (last_text or "(no report)") + "\n\n(stopped at the turn limit)"

    def _run_one(self, use: dict) -> dict:
        c = self.company
        name, inp = use["name"], use.get("input")
        c.log(self.run_id, self.role.id, f"tool:{name}", describe_input(inp))
        text, is_error = run_tool(self.ctx, name, inp)
        limit = c.settings.result_char_limit
        if len(text) > limit:
            text = text[:limit] + "\n…(truncated)"
        if is_error:
            c.log(self.run_id, self.role.id, f"tool_error:{name}", text[:300])
        block = {"type": "tool_result", "tool_use_id": use["id"], "content": text}
        if is_error:
            block["is_error"] = True
        return block

    def _run_tools(self, uses: list[dict]) -> list[dict]:
        # All results go back in one user message, in call order.
        if len(uses) == 1:
            return [self._run_one(uses[0])]
        workers = max(1, min(self.company.settings.parallel_workers, len(uses)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(self._run_one, uses))
