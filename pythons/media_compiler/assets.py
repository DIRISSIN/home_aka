"""Resolve Cloudinary / Supabase / local media onto disk for FFmpeg."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

from media_compiler.ast import VideoAST


_HTTP = ("http://", "https://")
_SUPABASE_SCHEME = "supabase://"


def is_remote_asset(uri: str) -> bool:
    value = (uri or "").strip()
    return value.startswith(_HTTP) or value.startswith(_SUPABASE_SCHEME)


def parse_supabase_ref(uri: str) -> Optional[Tuple[str, str]]:
    """
    Accepts:
      supabase://b_roll_library/script_id/ch_00.jpg
      https://<proj>.supabase.co/storage/v1/object/public/b_roll_library/script_id/ch_00.jpg
      https://<proj>.supabase.co/storage/v1/object/sign/b_roll_library/...
    """
    value = (uri or "").strip()
    if value.startswith(_SUPABASE_SCHEME):
        rest = value[len(_SUPABASE_SCHEME) :]
        bucket, _, key = rest.partition("/")
        if bucket and key:
            return bucket, unquote(key)
        return None
    parsed = urlparse(value)
    match = re.search(r"/storage/v1/object/(?:public|sign|authenticated)/([^/]+)/(.+)", parsed.path)
    if not match:
        return None
    return match.group(1), unquote(match.group(2))


def _suffix(uri: str, fallback: str) -> str:
    path = urlparse(uri).path if uri.startswith(_HTTP) else uri
    suffix = Path(path.split("?")[0]).suffix
    return suffix if suffix else fallback


def materialize_asset(uri: str, dest: Path, *, timeout: int = 60) -> Path:
    """Download a remote URI (or copy a local path) to dest. dest includes filename."""
    if not uri:
        raise ValueError("empty asset URI")
    if not is_remote_asset(uri):
        local = Path(uri)
        if local.is_file():
            return local.resolve()
        raise FileNotFoundError(uri)

    dest.parent.mkdir(parents=True, exist_ok=True)
    ref = parse_supabase_ref(uri)
    if ref and not uri.startswith(_HTTP):
        _download_supabase(ref[0], ref[1], dest)
        return dest

    request = Request(uri, headers={"User-Agent": "GetAuditScript-MediaCompiler/1.0"})
    with urlopen(request, timeout=timeout) as resp, dest.open("wb") as out:
        out.write(resp.read())
    return dest


def _download_supabase(bucket: str, key: str, dest: Path) -> None:
    from supabase import create_client

    url = os.environ["SUPABASE_URL"]
    key_env = (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_SECRET_KEY")
        or os.environ.get("SUPABASE_PUBLISHABLE_KEY")
    )
    sb = create_client(url, key_env)
    data = sb.storage.from_(bucket).download(key)
    dest.write_bytes(data)


def materialize_ast_assets(ast: VideoAST, work_dir: Path, *, dry_run: bool = False) -> VideoAST:
    """Rewrite audio_path / background_image to local files FFmpeg can open."""
    if dry_run:
        return ast
    audio_dir = work_dir / "source_audio"
    bg_dir = work_dir / "source_bg"
    for chunk in ast.chunks:
        if is_remote_asset(chunk.audio_path):
            audio_dest = audio_dir / f"{chunk.chunk_id}{_suffix(chunk.audio_path, '.mp3')}"
            chunk.audio_path = str(materialize_asset(chunk.audio_path, audio_dest))
        if is_remote_asset(chunk.visual.background_image):
            bg_dest = bg_dir / f"{chunk.chunk_id}{_suffix(chunk.visual.background_image, '.jpg')}"
            chunk.visual.background_image = str(
                materialize_asset(chunk.visual.background_image, bg_dest)
            )
    return ast
