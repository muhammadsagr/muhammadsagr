"""LLM backends.

* AnthropicBackend calls the Claude Messages API.
* MockBackend is a deterministic, offline stand-in that behaves like a
  well-run team (managers delegate, workers write notes and files). It lets
  you run the whole company, the dashboard and the tests with no API key.
"""

from __future__ import annotations

import itertools
import json
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import estimate_cost
from .org import Role


@dataclass
class LLMResponse:
    content: Any                 # exactly what to append as the assistant turn
    blocks: list[dict]           # normalized dicts, for our own logic
    stop_reason: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    model: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n".join(b.get("text", "") for b in self.blocks if b.get("type") == "text").strip()

    @property
    def tool_uses(self) -> list[dict]:
        return [b for b in self.blocks if b.get("type") == "tool_use"]


class Backend(Protocol):
    name: str

    def complete(self, role: Role, system: str, messages: list, tools: list[dict],
                 model: str) -> LLMResponse: ...


# ---------------------------------------------------------------------------
# Claude API
# ---------------------------------------------------------------------------
class AnthropicBackend:
    """Calls Claude through the official SDK.

    Uses server-side refusal fallbacks (``fallbacks="default"``), adaptive
    thinking (the default on Claude Opus 5.5), per-role effort and a cached
    system prompt.
    """

    name = "anthropic"
    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, client: Any = None, max_tokens: int = 16000):
        self._client = client
        self._client_lock = threading.Lock()
        self.max_tokens = max_tokens

    @property
    def client(self) -> Any:
        # Created on first use, so commands that never call Claude need no credentials.
        with self._client_lock:
            if self._client is None:
                import anthropic

                self._client = anthropic.Anthropic()
            return self._client

    def complete(self, role: Role, system: str, messages: list, tools: list[dict],
                 model: str) -> LLMResponse:
        resp = self.client.beta.messages.create(
            model=model,
            max_tokens=self.max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            tools=tools,
            output_config={"effort": role.effort},
            betas=[self.FALLBACK_BETA],
            fallbacks="default",
        )
        u = resp.usage
        cache_read = getattr(u, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
        served_by = getattr(resp, "model", model) or model
        return LLMResponse(
            content=resp.content,
            blocks=[b.model_dump(mode="json") for b in resp.content],
            stop_reason=resp.stop_reason or "end_turn",
            input_tokens=u.input_tokens + cache_read + cache_write,
            output_tokens=u.output_tokens,
            cost_usd=estimate_cost(served_by, u.input_tokens, u.output_tokens,
                                   cache_read, cache_write),
            model=served_by,
        )


# ---------------------------------------------------------------------------
# Offline mock
# ---------------------------------------------------------------------------
_TASK_RE = re.compile(r"^Task:\s*(.+)$", re.MULTILINE)


def _first_user_text(messages: list) -> str:
    for m in messages:
        if m["role"] == "user":
            c = m["content"]
            if isinstance(c, str):
                return c
            return "\n".join(b.get("text", "") for b in c if isinstance(b, dict))
    return ""


def _slug(text: str) -> str:
    s = re.sub(r"[^\w\-]+", "-", text.strip().lower(), flags=re.UNICODE).strip("-")
    return (s or "item")[:40]


class MockBackend:
    """Deterministic scripted agents. Thread-safe."""

    name = "mock"
    CEO_FANOUT = 5
    MANAGER_FANOUT = 2

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def _id(self) -> str:
        with self._lock:
            return f"toolu_mock_{next(self._ids):05d}"

    def _tool_use(self, name: str, inp: dict) -> dict:
        return {"type": "tool_use", "id": self._id(), "name": name, "input": inp}

    def complete(self, role: Role, system: str, messages: list, tools: list[dict],
                 model: str) -> LLMResponse:
        names = {t.get("name") for t in tools}
        turn = sum(1 for m in messages if m["role"] == "assistant")
        task_text = _first_user_text(messages)
        m = _TASK_RE.search(task_text)
        title = m.group(1).strip() if m else task_text.strip().splitlines()[0][:80]
        used = {b.get("name") for msg in messages if msg["role"] == "assistant"
                for b in msg["content"] if isinstance(b, dict) and b.get("type") == "tool_use"}

        blocks: list[dict]
        if turn == 0:
            blocks = self._first_moves(role, title, names, tools)
        elif "request_approval" in names and "request_approval" not in used and role.reports_to is None:
            blocks = [
                {"type": "text", "text": "Results are in. Asking the owner before we commit."},
                self._tool_use("request_approval", {
                    "action": f"Execute the plan for: {title}",
                    "details": "All departments delivered. Requesting go-ahead to execute.",
                    "amount_usd": 0,
                }),
            ]
        else:
            blocks = [{"type": "text", "text": self._final_report(role, title, messages)}]

        stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
        out_chars = len(json.dumps(blocks, ensure_ascii=False))
        in_chars = len(system) + len(json.dumps(messages, ensure_ascii=False, default=str))
        return LLMResponse(content=blocks, blocks=blocks, stop_reason=stop,
                           input_tokens=in_chars // 4, output_tokens=out_chars // 4,
                           cost_usd=0.0, model="mock")

    def _first_moves(self, role: Role, title: str, names: set, tools: list[dict]) -> list[dict]:
        if "convene_debate" in names:
            return [
                {"type": "text", "text": "This is a decision; convening a debate."},
                self._tool_use("convene_debate", {"question": f"Should we proceed with: {title}?"}),
            ]
        if "delegate_task" in names:
            schema = next(t for t in tools if t.get("name") == "delegate_task")["input_schema"]
            reports = list(schema["properties"]["assignee"]["enum"])
            fanout = self.CEO_FANOUT if role.reports_to is None else self.MANAGER_FANOUT
            if role.reports_to is None:  # the CEO shows off the main departments
                preferred = ["research_lead", "cto", "cmo", "cfo", "governance_lead"]
                reports.sort(key=lambda r: preferred.index(r) if r in preferred else 99)
            blocks: list[dict] = [{"type": "text", "text": f"Splitting '{title}' across the team."}]
            for rid in reports[:fanout]:
                blocks.append(self._tool_use("delegate_task", {
                    "assignee": rid,
                    "title": f"{title} — {rid.replace('_', ' ')} part",
                    "instructions": f"Handle your department's part of: {title}. "
                                    "Report concrete results.",
                }))
            return blocks
        blocks = [
            {"type": "text", "text": "Checking what the company already knows."},
            self._tool_use("memory_search", {"query": title.split("—")[0][:40]}),
            self._tool_use("memory_write", {
                "key": f"{role.id}: {title[:60]}",
                "content": f"{role.title} notes on '{title}': key points recorded for the team.",
                "tags": f"{role.department},{role.id}",
            }),
        ]
        if "write_file" in names:
            path = f"{role.department}/{role.id}-{_slug(title)}.md"
            blocks.append(self._tool_use("write_file", {
                "path": path,
                "content": f"# {title}\n\nPrepared by: {role.title} ({role.title_ar})\n\n"
                           "- Context reviewed\n- Deliverable drafted\n- Ready for review\n",
            }))
        return blocks

    def _final_report(self, role: Role, title: str, messages: list) -> str:
        findings: list[str] = []
        for msg in messages:
            if msg["role"] != "user" or isinstance(msg["content"], str):
                continue
            for b in msg["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    c = b.get("content", "")
                    if isinstance(c, list):
                        c = " ".join(x.get("text", "") for x in c if isinstance(x, dict))
                    lines = [ln.strip() for ln in str(c).splitlines() if ln.strip()]
                    if len(lines) > 1 and lines[0].startswith("[") and lines[0].endswith("]"):
                        lines = [f"{lines[0][1:].split(' / ')[0]}: {lines[1].lstrip('✅ ')}"]
                    if lines:
                        findings.append(lines[0][:160])
        bullet = "\n".join(f"- {f}" for f in findings[:8]) or "- Work completed."
        return (f"✅ {role.title_ar} ({role.title}) finished: {title}\n"
                f"Summary of results:\n{bullet}")
