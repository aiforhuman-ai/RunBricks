"""Bridge recorded events to an OpenTelemetry SDK configured by the host."""


def install(app, provider=None):
    from opentelemetry import trace
    from opentelemetry.trace import Status, StatusCode

    tracer = trace.get_tracer("runbricks", tracer_provider=provider)

    async def export(item):
        if item["name"] not in {
            "run.completed",
            "run.failed",
            "tool.completed",
            "tool.uncertain",
            "model.response",
            "approval.requested",
        }:
            return
        end = int(item["timestamp"] * 1e9)
        attributes = {
            "runbricks." + k: v
            for k, v in item.items()
            if k in {"run", "step", "agent", "release", "tool", "tokens", "error", "model"}
        }
        span = tracer.start_span(
            item["name"], attributes=attributes, start_time=end - int(item.get("ms", 0) * 1e6)
        )
        if item["name"] in ("run.failed", "tool.uncertain"):
            span.set_status(Status(StatusCode.ERROR))
        span.end(end_time=end)

    app.on("*")(export)
    return export
