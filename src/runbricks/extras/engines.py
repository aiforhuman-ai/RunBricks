"""Dispatch one recoverable segment at a time. Workflow history contains only opaque IDs."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from pydantic import BaseModel


class Segment(BaseModel):
    run_id: str
    tenant: str


class HatchetExecutor:
    def __init__(self, hatchet, worker_app, *, name="runbricks-segment"):
        @hatchet.task(
            name=name, input_validator=Segment, execution_timeout=timedelta(minutes=30), retries=2
        )
        async def segment(job: Segment, ctx):
            return {"status": (await worker_app.execute(job.run_id, job.tenant)).status}

        self.task = segment
        self.hatchet = hatchet

    def worker(self, name="runbricks", slots=16):
        return self.hatchet.worker(name, slots=slots, workflows=[self.task])

    async def dispatch(self, app, id, tenant):
        from ..types import RunResult

        await self.task.aio_run(input=Segment(run_id=id, tenant=tenant))
        return await app.store_for(tenant).atomic(
            tenant, lambda tx: RunResult.model_validate(tx.get("run", id))
        )


class TemporalExecutor:
    def __init__(self, client, queue="runbricks"):
        self.client = client
        self.queue = queue

    def worker(self, app):
        from temporalio import activity
        from temporalio.worker import Worker

        from .temporal_workflow import SegmentWorkflow

        @activity.defn(name="runbricks.execute")
        async def execute(job: dict) -> str:
            result = await app.execute(job["id"], job["tenant"])
            return result.status

        return Worker(
            self.client, task_queue=self.queue, workflows=[SegmentWorkflow], activities=[execute]
        )

    async def dispatch(self, app, id, tenant):
        from ..types import RunResult
        from .temporal_workflow import SegmentWorkflow

        await self.client.execute_workflow(
            SegmentWorkflow.run,
            {"tenant": tenant, "id": id},
            id=f"rb-{id}-{uuid4().hex}",
            task_queue=self.queue,
        )
        return await app.store_for(tenant).atomic(
            tenant, lambda tx: RunResult.model_validate(tx.get("run", id))
        )
