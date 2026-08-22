"""End-to-end compile: align → QA → parallel chunk render → concat."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional, Sequence

from media_compiler.aligner import align_ast
from media_compiler.assembler import assemble_master, assemble_shorts
from media_compiler.ast import CompileResult, VideoAST
from media_compiler.assets import materialize_ast_assets
from media_compiler.chunk_renderer import render_all_chunks
from media_compiler.qa_gate import TimelineQAGate


def compile_video(
    ast: VideoAST,
    work_dir: str | Path,
    *,
    word_segments_by_chunk: Optional[Dict[str, Sequence[dict]]] = None,
    dry_run: bool = False,
    skip_align: bool = False,
) -> CompileResult:
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)

    ast = materialize_ast_assets(ast, work, dry_run=dry_run)

    if not skip_align:
        ast = align_ast(ast, word_segments_by_chunk=word_segments_by_chunk)

    TimelineQAGate().validate(ast)

    chunk_paths = render_all_chunks(ast, work / "chunks", dry_run=dry_run)
    master = assemble_master(ast, chunk_paths, work / "out", dry_run=dry_run)
    shorts = assemble_shorts(ast, work / "out", dry_run=dry_run)
    return CompileResult(master_path=master, shorts=shorts, chunk_paths=chunk_paths, ast=ast)
