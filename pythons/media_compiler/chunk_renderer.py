"""Per-chunk FFmpeg compositor. One process per chunk; safe to run in parallel."""

from __future__ import annotations

from pathlib import Path
from typing import List, Sequence

from media_compiler.ast import ChunkNode, OverlayKind, RenderSpec, VideoAST
from media_compiler.ffmpeg_cmd import probe_duration, run_ffmpeg
from media_compiler.overlays import render_overlay_png


def _esc_drawtext(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(":", r"\:")
        .replace("'", r"\'")
        .replace("%", r"\%")
    )


def _ken_burns_filter(chunk: ChunkNode, spec: RenderSpec, duration: float) -> str:
    kb = chunk.visual.ken_burns
    sw = int(spec.width * kb.zoom_end)
    sh = int(spec.height * kb.zoom_end)
    dur = max(duration, 0.001)
    x_expr = f"({sw}-{spec.width})*t/{dur:.4f}*{kb.pan_x:.4f}"
    y_expr = f"({sh}-{spec.height})*t/{dur:.4f}*{kb.pan_y:.4f}"
    return (
        f"[0:v]scale={sw}:{sh},crop={spec.width}:{spec.height}:{x_expr}:{y_expr},"
        f"fps={spec.fps},format=rgba[bg]"
    )


def build_chunk_ffmpeg_args(
    chunk: ChunkNode,
    spec: RenderSpec,
    *,
    overlay_pngs: Sequence[Path],
    output: str,
    duration: float,
) -> List[str]:
    args: List[str] = [
        "-y",
        "-loop",
        "1",
        "-framerate",
        str(spec.fps),
        "-i",
        chunk.visual.background_image,
        "-i",
        chunk.audio_path,
    ]
    for png in overlay_pngs:
        args.extend(["-i", str(png)])

    filters = [_ken_burns_filter(chunk, spec, duration)]
    last = "bg"
    image_cues = [
        cue
        for cue in chunk.visual.overlays
        if cue.kind != OverlayKind.DRAWTEXT and cue.start is not None and cue.end is not None
    ]
    for i, cue in enumerate(image_cues):
        stream_in = i + 2  # 0=bg image, 1=audio
        nxt = f"v{i}"
        enable = f"between(t,{cue.start:.3f},{cue.end:.3f})"
        filters.append(
            f"[{last}][{stream_in}:v]overlay={cue.x}:{cue.y}:enable='{enable}':format=auto[{nxt}]"
        )
        last = nxt

    draw_filters = []
    for cue in chunk.visual.overlays:
        if cue.kind != OverlayKind.DRAWTEXT or cue.start is None or cue.end is None:
            continue
        text = _esc_drawtext(cue.drawtext or str(cue.payload.get("label") or ""))
        enable = f"between(t,{cue.start:.3f},{cue.end:.3f})"
        draw_filters.append(
            f"drawtext=text='{text}':fontsize=48:fontcolor=white:borderw=2:"
            f"x=(w-text_w)/2:y=80:enable='{enable}'"
        )

    tail = ",".join(draw_filters + [f"format={spec.pixel_format}"])
    filters.append(f"[{last}]{tail}[vout]")

    args.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[vout]",
            "-map",
            "1:a",
            "-t",
            f"{duration:.3f}",
            "-c:v",
            spec.video_codec,
            "-preset",
            spec.preset,
            "-crf",
            str(spec.crf),
            "-c:a",
            spec.audio_codec,
            "-pix_fmt",
            spec.pixel_format,
            "-movflags",
            "+faststart",
            output,
        ]
    )
    return args


def render_chunk(
    chunk: ChunkNode,
    spec: RenderSpec,
    work_dir: Path,
    *,
    dry_run: bool = False,
) -> str:
    chunk_dir = work_dir / chunk.chunk_id
    chunk_dir.mkdir(parents=True, exist_ok=True)
    duration = chunk.duration or probe_duration(chunk.audio_path)
    if duration <= 0:
        timed = [t.end for t in chunk.tokens if t.end is not None]
        duration = max(timed) if timed else 1.0
    chunk.duration = duration

    overlay_pngs: List[Path] = []
    for cue in chunk.visual.overlays:
        if cue.kind == OverlayKind.DRAWTEXT:
            continue
        png = chunk_dir / f"{cue.overlay_id}.png"
        if not dry_run:
            render_overlay_png(cue, png)
        overlay_pngs.append(png)

    output = str(chunk_dir / f"{chunk.chunk_id}.mp4")
    args = build_chunk_ffmpeg_args(
        chunk, spec, overlay_pngs=overlay_pngs, output=output, duration=duration
    )
    if not dry_run:
        run_ffmpeg(args)
    chunk.rendered_path = output
    return output


def render_all_chunks(
    ast: VideoAST,
    work_dir: Path,
    *,
    dry_run: bool = False,
) -> List[str]:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    def _one(chunk: ChunkNode) -> str:
        return render_chunk(chunk, ast.render, work_dir, dry_run=dry_run)

    paths: List[str] = [""] * len(ast.chunks)
    workers = 1 if dry_run else ast.render.workers
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_one, chunk): i for i, chunk in enumerate(ast.chunks)}
        for fut in as_completed(futs):
            idx = futs[fut]
            paths[idx] = fut.result()
    return paths
