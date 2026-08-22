"""Unit tests for audio_aligner — no Whisper, no ffmpeg, no GPU."""

import os
import unittest

os.environ.setdefault("SUPABASE_URL", "http://localhost:54321")
os.environ.setdefault("SUPABASE_PUBLISHABLE_KEY", "test-key")
os.environ.setdefault("OPENAI_API_KEY", "test-key")
os.environ.setdefault("RAPIDAPI_KEY", "test-key")

from audio_aligner import (
    PHONETIC_END,
    PHONETIC_START,
    ChunkInput,
    align_audio,
    align_episode,
    build_ffmpeg_trim_cmd,
    collapse_spelled_acronyms,
    prepare_tts_text,
    sync_visuals_to_audio,
    tokenize_source,
    words_from_dicts,
)


def stamp(word: str, start: float, end: float, probability: float = 1.0):
    return {
        "word": word,
        "start": start,
        "end": end,
        "probability": probability,
    }


SCRIPT = (
    "Welcome back. <<<SHORTS START>>> Bitcoin just flipped the script. "
    "B T C led the bid. <<<SHORTS END>>> That is the setup for next week."
)


def whisper_for_script():
    """Spoken words only — TTS has already stripped the markers."""
    return [
        stamp("Welcome", 0.00, 0.40),
        stamp("back", 0.40, 0.70),
        stamp("Bitcoin", 12.50, 13.10),
        stamp("just", 13.10, 13.35),
        stamp("flipped", 13.35, 13.80),
        stamp("the", 13.80, 13.95),
        stamp("script", 13.95, 14.40),
        stamp("B", 15.00, 15.12),
        stamp("T", 15.12, 15.22),
        stamp("C", 15.22, 15.40),
        stamp("led", 15.40, 15.65),
        stamp("the", 15.65, 15.80),
        stamp("bid", 15.80, 16.10),
        stamp("That", 45.20, 45.45),
        stamp("is", 45.45, 45.55),
        stamp("the", 45.55, 45.70),
        stamp("setup", 45.70, 46.10),
        stamp("for", 46.10, 46.25),
        stamp("next", 46.25, 46.50),
        stamp("week", 46.50, 46.90),
    ]


class TtsPreprocessTests(unittest.TestCase):
    def test_strip_matches_make_mapper(self):
        out = prepare_tts_text(SCRIPT, mode="strip")
        self.assertNotIn("SHORTS", out)
        self.assertNotIn("<<<", out)
        self.assertIn("Bitcoin just flipped", out)
        self.assertIn("B T C led the bid", out)

    def test_phonetic_injects_nonce_words(self):
        out = prepare_tts_text(SCRIPT, mode="phonetic")
        self.assertIn(PHONETIC_START, out)
        self.assertIn(PHONETIC_END, out)
        self.assertNotIn("<<<", out)

    def test_ssml_break_stripped(self):
        text = 'Hold. <break time="1.5s" /> The print hits.'
        self.assertNotIn("break", prepare_tts_text(text, mode="strip").lower())
        self.assertIn("...", prepare_tts_text(text, mode="phonetic"))

    def test_make_com_lowercase_short_variant(self):
        text = "Hook. <<<short start>>> Body. <<<short end>>> Outro."
        tokens = tokenize_source(text)
        kinds = [t.marker_name for t in tokens if t.kind == "marker"]
        self.assertEqual(kinds, ["SHORTS_START", "SHORTS_END"])


class CollapseTests(unittest.TestCase):
    def test_spelled_ticker_collapses_to_btc(self):
        words = words_from_dicts(
            [stamp("B", 15.00, 15.12), stamp("T", 15.12, 15.22), stamp("C", 15.22, 15.40)]
        )
        collapsed = collapse_spelled_acronyms(words)
        self.assertEqual(len(collapsed), 1)
        self.assertEqual(collapsed[0].word, "BTC")
        self.assertAlmostEqual(collapsed[0].start, 15.00)
        self.assertAlmostEqual(collapsed[0].end, 15.40)

    def test_article_a_is_not_swallowed(self):
        words = words_from_dicts(
            [stamp("a", 1.0, 1.1), stamp("bid", 1.1, 1.4)]
        )
        collapsed = collapse_spelled_acronyms(words)
        self.assertEqual([w.word for w in collapsed], ["a", "bid"])


class AlignmentPipelineTests(unittest.TestCase):
    def test_shorts_window_from_neighbor_words(self):
        payload = align_audio(SCRIPT, whisper_words=whisper_for_script(), overlay_words=["BTC", "Bitcoin"])
        data = payload.to_dict()
        self.assertEqual(len(data["shorts_cuts"]), 1)
        cut = data["shorts_cuts"][0]
        self.assertAlmostEqual(cut["start_time"], 12.50, places=2)
        self.assertAlmostEqual(cut["end_time"], 16.10, places=2)
        self.assertGreater(data["full_audio_duration_seconds"], 16.0)

    def test_btc_overlay_from_spelled_letters(self):
        payload = align_audio(SCRIPT, whisper_words=whisper_for_script(), overlay_words=["BTC"])
        btc = [t for t in payload.to_dict()["overlay_triggers"] if t["word"] == "BTC"]
        times = [round(t["trigger_time"], 2) for t in btc]
        # "Bitcoin" is an alias of BTC, then the spelled "B T C" ticker.
        self.assertIn(12.5, times)
        self.assertIn(15.0, times)

    def test_bitcoin_overlay(self):
        payload = align_audio(SCRIPT, whisper_words=whisper_for_script(), overlay_words=["Bitcoin"])
        hits = payload.to_dict()["overlay_triggers"]
        self.assertTrue(any(t["word"] == "Bitcoin" for t in hits))
        self.assertAlmostEqual(hits[0]["trigger_time"], 12.50, places=2)

    def test_misheard_bit_coin_still_triggers(self):
        words = [
            stamp("Welcome", 0.0, 0.3),
            stamp("bit", 2.0, 2.2),
            stamp("coin", 2.2, 2.5),
            stamp("rallied", 2.5, 3.0),
        ]
        src = "Welcome. Bitcoin rallied."
        payload = align_audio(src, whisper_words=words, overlay_words=["Bitcoin"])
        hits = payload.to_dict()["overlay_triggers"]
        self.assertTrue(hits)
        self.assertAlmostEqual(hits[0]["trigger_time"], 2.0, places=2)

    def test_whisper_hallucination_does_not_break_cuts(self):
        words = whisper_for_script()
        words.insert(3, stamp("um", 12.20, 12.35))
        words.insert(4, stamp("you know", 12.35, 12.48))
        payload = align_audio(SCRIPT, whisper_words=words, overlay_words=["BTC"])
        cut = payload.to_dict()["shorts_cuts"][0]
        self.assertAlmostEqual(cut["start_time"], 12.50, places=2)

    def test_misheard_boundary_word_uses_fuzzy_match(self):
        words = whisper_for_script()
        # Whisper hears "Bitcon" instead of "Bitcoin"
        words[2] = stamp("Bitcon", 12.50, 13.10)
        payload = align_audio(SCRIPT, whisper_words=words)
        cut = payload.to_dict()["shorts_cuts"][0]
        self.assertAlmostEqual(cut["start_time"], 12.50, places=2)

    def test_missing_end_marker_warns(self):
        src = "Intro. <<<SHORTS START>>> Bitcoin dumped."
        words = [stamp("Intro", 0.0, 0.4), stamp("Bitcoin", 1.0, 1.5), stamp("dumped", 1.5, 2.0)]
        payload = align_audio(src, whisper_words=words)
        self.assertEqual(payload.shorts_cuts, [])
        self.assertTrue(any("END" in w or "unpaired" in w.lower() or "Unbalanced" in w for w in payload.warnings))

    def test_inverted_window_is_dropped(self):
        # START neighbor (late) vs END neighbor (early) after a crossed alignment.
        src = "Alpha <<<SHORTS START>>> Bravo Charlie <<<SHORTS END>>> Delta"
        words = [
            stamp("Alpha", 0.0, 0.4),
            stamp("Bravo", 8.0, 8.4),
            stamp("Charlie", 1.0, 1.4),
            stamp("Delta", 9.0, 9.4),
        ]
        payload = align_audio(src, whisper_words=words)
        self.assertEqual(payload.shorts_cuts, [])
        self.assertTrue(any("inverted" in w.lower() for w in payload.warnings))

    def test_phonetic_anchors_recover_cuts(self):
        src = "Intro <<<SHORTS START>>> body <<<SHORTS END>>> outro"
        words = [
            stamp("Intro", 0.0, 0.4),
            stamp(PHONETIC_START, 1.0, 1.3),
            stamp("body", 1.4, 1.8),
            stamp(PHONETIC_END, 3.0, 3.3),
            stamp("outro", 3.4, 3.8),
        ]
        payload = align_audio(src, whisper_words=words, tts_mode="phonetic")
        self.assertEqual(len(payload.shorts_cuts), 1)
        cut = payload.to_dict()["shorts_cuts"][0]
        self.assertGreaterEqual(cut["start_time"], 1.3)
        self.assertLessEqual(cut["end_time"], 3.0)

    def test_ssml_is_not_aligned_as_speech(self):
        src = 'Hello <break time="1.5s" /> world'
        words = [stamp("Hello", 0.0, 0.4), stamp("world", 2.0, 2.4)]
        tokens = tokenize_source(src)
        self.assertEqual([t.kind for t in tokens], ["spoken", "ssml", "spoken"])
        payload = align_audio(src, whisper_words=words)
        self.assertEqual(payload.warnings, [])

    def test_schema_keys(self):
        payload = align_audio(SCRIPT, whisper_words=whisper_for_script())
        data = payload.to_dict()
        self.assertEqual(
            set(data.keys()),
            {"full_audio_duration_seconds", "shorts_cuts", "overlay_triggers"},
        )

    def test_episode_offsets_second_chunk(self):
        chunk_a = ChunkInput(
            source_text="Hello <<<SHORTS START>>> Bitcoin <<<SHORTS END>>>",
            whisper_words=[
                stamp("Hello", 0.0, 0.5),
                stamp("Bitcoin", 1.0, 1.5),
            ],
        )
        chunk_b = ChunkInput(
            source_text="Next <<<SHORTS START>>> Ethereum <<<SHORTS END>>>",
            whisper_words=[
                stamp("Next", 0.0, 0.4),
                stamp("Ethereum", 2.0, 2.6),
            ],
        )
        payload = align_episode([chunk_a, chunk_b], overlay_words=["Bitcoin", "ETH"])
        data = payload.to_dict()
        self.assertEqual(len(data["shorts_cuts"]), 2)
        # chunk_b duration starts after chunk_a (~1.5s)
        self.assertGreater(data["shorts_cuts"][1]["start_time"], 1.4)
        self.assertAlmostEqual(data["full_audio_duration_seconds"], 1.5 + 2.6, places=2)


class FfmpegSkeletonTests(unittest.TestCase):
    def test_copy_command_uses_c_copy_and_duration(self):
        cmd = build_ffmpeg_trim_cmd("bg.mp4", "short.mp4", 12.50, 45.20, mode="copy")
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("-c", cmd)
        self.assertIn("copy", cmd)
        self.assertIn("-ss", cmd)
        self.assertIn("12.500", cmd)
        self.assertIn("-t", cmd)

    def test_accurate_command_reencodes(self):
        cmd = build_ffmpeg_trim_cmd("bg.mp4", "short.mp4", 12.50, 45.20, mode="accurate")
        self.assertIn("-c:v", cmd)
        self.assertIn("libx264", cmd)
        self.assertIn("-c:a", cmd)

    def test_sync_visuals_dry_run_does_not_need_ffmpeg(self):
        payload = {
            "full_audio_duration_seconds": 65.4,
            "shorts_cuts": [{"start_time": 12.50, "end_time": 45.20}],
            "overlay_triggers": [{"word": "BTC", "trigger_time": 15.30}],
        }
        plan = sync_visuals_to_audio(payload, "bg.mp4", dry_run=True)
        self.assertTrue(plan["dry_run"])
        self.assertEqual(len(plan["ffmpeg_commands"]), 1)
        self.assertEqual(plan["overlay_cues"][0]["word"], "BTC")
        self.assertAlmostEqual(plan["overlay_cues"][0]["appear_at"], 15.30)
        self.assertIn("-c", plan["ffmpeg_commands"][0])


if __name__ == "__main__":
    unittest.main()
