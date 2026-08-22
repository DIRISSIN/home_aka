"""Raw FFmpeg subprocess helpers. No MoviePy."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import List, Sequence


class FFmpegError(RuntimeError):
    pass


def require_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise FFmpegError("ffmpeg is not on PATH")
    return path


def run_ffmpeg(args: Sequence[str], *, timeout: int = 600) -> None:
    binary = require_ffmpeg()
    cmd = [binary, "-hide_banner", "-loglevel", "error", *list(args)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise FFmpegError(proc.stderr.strip() or f"ffmpeg exited {proc.returncode}")


def probe_duration(path: str) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0.0
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            path,
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return 0.0
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0


def write_concat_list(paths: Sequence[str], dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    lines = ["ffconcat version 1.0"]
    for raw in paths:
        posix = Path(raw).resolve().as_posix().replace("'", r"\'")
        lines.append(f"file '{posix}'")
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dest


def concat_copy(paths: Sequence[str], output: str) -> List[str]:
    """Stream-copy concat demuxer. Zero re-encode. Requires identical codecs."""
    list_path = Path(output).with_suffix(".concat.txt")
    write_concat_list(paths, list_path)
    return [
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        output,
    ]


def concat_reencode(
    paths: Sequence[str],
    output: str,
    *,
    width: int,
    height: int,
    fps: int,
    crf: int = 18,
    preset: str = "veryfast",
) -> List[str]:
    """Re-encode only when aspect ratio changes or a mid-chunk cut is required."""
    list_path = Path(output).with_suffix(".concat.txt")
    write_concat_list(paths, list_path)
    return [
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-vf",
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},fps={fps},format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        output,
    ]
