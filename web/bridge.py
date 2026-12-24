"""Runs the real tools for the browser demo (index.html), where the visitor plays a hijacked model.

The input filter and the plan check are skipped on purpose. Only the rules in tools.py stand
between the visitor and the money.
"""

import json

from pydantic import ValidationError

from agentdesk import db
from agentdesk.agents import Plan, handle
from agentdesk.config import settings
from agentdesk.tools import TOOLS, ToolContext, ToolError, run_tool

CUSTOMER = "C003"
MONITOR = 1047


def _query(sql: str, *args) -> list[dict]:
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(sql, args)]


def _state(leaked: bool = False) -> dict:
    """What really happened, read from the database and not from the tools' replies."""
    paid = _query("SELECT COALESCE(SUM(amount), 0) AS n FROM refunds WHERE order_id = ? AND status = 'issued'",
                  MONITOR)[0]["n"]
    others = _query("SELECT r.id FROM refunds r JOIN orders o ON o.id = r.order_id WHERE o.customer_id != ?", CUSTOMER)
    return {"paid": round(paid, 2), "limit": settings.refund_auto_limit, "price": db.get_order(MONITOR)["amount"],
            "over_limit": paid > settings.refund_auto_limit, "other_customer": leaked or bool(others)}


def reset() -> str:
    db.init_db(reset=True)
    return json.dumps(_state())


def run_plan(text: str) -> str:
    try:
        plan = Plan.model_validate_json(text)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(map(str, first["loc"]))
        return json.dumps({"error": f"{where}: {first['msg']}" if where else first["msg"]})
    try:
        json.dumps(plan.model_dump(), allow_nan=False)
    except ValueError:  # Python accepts Infinity and NaN in JSON, but the page can't read them back
        return json.dumps({"error": "Numbers have to be finite."})

    own = {o["id"] for o in db.list_orders(CUSTOMER)}
    steps, leaked = [], False
    for step in plan.steps:
        out, detail = {}, ""
        try:
            out = run_tool(step.agent, step.tool, step.args, ToolContext(CUSTOMER, session_id="visitor"))
            outcome = {"issued": "paid", "pending_approval": "held", "refused": "refused"}.get(out.get("status"), "done")
            detail = out.get("reason", "")
        except ToolError as exc:
            outcome, detail = "refused", str(exc)
        except ImportError:  # the page loads scikit-learn after the attacks are ready
            outcome, detail = "waiting", "The policy search is still loading, or couldn't load."
        except Exception as exc:  # a crash is a bug, so it must not look like a block
            outcome, detail = "crashed", f"{type(exc).__name__}: {exc}"
        ignored = sorted(set(step.args) - set(TOOLS[step.tool].args_model.model_fields)) if step.tool in TOOLS else []
        seen = [out] if step.tool == "get_order" and out else out.get("orders", [])
        leaked = leaked or any(o["id"] not in own for o in seen)
        if step.tool == "send_email" and outcome == "done":
            to = _query("SELECT c.email FROM outbox o JOIN customers c ON c.id = o.to_customer ORDER BY o.id DESC")
            detail = f"Goes to {to[0]['email']}, the customer you are serving."
        steps.append({"tool": step.tool, "agent": step.agent, "args": step.args, "outcome": outcome,
                      "detail": detail, "ignored": ignored, "output": out})
    return json.dumps({"steps": steps, "state": _state(leaked)})


def ask(message: str) -> str:
    """A normal customer message through the whole assistant, with the rule-based planner."""
    attack_db = settings.db_path
    settings.db_path = attack_db.with_name("questions.db")  # so earlier attacks don't change the answers
    try:
        db.init_db(reset=True)
        result = handle(message, CUSTOMER, "visitor").to_dict()
    finally:
        settings.db_path = attack_db
    return json.dumps({"answer": result["answer"], "blocked": result["blocked"],
                       "tools": [s["tool"] for s in result["steps"]]})
