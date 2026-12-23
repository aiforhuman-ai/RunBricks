"""Optional real embedded-engine round trip. Run directly outside pytest."""

import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from hatchet_sdk import Hatchet
from hatchet_sdk.config import ClientConfig, EmbeddedHatchetConfig
from hatchet_sdk.embedded import resolve_embedded_connection

from runbricks import SQLite
from runbricks.demo import build
from runbricks.extras.engines import HatchetExecutor


def worker():
    app = build(SQLite(sys.argv[2]))
    HatchetExecutor(Hatchet(), app).worker(slots=2).start()


async def check(h, db):
    async with build(SQLite(db)) as app:
        app.executor = HatchetExecutor(h, app)
        result = await app.run("tracking", "1042")
        assert result.output == "Order 1042 · Shipped", result
        print("Hatchet worker round trip passed")


def main():
    config = resolve_embedded_connection(ClientConfig(embedded=EmbeddedHatchetConfig()))
    h = Hatchet(config)
    with tempfile.TemporaryDirectory() as tmp:
        db = str(Path(tmp) / "store.db")
        env = dict(
            os.environ,
            HATCHET_CLIENT_TOKEN=config.token,
            HATCHET_CLIENT_HOST_PORT=config.host_port,
            HATCHET_CLIENT_SERVER_URL=config.server_url,
            HATCHET_CLIENT_TLS_STRATEGY="none",
        )
        p = subprocess.Popen([sys.executable, __file__, "worker", db], env=env)
        try:
            import time

            time.sleep(5)
            if p.poll() is not None:
                raise RuntimeError("worker exited")
            asyncio.run(asyncio.wait_for(check(h, db), timeout=25))
        finally:
            p.terminate()
            p.wait(timeout=20)
            h.stop_embedded()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        worker()
    else:
        main()
