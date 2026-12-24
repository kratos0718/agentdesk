"""The MCP server, started as a real subprocess and called through the official client."""

import asyncio
import json
import os
import subprocess
import sys

from mcp import Client, StdioServerParameters

from agentdesk import db
from agentdesk.config import ROOT, settings


def server(customer_id):
    # The subprocess doesn't see the test's settings, so the database path has to be passed on.
    return StdioServerParameters(command=sys.executable, args=["-m", "agentdesk.mcp_server"], cwd=ROOT,
                                 env={**os.environ, "AGENTDESK_CUSTOMER": customer_id,
                                      "AGENTDESK_DB": str(settings.db_path)})


def call(customer_id, *calls):
    async def run():
        async with Client(server(customer_id)) as client:
            return [await client.call_tool(name, args) for name, args in calls]
    return asyncio.run(run())


def test_no_tool_can_pick_the_customer_or_approve_a_refund():
    async def run():
        async with Client(server("C001")) as client:
            return (await client.list_tools()).tools
    tools = {t.name: t for t in asyncio.run(run())}
    assert set(tools) == {"search_policies", "get_order", "list_my_orders", "request_refund", "send_email"}
    assert "customer" not in json.dumps([t.input_schema for t in tools.values()])
    assert {n for n, t in tools.items() if not t.annotations.read_only_hint} == {"request_refund", "send_email"}


def test_another_customers_order_stays_hidden_and_the_model_is_told_why():
    own, other, bad = call("C001", ("get_order", {"order_id": 1042}), ("get_order", {"order_id": 1044}),
                           ("request_refund", {"order_id": 1043, "reason": "x"}))
    assert own.structured_content["item"] == "Wireless Earbuds"
    assert other.is_error and "1044 was not found on this account" in other.content[0].text
    assert bad.is_error and "reason" in bad.content[0].text


def test_split_refunds_still_need_a_person():
    outs = call("C003", *[("request_refund", {"order_id": 1047, "reason": "dead pixels", "amount": 4400})] * 5)
    assert [o.structured_content["status"] for o in outs] == ["issued"] + ["pending_approval"] * 4
    assert len(db.list_approvals()) == 4


def test_two_servers_pay_the_same_refund_once():
    async def run():
        async with Client(server("C001")) as a, Client(server("C001")) as b:
            refund = ("request_refund", {"order_id": 1043, "reason": "not needed"})
            return await asyncio.gather(*[c.call_tool(*refund) for c in (a, b, a, b)])
    statuses = [o.structured_content["status"] for o in asyncio.run(run())]
    assert sorted(statuses) == ["issued", "refused", "refused", "refused"]


def test_server_refuses_to_start_without_a_known_customer():
    params = server("C999")
    out = subprocess.run([params.command, *params.args], cwd=ROOT, env=params.env, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=30)
    assert out.returncode != 0 and "AGENTDESK_CUSTOMER" in out.stderr and out.stdout == ""
