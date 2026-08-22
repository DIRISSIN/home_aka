"""Master concat (stream copy) and Shorts assembly."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from media_compiler.ast import ChunkNode, RenderSpec, VideoAST
from media_compiler.ffmpeg_cmd import concat_copy, concat_reencode, run_ffmpeg


def assemble_master(
    ast: VideoAST,
    chunk_paths: List[str],
    output_dir: Path,
    *,
    dry_run: bool = False,
) -> str:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    dest = str(output_dir / f"{ast.output_basename}.mp4")
    args = concat_copy(chunk_paths, dest)
    if not dry_run:
        run_ffmpeg(args)
    return dest


def _needs_vertical_reencode(spec: RenderSpec) -> bool:
    return spec.short_width != spec.width or spec.short_height != spec.height


def assemble_shorts(
    ast: VideoAST,
    output_dir: Path,
    *,
    dry_run: bool = False,
    force_mid_chunk_cut: bool = False,
) -> Dict[str, str]:
    """
    Concat only chunks that share a short_group_id.

    Stream-copy when every member is a whole already-rendered chunk of the
    same codec. Re-encode (-c:v libx264) when forcing a mid-chunk cut or
    changing aspect ratio to 9:16.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    results: Dict[str, str] = {}
    reencode = force_mid_chunk_cut or _needs_vertical_reencode(ast.render)

    for group_id, members in ast.short_groups().items():
        ordered = sorted(members, key=lambda c: c.index)
        paths = [_chunk_path(c) for c in ordered]
        dest = str(output_dir / f"short_{group_id}.mp4")
        if reencode:
            args = concat_reencode(
                paths,
                dest,
                width=ast.render.short_width,
                height=ast.render.short_height,
                fps=ast.render.fps,
                crf=ast.render.crf,
                preset=ast.render.preset,
            )
        else:
            args = concat_copy(paths, dest)
        if not dry_run:
            run_ffmpeg(args)
        results[group_id] = dest
    return results


def _chunk_path(chunk: ChunkNode) -> str:
    if not chunk.rendered_path:
        raise RuntimeError(f"chunk {chunk.chunk_id} has not been rendered")
    return chunk.rendered_path
