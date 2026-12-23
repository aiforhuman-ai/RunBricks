"""Single-namespace RunBricksFleet reconciler. Deleting a CR retains the fleet."""

from __future__ import annotations

import asyncio
import os
import ssl
from pathlib import Path

import httpx

from ..operations import Fleet


async def reconcile(api, obj):
    meta = obj["metadata"]
    desired = Fleet(name=meta["name"], **obj["spec"])
    path = "/v1/fleets/" + desired.name
    response = await api.get(path)
    previous = obj.get("status", {})
    if response.status_code != 404:
        response.raise_for_status()
        current = Fleet.model_validate(response.json())
        if current.revision != previous.get("revision"):
            # Permit recovery after a successful update with a lost status write.
            if current.model_copy(update={"revision": 0}) != desired:
                return {"phase": "Conflict", "observedGeneration": meta["generation"]}
        if current.model_copy(update={"revision": 0}) == desired:
            return {
                "phase": "Ready",
                "revision": current.revision,
                "observedGeneration": meta["generation"],
            }
        desired.revision = current.revision
    result = await api.put(path, json=desired.model_dump())
    result.raise_for_status()
    return {
        "phase": "Ready",
        "revision": result.json()["revision"],
        "observedGeneration": meta["generation"],
    }


async def serve():
    root = Path("/var/run/secrets/kubernetes.io/serviceaccount")
    ns = (root / "namespace").read_text().strip()
    group = f"/apis/runbricks.io/v1alpha1/namespaces/{ns}/runbricksfleets"
    ctx = ssl.create_default_context(cafile=str(root / "ca.crt"))
    async with (
        httpx.AsyncClient(
            base_url="https://kubernetes.default.svc", verify=ctx, trust_env=False
        ) as kube,
        httpx.AsyncClient(
            base_url=os.environ["RUNBRICKS_URL"],
            headers={"Authorization": "Bearer " + os.environ["RUNBRICKS_TOKEN"]},
            trust_env=False,
        ) as api,
    ):
        while True:
            try:
                kube.headers["Authorization"] = "Bearer " + (root / "token").read_text().strip()
                response = await kube.get(group)
                response.raise_for_status()
                for obj in response.json()["items"]:
                    meta = obj["metadata"]
                    if meta.get("deletionTimestamp"):
                        continue
                    try:
                        status = await reconcile(api, obj)
                    except (ValueError, httpx.HTTPError):
                        status = {"phase": "Error", "observedGeneration": meta["generation"]}
                    if obj.get("status") != status:
                        reply = await kube.patch(
                            group + "/" + meta["name"] + "/status",
                            json={
                                "metadata": {"resourceVersion": meta["resourceVersion"]},
                                "status": status,
                            },
                            headers={"Content-Type": "application/merge-patch+json"},
                        )
                        reply.raise_for_status()
            except httpx.HTTPError as exc:
                print("reconciliation delayed", type(exc).__name__, flush=True)
            await asyncio.sleep(15)


if __name__ == "__main__":
    asyncio.run(serve())
