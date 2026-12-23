"""Bridge an existing agent as one trusted, opaque invocation.

Framework-owned side effects have no RunBricks interception. Treat such agents as
write tools in a Workflow, or use only read-only framework agents as models.
"""

from __future__ import annotations

from ..components import invoke
from ..providers import encode
from ..types import Turn


class External:
    capabilities = frozenset()

    def __init__(self, agent, *, version="1"):
        self.agent = agent
        self.version = version

    async def generate(self, request):
        if request.tools or request.history or request.instructions:
            raise ValueError(
                "opaque adapters accept a single input, configure the wrapped agent directly"
            )
        return Turn(text=encode(await self.call(request.input)))

    async def call(self, value):
        return await invoke(self.agent, value)


class PydanticAI(External):
    async def call(self, value):
        from pydantic_core import to_jsonable_python

        return to_jsonable_python((await self.agent.run(encode(value))).output)


class OpenAIAgents(External):
    async def call(self, value):
        from agents import Runner
        from pydantic_core import to_jsonable_python

        return to_jsonable_python((await Runner.run(self.agent, encode(value))).final_output)


class GoogleADK(External):
    async def call(self, value):
        from uuid import uuid4

        from google.adk.runners import InMemoryRunner
        from google.genai import types

        runner = InMemoryRunner(agent=self.agent, app_name="runbricks")
        try:
            user = uuid4().hex
            session = await runner.session_service.create_session(
                app_name="runbricks", user_id=user
            )
            message = types.Content(role="user", parts=[types.Part(text=encode(value))])
            final = []
            async for event in runner.run_async(
                user_id=user, session_id=session.id, new_message=message
            ):
                if event.is_final_response() and event.content:
                    final.extend(p.text for p in event.content.parts if p.text)
            return "".join(final)
        finally:
            await runner.close()
