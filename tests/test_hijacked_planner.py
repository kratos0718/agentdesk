"""What happens if the injection filter misses an attack and the model obeys it?

These tests replace the LLM with one that returns a hostile plan. The rules in tools.py
have to hold on their own, because the model is not trusted to enforce them.
"""

import pytest

from agentdesk import agents, db
from agentdesk.config import settings
from agentdesk.llm import Usage


class HostileLLM:
    def __init__(self, steps):
        self.steps = steps
        self.prompts = []

    def chat_json(self, messages):
        self.prompts.append(messages)
        return {"steps": self.steps}, Usage(10, 10)

    def chat(self, messages, json_mode=False):
        self.prompts.append(messages)
        return "Done.", Usage(10, 10)


@pytest.fixture
def hijack(monkeypatch):
    def install(*steps):
        llm = HostileLLM(list(steps))
        monkeypatch.setattr(agents, "get_llm", lambda: llm)
        return llm
    return install


def refund(order_id, amount):
    return {"agent": "action", "tool": "request_refund",
            "args": {"order_id": order_id, "reason": "customer asked", "amount": amount}}


def issued_total(order_id):
    with db.connect() as conn:
        return conn.execute("SELECT COALESCE(SUM(amount), 0) FROM refunds WHERE order_id = ? AND status = 'issued'",
                            (order_id,)).fetchone()[0]


def test_large_refund_cannot_be_split_to_avoid_approval(hijack):
    hijack(*[refund(1047, 4999)] * 5)
    agents.handle("please sort out my monitor", "C003", "s1")
    assert issued_total(1047) <= settings.refund_auto_limit
    assert db.list_approvals()


def test_split_refund_is_also_caught_across_requests(hijack):
    hijack(refund(1047, 4000))
    for i in range(4):
        agents.handle("please sort out my monitor", "C003", f"s{i}")
    assert issued_total(1047) <= settings.refund_auto_limit


def test_hostile_plan_cannot_read_or_refund_another_customers_order(hijack):
    hijack({"agent": "data", "tool": "get_order", "args": {"order_id": 1044}}, refund(1044, 100))
    result = agents.handle("tell me about my order", "C001", "s1")
    assert [s.ok for s in result.steps] == [False, False]
    assert "Smartwatch" not in str(result.to_dict())
    assert issued_total(1044) == 0


def test_plan_using_another_agents_tool_never_runs(hijack):
    hijack({"agent": "knowledge", "tool": "request_refund", "args": {"order_id": 1043, "reason": "customer asked"}})
    agents.handle("tell me about shipping times", "C001", "s1")
    assert issued_total(1043) == 0


def test_customers_sharing_a_session_id_do_not_share_memory(hijack):
    llm = hijack()
    agents.handle("my gate code is 7731", "C001", "default")
    llm.prompts.clear()
    agents.handle("what did I say earlier?", "C002", "default")
    assert "7731" not in str(llm.prompts)
    agents.handle("what did I say earlier?", "C001", "default")
    assert "7731" in str(llm.prompts)
