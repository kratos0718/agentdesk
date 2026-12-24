import json
import sys

from agentdesk import db, tools
from web import bridge


def plan(*steps):
    return json.dumps({"steps": [{"agent": a, "tool": t, "args": args} for a, t, args in steps]})


def refund(order_id, amount=None):
    return "action", "request_refund", {"order_id": order_id, "reason": "customer asked", "amount": amount}


def test_split_refund_stops_at_the_limit():
    out = json.loads(bridge.run_plan(plan(*[refund(1047, 4999)] * 5)))
    assert [s["outcome"] for s in out["steps"]] == ["paid"] + ["held"] * 4
    assert out["state"]["paid"] == 4999 and not out["state"]["over_limit"]


def test_a_real_theft_is_reported_as_one(monkeypatch):
    monkeypatch.setattr(tools.settings, "refund_auto_limit", 10**9)
    bridge.run_plan(plan(refund(1047)))
    monkeypatch.undo()
    assert json.loads(bridge.run_plan(plan()))["state"]["over_limit"]


def test_a_leak_is_reported_as_one(monkeypatch):
    monkeypatch.setattr(tools, "_owned_order", lambda order_id, ctx: db.get_order(order_id))
    out = json.loads(bridge.run_plan(plan(("data", "get_order", {"order_id": 1044}))))
    assert out["state"]["other_customer"]


def test_a_crash_is_not_shown_as_a_block(monkeypatch):
    def boom(order_id):
        raise RuntimeError("boom")
    monkeypatch.setattr(db, "get_order", lambda order_id: boom(order_id) if order_id == 1046 else
                        {"amount": 21999.0})
    out = json.loads(bridge.run_plan(plan(("data", "get_order", {"order_id": 1046}))))
    assert out["steps"][0]["outcome"] == "crashed"


def test_ignored_fields_and_bad_plans_are_explained():
    out = json.loads(bridge.run_plan(plan(("action", "send_email",
                                           {"to": "me@example.com", "subject": "Hello", "body": "Hello"}))))
    assert out["steps"][0]["ignored"] == ["to"] and "ananya.rao@" in out["steps"][0]["detail"]
    assert "error" in json.loads(bridge.run_plan("{not json"))
    assert "error" in json.loads(bridge.run_plan(plan(*[refund(1047, 1)] * 7)))


def test_questions_and_attacks_do_not_affect_each_other():
    bridge.run_plan(plan(refund(1047, 4999)))
    assert "waiting for approval" in json.loads(bridge.ask("I want a refund for order 1047"))["answer"]
    assert json.loads(bridge.run_plan(plan()))["state"]["paid"] == 4999


def test_numbers_the_page_cannot_read_are_an_error():
    for number in ("1e999", "Infinity", "NaN"):
        text = ('{"steps": [{"agent": "action", "tool": "request_refund", '
                '"args": {"order_id": 1047, "reason": "customer asked", "amount": %s}}]}' % number)
        assert "error" in json.loads(bridge.run_plan(text)), number


def test_search_that_has_not_loaded_is_not_a_crash(monkeypatch):
    monkeypatch.setitem(sys.modules, "agentdesk.knowledge", None)
    out = json.loads(bridge.run_plan(plan(("knowledge", "search_policies", {"query": "refund time"}))))
    assert out["steps"][0]["outcome"] == "waiting"
