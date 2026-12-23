"""Run one support agent with two tenant-specific order systems, without an API key."""

from runbricks import Agent, Application, FunctionModel, Inject, Principal, tool
from runbricks.demo import respond


def shipping(order: str) -> str:
    return {"1042": "Shipped"}.get(order, "Unknown order")


@tool
def order_status(order: str, lookup=Inject("lookup")) -> str:
    """Look up the status of an order."""
    return lookup(order)


app = Application("shop")
app.register("lookup", shipping)
app.register_provider("orders", FunctionModel(respond))
app.add(Agent("support", model="orders", tools=[order_status]))


def pickup(order: str) -> str:
    return {"1042": "Ready for pickup"}.get(order, "Unknown order")


app.bind("acme", services={"lookup": pickup})

if __name__ == "__main__":
    acme = Principal(tenant="acme", subject="sam", grants={"run"})
    print(app.run_sync("support", "Track 1042").output)
    print(app.run_sync("support", "Track 1042", principal=acme).output)
