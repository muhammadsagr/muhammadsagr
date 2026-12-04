"""Tests for the AI company. All offline: no API key or network needed."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_company.cli import main as cli_main
from ai_company.company import Company
from ai_company.config import Settings, estimate_cost
from ai_company.dashboard import serve
from ai_company.llm import AnthropicBackend, LLMResponse, MockBackend
from ai_company.org import Org
from ai_company.store import Store
from ai_company.tools import ToolContext, run_tool, tools_for


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    s = Settings()
    s.backend = "mock"
    s.home = tmp_path / "co"
    s.approval_mode = "auto-approve"
    return s


@pytest.fixture
def company(settings: Settings) -> Company:
    return Company(settings)


# --------------------------------------------------------------------- org
def test_org_loads_all_departments():
    org = Org.load()
    assert org.root.id == "ceo"
    assert len(org.departments) == 8
    assert len(org.roles) == 35
    heads = {r.id for r in org.direct_reports("ceo")}
    assert heads == {"cto", "research_lead", "cmo", "support_lead", "cfo",
                     "governance_lead", "coo"}
    assert org.chain_of_command("developer") == ["cto", "ceo"]


def test_org_rejects_cycles(tmp_path: Path):
    bad = tmp_path / "org.yaml"
    bad.write_text("""
departments: {x: {name: X}}
roles:
  boss: {title: B, department: x, prompt: p}
  a: {title: A, department: x, reports_to: b, prompt: p}
  b: {title: B2, department: x, reports_to: a, prompt: p}
""", encoding="utf-8")
    with pytest.raises(ValueError, match="cycle"):
        Org.load(bad)


# ------------------------------------------------------------------- store
def test_store_memory_and_single_decision(tmp_path: Path):
    st = Store(tmp_path / "s.db")
    st.memory_write("researcher", "market size", "students spend 3h/day planning", "research")
    assert st.memory_search("students")[0]["author"] == "researcher"
    aid = st.create_approval(1, "ceo", "launch", "details")
    assert st.decide_approval(aid, True, "owner") is True
    assert st.decide_approval(aid, False, "owner") is False  # cannot flip a decision
    assert st.get_approval(aid)["status"] == "approved"


def test_estimate_cost_uses_cache_rates():
    full = estimate_cost("claude-opus-5-5", 1_000_000, 0)
    cached = estimate_cost("claude-opus-5-5", 0, 0, cache_read=1_000_000)
    assert full == pytest.approx(4.0)
    assert cached == pytest.approx(0.4)


# ------------------------------------------------------------------- tools
def _ctx(company: Company, role_id: str) -> ToolContext:
    run_id = company.store.create_run("t")
    task_id = company.store.create_task(run_id, role_id, "owner", "t", "t")
    return ToolContext(company, company.org.roles[role_id], run_id, task_id, 0)


def test_write_file_cannot_escape_workspace(company: Company, tmp_path: Path):
    ctx = _ctx(company, "developer")
    text, err = run_tool(ctx, "write_file", {"path": "../../evil.txt", "content": "x"})
    assert err and "outside" in text
    text, err = run_tool(ctx, "write_file", {"path": "src/app.py", "content": "print(1)"})
    assert not err
    assert (company.settings.workspace / "src/app.py").read_text() == "print(1)"


def test_least_privilege(company: Company):
    seo = _ctx(company, "seo_specialist")
    text, err = run_tool(seo, "write_file", {"path": "a.md", "content": "x"})
    assert err and "not allowed" in text
    text, err = run_tool(seo, "request_approval",
                         {"action": "buy", "details": "d", "amount_usd": 5})
    assert err


def test_delegation_only_to_direct_reports(company: Company):
    cto = _ctx(company, "cto")
    text, err = run_tool(cto, "delegate_task",
                         {"assignee": "copywriter", "title": "t", "instructions": "i"})
    assert err and "does not report to you" in text


def test_tool_definitions_are_strict_and_scoped(company: Company):
    defs = tools_for(company, company.org.roles["cto"])
    delegate = next(d for d in defs if d["name"] == "delegate_task")
    assert delegate["strict"] is True
    assert delegate["input_schema"]["additionalProperties"] is False
    assert set(delegate["input_schema"]["properties"]["assignee"]["enum"]) == {
        "product_manager", "architect", "developer", "code_reviewer", "qa_engineer",
        "game_designer"}
    researcher = tools_for(company, company.org.roles["researcher"])
    assert any(d.get("type") == "web_search_20260209" for d in researcher)
    assert not any(d["name"] == "delegate_task" for d in researcher)


# ------------------------------------------------------------ whole company
def test_full_run_with_mock_team(company: Company):
    out = company.run_goal("Launch a study planner app")
    assert out["status"] == "done"
    tasks = company.store.list_tasks(out["run_id"])
    assert len(tasks) > 10
    assert all(t["status"] == "done" for t in tasks)
    assignees = {t["assignee"] for t in tasks}
    assert {"ceo", "cto", "research_lead", "advocate", "opponent", "judge"} <= assignees
    assert "APPROVED" in out["result"]
    assert list(company.settings.workspace.rglob("*.md"))
    assert company.store.list_memory()


def test_owner_can_deny(settings: Settings):
    settings.approval_mode = "auto-deny"
    out = Company(settings).run_goal("Spend money on ads")
    assert "DENIED" in out["result"]


class ScriptedBackend:
    """Replays a fixed list of responses, recording each request."""

    name = "scripted"

    def __init__(self, responses: list[list[dict]], stop: str | None = None, cost: float = 0):
        self.responses = responses
        self.stop = stop
        self.cost = cost
        self.calls: list[list] = []

    def complete(self, role, system, messages, tools, model):
        self.calls.append([dict(m) for m in messages])
        blocks = self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        stop = self.stop or ("tool_use" if any(b["type"] == "tool_use" for b in blocks)
                             else "end_turn")
        return LLMResponse(content=blocks, blocks=blocks, stop_reason=stop,
                           input_tokens=10, output_tokens=10, cost_usd=self.cost, model="x")


def test_tool_errors_go_back_to_the_model(settings: Settings):
    backend = ScriptedBackend([
        [{"type": "tool_use", "id": "t1", "name": "read_file", "input": {"path": "nope.md"}}],
        [{"type": "text", "text": "File missing, reported."}],
    ])
    c = Company(settings, backend=backend)
    run_id = c.store.create_run("g")
    out = c.run_agent("developer", "t", "i", run_id, None, "owner")
    assert "File missing" in out
    result_block = backend.calls[1][-1]["content"][0]
    assert result_block["is_error"] is True and result_block["tool_use_id"] == "t1"


def test_turn_limit_stops_runaway_agents(settings: Settings):
    settings.max_turns_per_agent = 3
    loop = [{"type": "tool_use", "id": "t", "name": "read_inbox", "input": {}}]
    c = Company(settings, backend=ScriptedBackend([loop]))
    out = c.run_agent("developer", "t", "i", c.store.create_run("g"), None, "owner")
    assert "turn limit" in out


def test_refusal_is_reported(settings: Settings):
    c = Company(settings, backend=ScriptedBackend([[]], stop="refusal"))
    out = c.run_agent("developer", "t", "i", c.store.create_run("g"), None, "owner")
    assert "declined" in out


def test_budget_blocks_further_work(settings: Settings):
    settings.max_cost_usd = 0.01
    c = Company(settings, backend=ScriptedBackend([[{"type": "text", "text": "ok"}]], cost=0.02))
    run_id = c.store.create_run("g")
    assert "done" in c.run_agent("developer", "t", "i", run_id, None, "owner")
    second = c.run_agent("developer", "t2", "i", run_id, None, "owner")
    assert "budget exhausted" in second
    assert c.store.list_tasks(run_id)[-1]["status"] == "blocked"


# -------------------------------------------------------- Claude API wiring
class FakeBlock(SimpleNamespace):
    def model_dump(self, mode="json"):
        return dict(self.__dict__)


def test_anthropic_backend_request_shape():
    captured = {}

    def create(**kw):
        captured.update(kw)
        return SimpleNamespace(
            content=[FakeBlock(type="text", text="hi")], stop_reason="end_turn",
            model="claude-opus-5-5",
            usage=SimpleNamespace(input_tokens=100, output_tokens=50,
                                  cache_read_input_tokens=1000,
                                  cache_creation_input_tokens=0))

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    role = Org.load().roles["cto"]
    resp = AnthropicBackend(client=client).complete(
        role, "sys", [{"role": "user", "content": "x"}], [], "claude-opus-5-5")
    assert captured["model"] == "claude-opus-5-5"
    assert captured["output_config"] == {"effort": "high"}
    assert captured["fallbacks"] == "default"
    assert captured["betas"] == ["server-side-fallback-2026-07-01"]
    assert captured["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in captured and "tool_choice" not in captured
    assert resp.text == "hi" and resp.input_tokens == 1100
    assert resp.cost_usd == pytest.approx(estimate_cost("claude-opus-5-5", 100, 50, 1000))


# -------------------------------------------------------------- dashboard
def test_dashboard_api(settings: Settings):
    settings.approval_mode = "dashboard"
    company = Company(settings, backend=MockBackend())
    server = serve(company, "127.0.0.1", 0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        state = json.load(urllib.request.urlopen(base + "/api/state"))
        assert len(state["org"]["roles"]) == 35 and state["running"] is False

        with pytest.raises(urllib.error.HTTPError) as e:  # form posts are refused
            urllib.request.urlopen(urllib.request.Request(
                base + "/api/runs", data=b"goal=x", method="POST"))
        assert e.value.code == 415

        aid = company.store.create_approval(None, "ceo", "launch", "d")
        req = urllib.request.Request(
            f"{base}/api/approvals/{aid}", data=json.dumps({"decision": "approve"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        assert json.load(urllib.request.urlopen(req))["ok"] is True
        assert company.store.get_approval(aid)["status"] == "approved"

        html = urllib.request.urlopen(base + "/").read().decode()
        assert 'dir="rtl"' in html
    finally:
        server.shutdown()
        server.server_close()


# -------------------------------------------------------------------- cli
def test_cli_org_and_mock_run(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("AI_COMPANY_HOME", str(tmp_path / "cli"))
    assert cli_main(["org"]) == 0
    assert "الرئيس التنفيذي" in capsys.readouterr().out
    assert cli_main(["run", "Plan a launch", "--mock", "--approval", "auto-approve",
                     "--quiet"]) == 0
    assert "التقرير النهائي" in capsys.readouterr().out
