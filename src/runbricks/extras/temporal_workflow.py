"""Only deterministic workflow code belongs in this module."""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


@workflow.defn(name="runbricks.segment")
class SegmentWorkflow:
    @workflow.run
    async def run(self, job: dict) -> str:
        while True:
            status = await workflow.execute_activity(
                "runbricks.execute",
                job,
                start_to_close_timeout=timedelta(minutes=30),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            if status not in ("running", "queued"):
                return status
            await workflow.sleep(2)
