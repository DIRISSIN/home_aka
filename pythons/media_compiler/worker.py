"""
Supabase render_jobs worker.

Claims with public.claim_render_job (FOR UPDATE SKIP LOCKED).
Uploads master → final-videos and shorts → shorts-assets.
Writes COMPLETED / FAILED so a Database Webhook can POST to Make.com.
"""

from __future__ import annotations

import os
import socket
import tempfile
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from media_compiler.ast import TimelineQAError, VideoAST
from media_compiler.pipeline import compile_video


TERMINAL_OK = "COMPLETED"
TERMINAL_FAIL = "FAILED"
MASTER_BUCKET = os.getenv("RENDER_MASTER_BUCKET", "final-videos")
SHORTS_BUCKET = os.getenv("RENDER_SHORTS_BUCKET", "shorts-assets")


def _client():
    from supabase import create_client

    url = os.environ["SUPABASE_URL"]
    key = (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_SECRET_KEY")
        or os.environ.get("SUPABASE_PUBLISHABLE_KEY")
    )
    if not key:
        raise RuntimeError("Supabase key missing")
    return create_client(url, key)


def _parse_ast(raw: Any) -> VideoAST:
    if hasattr(VideoAST, "model_validate"):
        return VideoAST.model_validate(raw)
    return VideoAST.parse_obj(raw)


def public_object_url(bucket: str, key: str) -> str:
    base = os.environ.get("SUPABASE_URL", "").rstrip("/")
    return f"{base}/storage/v1/object/public/{bucket}/{key}"


def upload_mp4(client: Any, bucket: str, key: str, local_path: str) -> str:
    data = Path(local_path).read_bytes()
    client.storage.from_(bucket).upload(
        key,
        data,
        {"content-type": "video/mp4", "upsert": "true"},
    )
    return public_object_url(bucket, key)


def make_orchestrator_payload(
    *,
    job_id: str,
    script_id: Optional[str],
    status: str,
    master_url: Optional[str] = None,
    shorts_urls: Optional[Dict[str, str]] = None,
    error_message: Optional[str] = None,
) -> Dict[str, Any]:
    """Shape Make.com reads from the Database Webhook `record.output` field."""
    return {
        "job_id": job_id,
        "script_id": script_id,
        "status": status,
        "master_url": master_url,
        "shorts": shorts_urls or {},
        "error_message": error_message,
        "orchestrator": "make.com",
    }


def claim_job(worker_id: str, client: Any = None) -> Optional[Dict[str, Any]]:
    sb = client or _client()
    response = sb.rpc("claim_render_job", {"p_worker_id": worker_id}).execute()
    data = response.data
    if not data:
        return None
    if isinstance(data, list):
        return data[0] if data else None
    return data


def finish_job(
    job_id: str,
    *,
    status: str,
    output: Optional[Dict[str, Any]] = None,
    error_message: Optional[str] = None,
    client: Any = None,
) -> None:
    if status not in (TERMINAL_OK, TERMINAL_FAIL):
        raise ValueError(f"terminal status must be {TERMINAL_OK} or {TERMINAL_FAIL}")
    sb = client or _client()
    now = datetime.now(timezone.utc).isoformat()
    sb.table("render_jobs").update(
        {
            "status": status,
            "finished_at": now,
            "updated_at": now,
            "output": output or {},
            "error_message": error_message,
        }
    ).eq("id", job_id).execute()


def _publish_outputs(
    job: Dict[str, Any],
    result: Any,
    *,
    client: Any,
    dry_run: bool,
) -> Dict[str, Any]:
    script_id = str(job.get("script_id") or result.ast.script_id)
    job_id = str(job["id"])
    payload = make_orchestrator_payload(
        job_id=job_id,
        script_id=script_id,
        status=TERMINAL_OK,
        master_url=None,
        shorts_urls={},
    )
    payload["master_path"] = result.master_path
    payload["chunk_paths"] = result.chunk_paths
    if dry_run or client is None:
        return payload
    master_key = f"{script_id}/{job_id}/master.mp4"
    payload["master_url"] = upload_mp4(client, MASTER_BUCKET, master_key, result.master_path)
    shorts_urls: Dict[str, str] = {}
    for group_id, path in (result.shorts or {}).items():
        key = f"{script_id}/{job_id}/{group_id}.mp4"
        shorts_urls[group_id] = upload_mp4(client, SHORTS_BUCKET, key, path)
    payload["shorts"] = shorts_urls
    return payload


def process_job(
    job: Dict[str, Any],
    *,
    work_dir: Optional[str] = None,
    dry_run: bool = False,
    client: Any = None,
) -> Dict[str, Any]:
    ast = _parse_ast(job["ast"])
    root = Path(work_dir) / str(job["id"]) if work_dir else Path(
        tempfile.mkdtemp(prefix=f"render_{job['id']}_")
    )
    root.mkdir(parents=True, exist_ok=True)
    result = compile_video(ast, root, dry_run=dry_run)
    return _publish_outputs(job, result, client=client, dry_run=dry_run)


def run_once(
    *,
    worker_id: Optional[str] = None,
    work_dir: Optional[str] = None,
    dry_run: bool = False,
    client: Any = None,
) -> Optional[str]:
    worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    job = claim_job(worker_id, client=client)
    if not job:
        return None
    job_id = str(job["id"])
    try:
        output = process_job(job, work_dir=work_dir, dry_run=dry_run, client=client)
        finish_job(job_id, status=TERMINAL_OK, output=output, client=client)
        return job_id
    except TimelineQAError as exc:
        fail_out = make_orchestrator_payload(
            job_id=job_id,
            script_id=str(job.get("script_id") or ""),
            status=TERMINAL_FAIL,
            error_message=str(exc),
        )
        fail_out["qa_failures"] = exc.failures
        finish_job(
            job_id,
            status=TERMINAL_FAIL,
            error_message=str(exc),
            output=fail_out,
            client=client,
        )
        return job_id
    except Exception:
        finish_job(
            job_id,
            status=TERMINAL_FAIL,
            error_message=traceback.format_exc()[-2000:],
            client=client,
        )
        return job_id


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv()
    job_id = run_once(dry_run=os.getenv("RENDER_DRY_RUN", "") == "1")
    print("idle" if job_id is None else f"processed {job_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
