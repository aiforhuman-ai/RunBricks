"""asyncio reference coordinator. stdin/stdout is used only by the benchmark driver."""

import asyncio
import sys
import time


async def agent(mailbox, state):
    while True:
        reply, delay = await mailbox.get()
        if delay:
            await asyncio.sleep(delay)
        reply.put_nowait(state)


async def rpc(boxes, mode, n, lanes, ports):
    async def lane(j):
        reader, writer = await asyncio.open_connection("127.0.0.1", ports[j % len(ports)])
        back = asyncio.Queue()
        durations = []
        for i in range(j, n, lanes):
            start = time.monotonic_ns()
            boxes[i].put_nowait((back, 0))
            block = await back.get()
            assert int(block[:8]) == i
            writer.write(mode + block)
            await writer.drain()
            if mode == b"C":
                assert await reader.read(1) == b""
            else:
                assert await reader.readexactly(8) == block[:8]
            durations.append((time.monotonic_ns() - start) // 1000)
        writer.close()
        await writer.wait_closed()
        return durations

    return [v for row in await asyncio.gather(*(lane(j) for j in range(lanes))) for v in row]


async def main():
    print("ready", flush=True)
    tasks, boxes, index = [], [], {}
    while line := sys.stdin.readline():
        op, *args = line.split()
        n, *more = map(int, args)
        if op == "index":
            index = {i: i * 1024 for i in range(n)}
            print("ok", len(index), sum(index.values()), flush=True)
        elif op == "spawn":
            with open("agents.bin", "rb") as src:
                for i in range(n):
                    assert src.tell() == index[i]
                    block = src.read(1024)
                    assert len(block) == 1024 and int(block[:8]) == i
                    boxes.append(asyncio.Queue(maxsize=1))
                    tasks.append(asyncio.create_task(agent(boxes[-1], block)))
            await asyncio.sleep(0)
            print("ok", len(tasks), sum(index[i] for i in range(n)), flush=True)
        elif op in ("ping", "wait"):
            rounds, delay = (n, 0) if op == "ping" else (1, n / 1000)
            total = 0
            back = asyncio.Queue()
            for _ in range(rounds):
                for box in boxes:
                    box.put_nowait((back, delay))
                for _ in boxes:
                    total += int((await back.get())[:8])
            print("ok", len(boxes) * rounds, total, flush=True)
        else:
            times = await rpc(boxes, op.encode(), n, more[0], more[1:])
            print("ok", len(times), *times, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
