"""Fail the job before any FFmpeg process is spawned."""

from __future__ import annotations

from typing import List

from media_compiler.ast import ChunkNode, TimelineQAError, TokenKind, VideoAST


class TimelineQAGate:
    overlap_epsilon = 0.02
    min_short_seconds = 1.0
    max_short_seconds = 90.0

    def validate(self, ast: VideoAST) -> None:
        failures: List[str] = []
        failures.extend(self._token_clocks(ast))
        failures.extend(self._numeric_coverage(ast))
        failures.extend(self._overlaps(ast))
        failures.extend(self._overlay_clocks(ast))
        failures.extend(self._short_boundaries(ast))
        if failures:
            raise TimelineQAError(failures)

    def _token_clocks(self, ast: VideoAST) -> List[str]:
        out: List[str] = []
        for chunk in ast.chunks:
            for tok in chunk.tokens:
                if tok.kind == TokenKind.PAUSE:
                    continue
                if tok.start is None and tok.end is None:
                    continue
                if tok.start is None or tok.end is None:
                    out.append(f"{tok.token_id}: partial timestamp (start={tok.start}, end={tok.end})")
                    continue
                if tok.start > tok.end:
                    out.append(f"{tok.token_id}: start {tok.start:.3f} > end {tok.end:.3f}")
                if tok.start < 0 or tok.end < 0:
                    out.append(f"{tok.token_id}: negative timestamp")
                if chunk.duration is not None and tok.end - chunk.duration > 0.25:
                    out.append(
                        f"{tok.token_id}: end {tok.end:.3f} exceeds chunk duration {chunk.duration:.3f}"
                    )
        return out

    def _numeric_coverage(self, ast: VideoAST) -> List[str]:
        out: List[str] = []
        for tok in ast.all_tokens():
            if tok.requires_timestamp and not tok.is_timed:
                out.append(
                    f"{tok.token_id}: {tok.kind.value} token '{tok.display_text}' has no timestamps"
                )
        return out

    def _overlaps(self, ast: VideoAST) -> List[str]:
        out: List[str] = []
        for chunk in ast.chunks:
            timed = [t for t in chunk.tokens if t.is_timed]
            timed.sort(key=lambda t: (t.start or 0.0, t.end or 0.0))
            for prev, cur in zip(timed, timed[1:]):
                if (cur.start or 0.0) + self.overlap_epsilon < (prev.end or 0.0):
                    out.append(
                        f"{prev.token_id} overlaps {cur.token_id} "
                        f"({prev.end:.3f} > {cur.start:.3f})"
                    )
        return out

    def _overlay_clocks(self, ast: VideoAST) -> List[str]:
        out: List[str] = []
        for chunk in ast.chunks:
            for cue in chunk.visual.overlays:
                if cue.token_id and chunk.token_by_id(cue.token_id) is None:
                    out.append(f"{cue.overlay_id}: token_id {cue.token_id} not in chunk {chunk.chunk_id}")
                if cue.start is None or cue.end is None:
                    out.append(f"{cue.overlay_id}: overlay missing start/end after alignment")
                    continue
                if cue.start > cue.end:
                    out.append(f"{cue.overlay_id}: overlay start > end")
        return out

    def _short_boundaries(self, ast: VideoAST) -> List[str]:
        out: List[str] = []
        groups = ast.short_groups()
        for group_id, members in groups.items():
            indexes = [c.index for c in members]
            expected = list(range(min(indexes), max(indexes) + 1))
            present = {c.index for c in members}
            holes = [i for i in expected if i not in present]
            if holes:
                out.append(
                    f"short_group {group_id}: non-contiguous chunks, missing index {holes}"
                )
            duration = 0.0
            for chunk in members:
                duration += self._chunk_span(chunk)
                if not any(t.is_timed for t in chunk.tokens):
                    out.append(f"short_group {group_id}: chunk {chunk.chunk_id} has no timed tokens")
            if duration < self.min_short_seconds:
                out.append(
                    f"short_group {group_id}: duration {duration:.2f}s below {self.min_short_seconds}s"
                )
            if duration > self.max_short_seconds:
                out.append(
                    f"short_group {group_id}: duration {duration:.2f}s exceeds {self.max_short_seconds}s"
                )
        return out

    def _chunk_span(self, chunk: ChunkNode) -> float:
        if chunk.duration and chunk.duration > 0:
            return chunk.duration
        timed = [t for t in chunk.tokens if t.is_timed]
        if not timed:
            return 0.0
        return max(t.end or 0.0 for t in timed) - min(t.start or 0.0 for t in timed)
