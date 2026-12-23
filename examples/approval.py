"""Submit, stop, reopen and authorize the exact operation using the public API."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from runbricks import Principal, SQLite
from runbricks.demo import build


async def main():
    requester = Principal(tenant="acme", subject="user", grants={"run", "refund"})
    reviewer = Principal(tenant="acme", subject="manager", grants={"approve"})
    with TemporaryDirectory() as folder:
        path = Path(folder) / "runs.sqlite3"
        async with build(SQLite(path)) as app:
            result = await app.run(
                "support", "Refund order 1089", principal=requester, key="case-42"
            )
            assert result.status == "waiting"
        async with build(SQLite(path)) as app:
            review = await app.review(result.id, principal=reviewer)
            assert review["arguments"] == {"order": "1089"}
            await app.decide(result.id, review["digest"], True, principal=reviewer)
            print((await app.get(result.id, principal=requester)).output)


if __name__ == "__main__":
    asyncio.run(main())
