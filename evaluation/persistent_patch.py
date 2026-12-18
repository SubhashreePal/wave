"""One controlled Neon patch check. All GitHub and LLM responses are synthetic."""
import argparse
import asyncio
import hashlib
import logging
import traceback
from uuid import UUID

import httpx
from sqlalchemy import select

from backend.app.database.models import Patch, SourceFile
from backend.app.main import create_app, storage
from backend.app.services import jobs, patches
from .evaluate_retrieval import BASE, check, isolated
from .fix_smoke import MockFix
from .persistent_review import verify
from .review_smoke import COMMIT


def github(request):
    check(request.method == "GET", "Read only")
    if request.url.path.endswith("/branches/main"):
        return httpx.Response(200, json={"name": "main", "commit": {"sha": COMMIT}})
    return httpx.Response(200, json={"owner": {"login": "wave-fixture"}, "name": "specialists",
                                    "private": False, "visibility": "public", "default_branch": "main"})


class Interrupted(Exception):
    pass


async def exercise(app, worker, step, scope, owner, foreign, finding, threads):
    def original():
        with worker.transaction() as db:
            return db.scalar(select(SourceFile.sanitized_text).where(
                SourceFile.snapshot_id == scope.snapshot_id, SourceFile.id == UUID(finding["source_file_id"])))

    before = original()
    app.state.fix_scope = worker.fix_scope = scope
    worker.fix_provider = MockFix()
    response = await owner.post(BASE+"/fixes", json={"finding_id": finding["id"]})
    check(response.status_code == 202, "Fix submission")
    pid = UUID(response.json()["patch_id"])
    path = BASE + "/fixes/" + str(pid)
    await step("fix")
    with worker.transaction() as db:
        patch = db.get(Patch, pid)
        threads.append(patch.graph_thread_id)
        print("Patch state", patch.applicability_status, patch.approval_status, patch.validation, flush=True)
        check(patch.approval_status == "pending", "Pending")
        digest = hashlib.sha256(patch.diff.encode()).hexdigest()
        check(digest == patch.digest, "Digest")
    check((await foreign.get(path)).status_code == 404, "Isolation")

    # Abort after a real LangGraph resume, before the transaction can commit.
    try:
        with worker.transaction() as db:
            jobs.lock_workspace(db, scope.workspace_id)
            patches.decide(db, scope.workspace_id, pid, digest, "rejected")
            db.flush()
            raise Interrupted
    except Interrupted:
        pass
    storage.engine.dispose()
    restarted = create_app(app.state.settings)
    restarted.state.freshness_transport = httpx.MockTransport(github)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restarted), base_url=owner.base_url,
                                 cookies=owner.cookies, headers={"Origin": owner.headers["Origin"]}) as client:
        preview = (await client.get(path)).json()
        check(preview["approval_status"] == "pending", "Recovery")
        print("PASS interrupted decision rollback and fresh app resume", flush=True)
        body = {"patch_digest": digest}
        approvals = await asyncio.gather(*(client.post(path+"/approve", json=body) for _ in range(2)))
        print("Concurrent decisions", [r.status_code for r in approvals], flush=True)
        check(all(r.status_code == 200 and r.json()["status"] == "approved" for r in approvals), "Race")
        check((await client.post(path+"/reject", json=body)).status_code == 409, "Conflicting decision")
        download = await client.get(path+"/download")
        check(download.status_code == 200 and download.content == preview["diff"].encode()
              and hashlib.sha256(download.content).hexdigest() == digest and original() == before, "Export")
        print("PASS concurrent approvals, conflict, immutable source and exact export", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--neon", action="store_true", required=True)
    parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        with isolated() as (_, local):
            asyncio.run(verify(local, patch_check=exercise))
    except Exception as exc:
        frames = [(f.name, f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-6:]]
        raise SystemExit(f"Patch check stopped ({type(exc).__name__}) {frames}") from None
    finally:
        storage.close()
