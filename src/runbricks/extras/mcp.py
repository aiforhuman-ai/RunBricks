"""Local stdio MCP, read-only by default. The host binds a specific identity."""

from ..operations import Fleets
from ..runtime import require
from ..types import Principal
from ..workers import Workers


def server(app, principal: Principal, *, expose=()):
    from mcp.server import MCPServer

    srv = MCPServer("RunBricks")

    @srv.tool()
    async def list_fleets() -> list[dict]:
        """Inspect visible deployments."""
        return await Fleets(app, principal).list()

    @srv.tool()
    async def list_workers() -> dict:
        """Inspect tenant queue pressure, limits and worker assignments."""
        return await Workers(app, principal).snapshot()

    @srv.tool()
    async def get_trace(run_id: str) -> list[dict]:
        """Read operational events for one run."""
        return await app.trace(run_id, principal=principal)

    @srv.tool()
    async def list_runs() -> list[dict]:
        """List operational summaries without agent inputs or outputs."""
        return [
            r.model_dump(exclude={"output", "awaiting", "session"})
            for r in await app.runs(principal=principal)
        ]

    if expose:

        @srv.tool()
        async def invoke_agent(agent: str, message: str, key: str) -> dict:
            """Submit an explicitly published agent with an idempotency key."""
            require(principal, "run")
            if agent not in expose or not key:
                raise ValueError("invalid submission")
            result = await app.run(agent, message, key=key, principal=principal)
            return result.model_dump()

    return srv


def remote_tool(session, name, schema, *, permissions, effect="write", approval=True):
    from ..types import tool

    async def execute(value):
        validated = schema.model_validate(value)
        result = await session.call_tool(name, validated.model_dump(mode="json"))
        if result.is_error:
            raise RuntimeError("remote MCP error")
        return [item.model_dump(mode="json") for item in result.content]

    execute.__annotations__["value"] = schema
    return tool(execute, name=name, permissions=permissions, effect=effect, approval=approval)
