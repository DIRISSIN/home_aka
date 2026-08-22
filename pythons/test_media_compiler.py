"""
render_jobs queue for the Media Compiler.

Claiming uses FOR UPDATE SKIP LOCKED inside public.claim_render_job.
Execute is revoked from anon/authenticated; the worker calls it with the
service role. Terminal status COMPLETED | FAILED is what a Dashboard
Database Webhook should listen for (UPDATE of status).
"""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock

from media_compiler.aligner import align_chunk, expand_spoken_units
from media_compiler.assets import is_remote_asset, parse_supabase_ref
from media_compiler.ast import (
    ChunkNode,
    OverlayCue,
    OverlayKind,
    TextToken,
    TimelineQAError,
    TokenKind,
    VideoAST,
    VisualLayer,
)
from media_compiler.chunk_renderer import build_chunk_ffmpeg_args
from media_compiler.ffmpeg_cmd import concat_copy, concat_reencode, write_concat_list
from media_compiler.pipeline import compile_video
from media_compiler.qa_gate import TimelineQAGate
from media_compiler.worker import TERMINAL_FAIL, TERMINAL_OK, make_orchestrator_payload, run_once


def tok(
    token_id: str,
    display: str,
    spoken: str,
    kind: TokenKind = TokenKind.WORD,
    start: float | None = None,
    end: float | None = None,
) -> TextToken:
    return TextToken(
        token_id=token_id,
        display_text=display,
        spoken_text=spoken,
        kind=kind,
        start=start,
        end=end,
    )


def chunk(
    chunk_id: str,
    index: int,
    tokens: List[TextToken],
    *,
    is_short: bool = False,
    short_group_id: str | None = None,
    overlays: List[OverlayCue] | None = None,
    duration: float | None = 8.0,
    rendered_path: str | None = None,
) -> ChunkNode:
    return ChunkNode(
        chunk_id=chunk_id,
        index=index,
        tokens=tokens,
        audio_path=f"{chunk_id}.mp3",
        visual=VisualLayer(
            background_image="bg.png",
            overlays=overlays or [],
        ),
        is_short=is_short,
        short_group_id=short_group_id,
        duration=duration,
        rendered_path=rendered_path,
    )


def aligned_price_tokens() -> List[TextToken]:
    return [
        tok("c0_w0", "Bitcoin", "Bitcoin", start=0.0, end=0.4),
        tok(
            "c0_n0",
            "$67,234",
            "sixty seven thousand",
            TokenKind.NUMERIC,
            start=0.5,
            end=1.4,
        ),
        tok("c0_w1", "printed", "printed", start=1.5, end=2.0),
    ]


class AstContractTests(unittest.TestCase):
    def test_token_separates_display_and_spoken(self):
        t = tok("n1", "$67,234", "sixty seven thousand", TokenKind.NUMERIC)
        self.assertEqual(t.display_text, "$67,234")
        self.assertEqual(t.spoken_text, "sixty seven thousand")
        self.assertTrue(t.requires_timestamp)

    def test_shorts_are_chunk_flags_not_markers(self):
        c = chunk("ch1", 0, aligned_price_tokens(), is_short=True, short_group_id="hook_a")
        self.assertTrue(c.is_short)
        self.assertEqual(c.short_group_id, "hook_a")
        self.assertNotIn("<<<", c.spoken_script())

    def test_is_short_without_group_is_rejected(self):
        with self.assertRaises(ValueError):
            chunk("ch1", 0, aligned_price_tokens(), is_short=True)

    def test_short_group_id_implies_is_short(self):
        c = chunk("ch1", 0, aligned_price_tokens(), short_group_id="hook_a")
        self.assertTrue(c.is_short)

    def test_schema_roundtrip(self):
        ast = VideoAST(
            script_id="s1",
            chunks=[chunk("ch0", 0, aligned_price_tokens(), short_group_id="hook_a")],
        )
        raw = ast.model_dump() if hasattr(ast, "model_dump") else ast.dict()
        restored = VideoAST.model_validate(raw) if hasattr(VideoAST, "model_validate") else VideoAST.parse_obj(raw)
        self.assertEqual(restored.chunks[0].tokens[1].display_text, "$67,234")
        self.assertEqual(list(restored.short_groups().keys()), ["hook_a"])


class RemoteAssetTests(unittest.TestCase):
    def test_cloudinary_and_supabase_urls_are_remote(self):
        self.assertTrue(
            is_remote_asset("https://res.cloudinary.com/dbvlzpo1u/image/upload/v1/frame.jpg")
        )
        self.assertTrue(
            is_remote_asset(
                "https://qqmhigywmiditkrfypii.supabase.co/storage/v1/object/public/b_roll_library/s1/ch_00.jpg"
            )
        )
        self.assertTrue(is_remote_asset("supabase://b_roll_library/s1/ch_00.jpg"))
        self.assertFalse(is_remote_asset("bg.png"))

    def test_parse_supabase_public_and_scheme(self):
        self.assertEqual(
            parse_supabase_ref("supabase://b_roll_library/s1/ch_00.jpg"),
            ("b_roll_library", "s1/ch_00.jpg"),
        )
        self.assertEqual(
            parse_supabase_ref(
                "https://qqmhigywmiditkrfypii.supabase.co/storage/v1/object/public/b_roll_library/s1/ch_00.jpg"
            ),
            ("b_roll_library", "s1/ch_00.jpg"),
        )


class AlignerTests(unittest.TestCase):
    def test_maps_whisper_words_onto_token_id(self):
        c = chunk(
            "ch0",
            0,
            [
                tok("c0_w0", "Bitcoin", "Bitcoin"),
                tok("c0_n0", "$67,234", "sixty seven thousand", TokenKind.NUMERIC),
            ],
            overlays=[
                OverlayCue(
                    overlay_id="price",
                    kind=OverlayKind.PRICE_CARD,
                    token_id="c0_n0",
                    payload={"ticker": "BTC", "price": "$67,234", "delta": "+2.1%"},
                )
            ],
        )
        words = [
            {"word": "Bitcoin", "start": 0.10, "end": 0.40, "score": 0.99},
            {"word": "sixty", "start": 0.50, "end": 0.70, "score": 0.98},
            {"word": "seven", "start": 0.70, "end": 0.90, "score": 0.97},
            {"word": "thousand", "start": 0.90, "end": 1.30, "score": 0.96},
        ]
        aligned = align_chunk(c, word_segments=words)
        numeric = aligned.token_by_id("c0_n0")
        self.assertAlmostEqual(numeric.start, 0.50)
        self.assertAlmostEqual(numeric.end, 1.30)
        overlay = aligned.visual.overlays[0]
        self.assertAlmostEqual(overlay.start, 0.50)
        self.assertGreater(overlay.end, overlay.start)

    def test_spoken_units_expand_numeric_phrase(self):
        units = expand_spoken_units(
            [tok("n1", "$67,234", "sixty seven thousand", TokenKind.NUMERIC)]
        )
        self.assertEqual([u[0] for u in units], ["n1", "n1", "n1"])


class QaGateTests(unittest.TestCase):
    def test_passes_clean_timeline(self):
        ast = VideoAST(
            script_id="s1",
            chunks=[
                chunk(
                    "ch0",
                    0,
                    aligned_price_tokens(),
                    short_group_id="hook_a",
                    duration=8.0,
                    overlays=[
                        OverlayCue(
                            overlay_id="price",
                            kind=OverlayKind.PRICE_CARD,
                            token_id="c0_n0",
                            start=0.5,
                            end=2.9,
                            payload={"price": "$67,234"},
                        )
                    ],
                )
            ],
        )
        TimelineQAGate().validate(ast)

    def test_fails_start_after_end(self):
        tokens = aligned_price_tokens()
        tokens[0].start, tokens[0].end = 1.5, 0.2
        ast = VideoAST(script_id="s1", chunks=[chunk("ch0", 0, tokens)])
        with self.assertRaises(TimelineQAError) as ctx:
            TimelineQAGate().validate(ast)
        self.assertTrue(any("start" in f and "end" in f for f in ctx.exception.failures))

    def test_fails_numeric_without_timestamps(self):
        ast = VideoAST(
            script_id="s1",
            chunks=[
                chunk(
                    "ch0",
                    0,
                    [tok("n1", "$1", "one", TokenKind.NUMERIC), tok("w1", "hit", "hit", start=0, end=0.3)],
                )
            ],
        )
        with self.assertRaises(TimelineQAError) as ctx:
            TimelineQAGate().validate(ast)
        self.assertTrue(any("numeric" in f for f in ctx.exception.failures))

    def test_fails_overlaps(self):
        ast = VideoAST(
            script_id="s1",
            chunks=[
                chunk(
                    "ch0",
                    0,
                    [
                        tok("a", "one", "one", start=0.0, end=1.0),
                        tok("b", "two", "two", start=0.5, end=1.2),
                    ],
                )
            ],
        )
        with self.assertRaises(TimelineQAError) as ctx:
            TimelineQAGate().validate(ast)
        self.assertTrue(any("overlaps" in f for f in ctx.exception.failures))

    def test_fails_noncontiguous_short_group(self):
        ast = VideoAST(
            script_id="s1",
            chunks=[
                chunk("ch0", 0, aligned_price_tokens(), short_group_id="hook_a", duration=5),
                chunk("ch1", 1, aligned_price_tokens(), duration=5),
                chunk("ch2", 2, aligned_price_tokens(), short_group_id="hook_a", duration=5),
            ],
        )
        with self.assertRaises(TimelineQAError) as ctx:
            TimelineQAGate().validate(ast)
        self.assertTrue(any("non-contiguous" in f for f in ctx.exception.failures))


class FfmpegBuilderTests(unittest.TestCase):
    def test_chunk_filter_uses_between_enable(self):
        c = chunk(
            "ch0",
            0,
            aligned_price_tokens(),
            overlays=[
                OverlayCue(
                    overlay_id="price",
                    kind=OverlayKind.PRICE_CARD,
                    token_id="c0_n0",
                    start=0.50,
                    end=2.90,
                    payload={"price": "$67,234"},
                ),
                OverlayCue(
                    overlay_id="label",
                    kind=OverlayKind.DRAWTEXT,
                    start=0.50,
                    end=2.90,
                    drawtext="BTC",
                ),
            ],
        )
        ast = VideoAST(script_id="s1", chunks=[c])
        args = build_chunk_ffmpeg_args(
            c,
            ast.render,
            overlay_pngs=[Path("price.png")],
            output="ch0.mp4",
            duration=8.0,
        )
        joined = " ".join(args)
        self.assertIn("enable='between(t,0.500,2.900)'", joined)
        self.assertIn("drawtext=text='BTC'", joined)
        self.assertIn("-filter_complex", args)
        self.assertNotIn("moviepy", joined.lower())

    def test_concat_copy_uses_demuxer(self):
        args = concat_copy(["a.mp4", "b.mp4"], "master.mp4")
        self.assertIn("concat", args)
        self.assertIn("-c", args)
        self.assertIn("copy", args)
        self.assertNotIn("libx264", args)

    def test_shorts_reencode_when_vertical(self):
        args = concat_reencode(["a.mp4"], "short.mp4", width=1080, height=1920, fps=30)
        self.assertIn("-c:v", args)
        self.assertIn("libx264", args)
        self.assertIn("1080:1920", " ".join(args))

    def test_concat_list_escaping(self):
        dest = Path("master.concat.txt")
        # write next to cwd; test only content shape via tmp
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "list.txt"
            write_concat_list([str(Path(tmp) / "a.mp4")], path)
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("ffconcat version 1.0"))
            self.assertIn("file '", text)

    def test_short_group_selects_only_flagged_chunks(self):
        ast = VideoAST(
            script_id="s1",
            chunks=[
                chunk("ch0", 0, aligned_price_tokens(), short_group_id="hook_a", rendered_path="ch0.mp4"),
                chunk("ch1", 1, aligned_price_tokens(), rendered_path="ch1.mp4"),
                chunk("ch2", 2, aligned_price_tokens(), short_group_id="hook_a", rendered_path="ch2.mp4"),
            ],
        )
        # non-contiguous group would fail QA; this test only checks grouping
        groups = ast.short_groups()
        self.assertEqual([c.chunk_id for c in groups["hook_a"]], ["ch0", "ch2"])


class PipelineDryRunTests(unittest.TestCase):
    def test_compile_dry_run_without_ffmpeg(self):
        ast = VideoAST(
            script_id="s1",
            chunks=[
                chunk(
                    "ch0",
                    0,
                    aligned_price_tokens(),
                    short_group_id="hook_a",
                    duration=8.0,
                    overlays=[
                        OverlayCue(
                            overlay_id="price",
                            kind=OverlayKind.PRICE_CARD,
                            token_id="c0_n0",
                            start=0.5,
                            end=2.9,
                            payload={"ticker": "BTC", "price": "$67,234"},
                        )
                    ],
                )
            ],
        )
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            result = compile_video(ast, tmp, dry_run=True, skip_align=True)
            self.assertTrue(result.master_path.endswith("master.mp4"))
            self.assertIn("hook_a", result.shorts)


class WorkerQueueTests(unittest.TestCase):
    def test_run_once_marks_completed(self):
        ast = VideoAST(
            script_id="s1",
            chunks=[chunk("ch0", 0, aligned_price_tokens(), duration=8.0, short_group_id="hook_a")],
        )
        payload = ast.model_dump() if hasattr(ast, "model_dump") else ast.dict()
        client = MagicMock()
        client.rpc.return_value.execute.return_value.data = [{"id": "job-1", "ast": payload}]
        client.table.return_value.update.return_value.eq.return_value.execute.return_value = None

        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            job_id = run_once(client=client, work_dir=tmp, dry_run=True)
        self.assertEqual(job_id, "job-1")
        update = client.table.return_value.update.call_args[0][0]
        self.assertEqual(update["status"], TERMINAL_OK)
        self.assertEqual(update["output"]["orchestrator"], "make.com")

    def test_make_payload_exposes_urls_for_webhook(self):
        payload = make_orchestrator_payload(
            job_id="job-1",
            script_id="s1",
            status=TERMINAL_OK,
            master_url="https://example.supabase.co/storage/v1/object/public/final-videos/s1/job-1/master.mp4",
            shorts_urls={"hook_a": "https://example.supabase.co/storage/v1/object/public/shorts-assets/s1/job-1/hook_a.mp4"},
        )
        self.assertEqual(payload["orchestrator"], "make.com")
        self.assertIn("final-videos", payload["master_url"])
        self.assertIn("hook_a", payload["shorts"])

    def test_qa_failure_marks_failed(self):
        ast = VideoAST(
            script_id="s1",
            chunks=[chunk("ch0", 0, [tok("n1", "$1", "one", TokenKind.NUMERIC)], duration=8.0)],
        )
        payload = ast.model_dump() if hasattr(ast, "model_dump") else ast.dict()
        client = MagicMock()
        client.rpc.return_value.execute.return_value.data = [{"id": "job-2", "ast": payload}]
        client.table.return_value.update.return_value.eq.return_value.execute.return_value = None

        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            job_id = run_once(client=client, work_dir=tmp, dry_run=True)
        self.assertEqual(job_id, "job-2")
        update = client.table.return_value.update.call_args[0][0]
        self.assertEqual(update["status"], TERMINAL_FAIL)
        self.assertIn("qa_failures", update["output"])


if __name__ == "__main__":
    unittest.main()
