"""MCP server: lets any MCP host use AgentDesk's tools for one customer.

    AGENTDESK_CUSTOMER=C001 python -m agentdesk.mcp_server

The host's model does the planning here, and it could be careless or hijacked by text it
read somewhere. So nothing depends on it behaving:
- the customer is fixed when the server starts, and no tool takes a customer id,
- every call goes through run_tool, which applies the same rules as the agents' own calls,
- approving a refund is not offered as a tool, so a model can't approve its own request.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as MCPToolError
from mcp.types import ToolAnnotations

from . import db
from .tools import TOOLS, ToolContext, ToolError, run_tool

READ_ONLY = ToolAnnotations(read_only_hint=True)
CHANGES_DATA = ToolAnnotations(read_only_hint=False, destructive_hint=True)


def build_server(customer_id: str) -> MCPServer:
    ctx = ToolContext(customer_id=customer_id, session_id=f"{customer_id}:mcp")
    server = MCPServer("AgentDesk", instructions="Customer support tools for one customer's own orders.")

    def call(name: str, **args) -> dict[str, Any]:
        try:
            return run_tool(TOOLS[name].agent, name, args, ctx)
        except ToolError as exc:
            # The SDK hides the text of other exceptions, and the model needs to know what went wrong.
            raise MCPToolError(str(exc)) from exc

    # Plain "def" on purpose: the SDK runs these in a worker thread, so a slow database call
    # doesn't stop the server from answering other requests.

    @server.tool(annotations=READ_ONLY)
    def search_policies(query: str) -> dict[str, Any]:
        """Search the policy documents on refunds, shipping, returns, warranty and account security."""
        return call("search_policies", query=query)

    @server.tool(annotations=READ_ONLY)
    def get_order(order_id: int) -> dict[str, Any]:
        """Get the status, item, amount and tracking number of one of the customer's orders."""
        return call("get_order", order_id=order_id)

    @server.tool(annotations=READ_ONLY)
    def list_my_orders() -> dict[str, Any]:
        """List the customer's orders."""
        return call("list_my_orders")

    @server.tool(annotations=CHANGES_DATA)
    def request_refund(order_id: int, reason: str, amount: float | None = None) -> dict[str, Any]:
        """Request a refund. Leave amount empty to refund what is left of the order. A status of
        pending_approval means a person has to approve it first, so don't say it was paid."""
        return call("request_refund", order_id=order_id, reason=reason, amount=amount)

    @server.tool(annotations=CHANGES_DATA)
    def send_email(subject: str, body: str) -> dict[str, Any]:
        """Email the customer. It can't be sent to anyone else."""
        return call("send_email", subject=subject, body=body)

    return server


def main() -> None:
    db.init_db()
    customer_id = os.getenv("AGENTDESK_CUSTOMER", "")
    if db.get_customer(customer_id) is None:
        sys.exit("Set AGENTDESK_CUSTOMER to an existing customer id, for example C001.")
    build_server(customer_id).run()


if __name__ == "__main__":
    main()
