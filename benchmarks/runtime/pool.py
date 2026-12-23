"""A fixed-frame loopback transport into the installed RunBricks SDK, for benchmarking only."""

import asyncio
import os
import sys
from pathlib import Path

from runbricks import SQLite
from runbricks.demo import build, order_status

ORDERS = [("1042", "Shipped"), ("1089", "Delivered"), ("1021", "Processing")]


def payload(i):
    order, _ = ORDERS[i % len(ORDERS)]
    return f"{i:08d} track {order} ".encode().ljust(1024, b"x")


async def main(directory):
    receipt = directory / "receipt"
    async with build(SQLite(directory / "shard.db")) as app:

        async def serve(reader, writer):
            try:
                while frame := await reader.read(1):
                    data = await reader.readexactly(1024)
                    i = int(data[:8])
                    assert data == payload(i)
                    order, status = ORDERS[i % len(ORDERS)]
                    if frame == b"T":
                        # This specific read tool needs no services or execution context.
                        assert await order_status.execute(None, {"order": order}) == status
                    else:
                        key = "lost-response" if frame in (b"C", b"R") else None
                        run = await app.run("tracking", data.decode(), key=key)
                        assert run.success and run.output == f"Order {order} · {status}"
                        if frame == b"C":
                            receipt.write_text(run.id)
                            os._exit(37)  # Fault injection after commit, before the response.
                        if frame == b"R":
                            assert run.id == receipt.read_text()
                            trace = await app.trace(run.id)
                            assert sum(e["name"] == "run.claimed" for e in trace) == 1
                    writer.write(data[:8])
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        app.plan()
        await app.runs(limit=1)
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        print(server.sockets[0].getsockname()[1], flush=True)
        async with server:
            await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
