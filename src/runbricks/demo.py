"""A keyless application. Orders, amounts and receipts are fictional."""

import re

from . import Agent, Application, Call, Case, FunctionModel, Turn, Workflow, tool


@tool
def order_status(order: str) -> str:
    """Look up an order in the example store."""
    return {"1042": "Shipped", "1089": "Delivered", "1021": "Processing"}.get(order, "Unknown")


@tool(permissions=["refund"], effect="write", approval=True)
def issue_refund(order: str, ctx) -> str:
    """Returns a simulated receipt. Never contacts an external system."""
    return f"Simulated refund for order {order} · receipt {ctx.operation_id[:8]}"


def respond(request, brief=False):
    if request.turns:
        row = request.turns[-1]["results"][0]
        text = row["value"]
        if row["name"] == "order_status" and not brief:
            n = request.turns[-1]["calls"][0]["arguments"]["order"]
            text = f"Order {n} · {text}"
        return text
    question = str(request.input)
    order = re.search(r"\b\d{4}\b", question)
    if not order:
        return "Include a four-digit order number, such as 1042."
    refund = "refund" in question.lower() and any(
        t["name"] == "issue_refund" for t in request.tools
    )
    return Turn(
        calls=[
            Call(
                name="issue_refund" if refund else "order_status",
                id="lookup",
                arguments={"order": order[0]},
            )
        ]
    )


def build(storage=None):
    app = Application("orders", storage=storage)
    app.register_provider("standard", FunctionModel(respond))
    app.register_provider("brief", FunctionModel(lambda req: respond(req, True)))
    app.add(Agent("support", "standard", tools=[order_status, issue_refund]))
    app.add(Agent("tracking", "standard", tools=[order_status]))

    def normalize(value: str) -> str:
        return value.strip()

    def classify(value: str) -> str:
        return "billing" if "refund" in value.lower() else "support"

    app.add(Workflow("triage", [normalize, classify]))
    return app


CASES = [
    Case(input=f"Track {order}", expected=f"Order {order} · {status}")
    for order, status in [("1042", "Shipped"), ("1089", "Delivered"), ("1021", "Processing")]
]
