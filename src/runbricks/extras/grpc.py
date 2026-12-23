"""Async gRPC service using protobuf StringValue envelopes carrying the public JSON request schema."""

import json

import grpc
from google.protobuf.wrappers_pb2 import StringValue

from ..components import AccessDenied, Conflict, invoke


def encode(obj):
    return StringValue(value=json.dumps(obj)).SerializeToString()


def decode(data):
    return json.loads(StringValue.FromString(data).value)


def register(server, app, authenticate):
    async def request(method, body, ctx):
        try:
            principal = await invoke(authenticate, dict(ctx.invocation_metadata()))
            if principal is None:
                raise AccessDenied()
            if method == "Submit":
                handle = await app.submit(
                    body["agent"],
                    body["input"],
                    principal=principal,
                    key=body.get("key"),
                    session=body.get("session"),
                    fleet=body.get("fleet"),
                )
                return dict(id=handle.id)
            if method == "Get":
                return (await app.get(body["id"], principal=principal)).model_dump()
            if method == "Trace":
                return await app.trace(body["id"], principal=principal)
        except AccessDenied:
            await ctx.abort(grpc.StatusCode.PERMISSION_DENIED, "permission denied")
        except KeyError:
            await ctx.abort(grpc.StatusCode.NOT_FOUND, "resource not found")
        except Conflict:
            await ctx.abort(grpc.StatusCode.ABORTED, "state changed")
        except (TypeError, ValueError):
            await ctx.abort(grpc.StatusCode.INVALID_ARGUMENT, "invalid input")

    def handler(method):
        async def call(body, ctx):
            return await request(method, body, ctx)

        return grpc.unary_unary_rpc_method_handler(
            call, request_deserializer=decode, response_serializer=encode
        )

    server.add_generic_rpc_handlers(
        (
            grpc.method_handlers_generic_handler(
                "runbricks.v1.Runs", {n: handler(n) for n in ("Submit", "Get", "Trace")}
            ),
        )
    )


def client(channel, method):
    return channel.unary_unary(
        "/runbricks.v1.Runs/" + method, request_serializer=encode, response_deserializer=decode
    )
