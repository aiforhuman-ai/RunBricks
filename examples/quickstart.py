"""Keyless public API example. Run with python examples/quickstart.py."""

import asyncio

from runbricks import Agent, Application, Call, FunctionModel, Inject, Turn, tool


@tool
def find_order(order: int, catalog=Inject("catalog")) -> str:
    """Look up an order number."""
    return catalog.get(order, "No matching order")


def model(request):
    if request.turns:
        return request.turns[-1]["results"][0]["value"]
    return Turn(
        calls=[Call(id="lookup", name="find_order", arguments={"order": int(request.input)})]
    )


app = Application("shop").register("catalog", {1042: "Your order has shipped."})
app.add(Agent("support", model=FunctionModel(model), tools=[find_order]))


async def main():
    async with app:
        result = await app.run("support", "1042")
        print(result.output)
        print([item["name"] for item in await app.trace(result.id)])


if __name__ == "__main__":
    asyncio.run(main())
