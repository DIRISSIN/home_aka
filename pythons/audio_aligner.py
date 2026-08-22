"""
Word-level audio alignment for the AutoTube video engine.

LLMs invent clocks. This module never asks a model for timestamps.
It transcribes the real TTS file (Whisper / stable-ts) and force-aligns
those word stamps onto the original script, including hidden production
markers that OpenAI TTS cannot pronounce (<<<SHORTS START>>>, SSML breaks).

Make.com currently strips markers before tts-1-hd:
  replace(source; "<<<SHORTS START>>>"; "")
so the default path is strip-and-align: recover cut points from the words
immediately after START and immediately before END.

Optional phonetic mode injects rare spoken anchors for a second-pass detect.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------

# Rare, TTS-pronounceable tokens. Unlikely in a financial script.
# Used only when prepare_tts_text(..., mode="phonetic").
PHONETIC_START = "Zynkora"
PHONETIC_END = "Vexlora"

SHORTS_START = "SHORTS_START"
SHORTS_END = "SHORTS_END"

# Scriptwriter + Make.com regex variants: SHORTS/SHORT, any case, extra spaces.
MARKER_RE = re.compile(r"<<<\s*SHORTS?\s+(START|END)\s*>>>", re.IGNORECASE)
BREAK_RE = re.compile(r"<break\b[^>]*/>", re.IGNORECASE)
WORD_RE = re.compile(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?|[^\sA-Za-z0-9]+", re.UNICODE)

# 1-letter English words that must not be swallowed into spelled tickers.
_SINGLE_LETTER_FUNCTION_WORDS = frozenset({"a", "i"})

# Canonical overlay label -> spoken aliases (script uses "B T C" for TTS).
DEFAULT_OVERLAY_ALIASES: Dict[str, Tuple[str, ...]] = {
    "BTC": ("btc", "bitcoin", "bitcoins"),
    "ETH": ("eth", "ethereum"),
    "SOL": ("sol", "solana"),
    "ETF": ("etf", "etfs"),
    "FED": ("fed", "fomc"),
    "SEC": ("sec",),
    "USDT": ("usdt", "tether"),
    "USDC": ("usdc"),
}

TtsMode = Literal["strip", "phonetic"]
TrimMode = Literal["copy", "accurate"]


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------

@dataclass
class WordStamp:
    word: str
    start: float
    end: float
    probability: float = 1.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "word": self.word,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "probability": round(self.probability, 3),
        }


@dataclass
class SourceToken:
    kind: Literal["spoken", "marker", "ssml"]
    raw: str
    normalized: str
    marker_name: Optional[str] = None


@dataclass
class ShortsCut:
    start_time: float
    end_time: float
    confidence: float = 1.0
    start_method: str = "neighbor"
    end_method: str = "neighbor"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start_time": round(self.start_time, 2),
            "end_time": round(self.end_time, 2),
        }


@dataclass
class OverlayTrigger:
    word: str
    trigger_time: float
    matched_span: str = ""
    method: str = "aligned"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "word": self.word,
            "trigger_time": round(self.trigger_time, 2),
        }


@dataclass
class AlignmentPayload:
    full_audio_duration_seconds: float
    shorts_cuts: List[ShortsCut] = field(default_factory=list)
    overlay_triggers: List[OverlayTrigger] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    words: List[WordStamp] = field(default_factory=list)
    tts_text: str = ""

    def to_dict(self, *, include_debug: bool = False) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "full_audio_duration_seconds": round(self.full_audio_duration_seconds, 2),
            "shorts_cuts": [c.to_dict() for c in self.shorts_cuts],
            "overlay_triggers": [t.to_dict() for t in self.overlay_triggers],
        }
        if include_debug:
            data["warnings"] = list(self.warnings)
            data["tts_text"] = self.tts_text
            data["words"] = [w.to_dict() for w in self.words]
        return data

    def to_json(self, *, include_debug: bool = False, indent: int = 2) -> str:
        return json.dumps(self.to_dict(include_debug=include_debug), ensure_ascii=False, indent=indent)


@dataclass
class ChunkInput:
    source_text: str
    audio_path: Optional[str] = None
    whisper_words: Optional[Sequence[Dict[str, Any]]] = None


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------

def normalize_word(token: str) -> str:
    """Lowercase, strip punctuation/combining marks. 'B.T.C.' -> 'btc'."""
    if not token:
        return ""
    decomposed = unicodedata.normalize("NFKD", token)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", stripped.lower())


def token_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    # Stem: "bitcoins" / "bitcoin". Reject generic suffixes ("coin" / "bitcoin").
    if len(shorter) >= 4 and longer.startswith(shorter):
        return 0.92
    ratio = SequenceMatcher(None, a, b).ratio()
    if len(shorter) / max(len(longer), 1) < 0.6 and not longer.startswith(shorter):
        return min(ratio, 0.55)
    return ratio


# ---------------------------------------------------------------------------
# TTS preprocessing
# ---------------------------------------------------------------------------

def prepare_tts_text(source_text: str, mode: TtsMode = "strip") -> str:
    """
    Text actually sent to OpenAI TTS.

    strip     — drop markers and SSML (matches current Make.com mapper).
    phonetic  — replace markers with Zynkora / Vexlora so Whisper can hear them.
                SSML breaks become a spoken ellipsis pause.
    """
    text = source_text or ""
    text = BREAK_RE.sub(" ... " if mode == "phonetic" else " ", text)

    def _sub(match: re.Match[str]) -> str:
        kind = match.group(1).upper()
        if mode == "phonetic":
            return f" {PHONETIC_START} " if kind == "START" else f" {PHONETIC_END} "
        return " "

    text = MARKER_RE.sub(_sub, text)
    return re.sub(r"\s+", " ", text).strip()


def tokenize_source(source_text: str) -> List[SourceToken]:
    """Keep markers/SSML as first-class tokens; split the rest into words."""
    tokens: List[SourceToken] = []
    i = 0
    text = source_text or ""
    scanner = re.compile(f"({MARKER_RE.pattern})|({BREAK_RE.pattern})", re.IGNORECASE)

    for match in scanner.finditer(text):
        if match.start() > i:
            tokens.extend(_spoken_tokens(text[i : match.start()]))
        raw = match.group(0)
        if MARKER_RE.fullmatch(raw.strip()) or MARKER_RE.match(raw):
            kind = MARKER_RE.search(raw)
            name = SHORTS_START if kind and kind.group(1).upper() == "START" else SHORTS_END
            tokens.append(SourceToken("marker", raw, name.lower(), name))
        else:
            tokens.append(SourceToken("ssml", raw, "break", None))
        i = match.end()

    if i < len(text):
        tokens.extend(_spoken_tokens(text[i:]))
    return collapse_source_acronyms(tokens)


def collapse_source_acronyms(tokens: Sequence[SourceToken]) -> List[SourceToken]:
    """Mirror Whisper collapse: 'B' 'T' 'C' in the script becomes one BTC token."""
    out: List[SourceToken] = []
    seq = list(tokens)
    i = 0
    while i < len(seq):
        tok = seq[i]
        if (
            tok.kind == "spoken"
            and len(tok.normalized) == 1
            and tok.normalized.isalpha()
            and tok.normalized not in _SINGLE_LETTER_FUNCTION_WORDS
        ):
            run = [tok]
            j = i + 1
            while j < len(seq) and len(run) < 5:
                nxt = seq[j]
                if (
                    nxt.kind == "spoken"
                    and len(nxt.normalized) == 1
                    and nxt.normalized.isalpha()
                    and nxt.normalized not in _SINGLE_LETTER_FUNCTION_WORDS
                ):
                    run.append(nxt)
                    j += 1
                else:
                    break
            if len(run) >= 2:
                joined = "".join(t.normalized for t in run)
                out.append(SourceToken("spoken", joined.upper(), joined))
                i = j
                continue
        out.append(tok)
        i += 1
    return out


def _spoken_tokens(fragment: str) -> List[SourceToken]:
    out: List[SourceToken] = []
    for raw in WORD_RE.findall(fragment):
        norm = normalize_word(raw)
        if not norm:
            continue
        out.append(SourceToken("spoken", raw, norm))
    return out


# ---------------------------------------------------------------------------
# Whisper extraction
# ---------------------------------------------------------------------------

def extract_word_timestamps(
    audio_path: str,
    source_text: Optional[str] = None,
    *,
    model_name: Optional[str] = None,
    language: Optional[str] = None,
) -> List[WordStamp]:
    """
    Word-level stamps from the real audio file.

    Preference order (all local, no timestamp LLM):
      1. stable-ts  model.align(audio, transcript)  — true forced alignment
      2. stable-ts  transcribe with word timestamps
      3. openai-whisper word_timestamps=True
      4. faster-whisper word_timestamps=True
    """
    audio_path = str(audio_path)
    if not os.path.isfile(audio_path):
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    model_name = model_name or os.getenv("WHISPER_MODEL", "base")
    spoken = prepare_tts_text(source_text or "", mode="strip") or None

    stamps = _try_stable_ts(audio_path, spoken, model_name, language)
    if stamps is not None:
        return stamps
    stamps = _try_openai_whisper(audio_path, spoken, model_name, language)
    if stamps is not None:
        return stamps
    stamps = _try_faster_whisper(audio_path, spoken, model_name, language)
    if stamps is not None:
        return stamps

    raise RuntimeError(
        "No local STT backend found. Install one of: stable-ts, openai-whisper, "
        "faster-whisper. Or pass whisper_words= to align_audio() in tests."
    )


def words_from_dicts(raw: Sequence[Dict[str, Any]]) -> List[WordStamp]:
    words: List[WordStamp] = []
    for item in raw:
        token = str(item.get("word") or item.get("text") or "").strip()
        if not token:
            continue
        words.append(
            WordStamp(
                word=token,
                start=float(item.get("start") or 0.0),
                end=float(item.get("end") or item.get("start") or 0.0),
                probability=float(item.get("probability") or item.get("confidence") or 1.0),
            )
        )
    return words


def collapse_spelled_acronyms(words: Sequence[WordStamp]) -> List[WordStamp]:
    """
    TTS scripts spell tickers as 'B T C'. Whisper emits three 1-char words.
    Collapse runs of 2-5 single letters (skipping leading 'a'/'i') into one stamp.
    """
    collapsed: List[WordStamp] = []
    i = 0
    seq = list(words)
    while i < len(seq):
        norm = normalize_word(seq[i].word)
        if len(norm) == 1 and norm.isalpha() and norm not in _SINGLE_LETTER_FUNCTION_WORDS:
            run = [seq[i]]
            j = i + 1
            while j < len(seq) and len(run) < 5:
                nxt = normalize_word(seq[j].word)
                if len(nxt) == 1 and nxt.isalpha() and nxt not in _SINGLE_LETTER_FUNCTION_WORDS:
                    run.append(seq[j])
                    j += 1
                else:
                    break
            if len(run) >= 2:
                joined = "".join(normalize_word(w.word) for w in run).upper()
                collapsed.append(
                    WordStamp(
                        word=joined,
                        start=run[0].start,
                        end=run[-1].end,
                        probability=min(w.probability for w in run),
                    )
                )
                i = j
                continue
        collapsed.append(seq[i])
        i += 1
    return collapsed


def _try_stable_ts(
    audio_path: str,
    spoken: Optional[str],
    model_name: str,
    language: Optional[str],
) -> Optional[List[WordStamp]]:
    try:
        import stable_whisper  # type: ignore
    except ImportError:
        return None

    model = stable_whisper.load_model(model_name)
    kwargs: Dict[str, Any] = {"word_timestamps": True}
    if language:
        kwargs["language"] = language
    if spoken:
        result = model.align(audio_path, spoken, language=language, original_split=True)
    else:
        result = model.transcribe(audio_path, **kwargs)
    return _words_from_stable_result(result)


def _try_openai_whisper(
    audio_path: str,
    spoken: Optional[str],
    model_name: str,
    language: Optional[str],
) -> Optional[List[WordStamp]]:
    try:
        import whisper  # type: ignore
    except ImportError:
        return None

    model = whisper.load_model(model_name)
    kwargs: Dict[str, Any] = {"word_timestamps": True, "verbose": False}
    if language:
        kwargs["language"] = language
    if spoken:
        kwargs["initial_prompt"] = spoken[:220]
    result = model.transcribe(audio_path, **kwargs)
    words: List[WordStamp] = []
    for seg in result.get("segments") or []:
        for w in seg.get("words") or []:
            token = str(w.get("word") or "").strip()
            if not token:
                continue
            words.append(
                WordStamp(
                    word=token,
                    start=float(w.get("start") or 0.0),
                    end=float(w.get("end") or 0.0),
                    probability=float(w.get("probability") or 1.0),
                )
            )
    return words


def _try_faster_whisper(
    audio_path: str,
    spoken: Optional[str],
    model_name: str,
    language: Optional[str],
) -> Optional[List[WordStamp]]:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError:
        return None

    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _info = model.transcribe(
        audio_path,
        word_timestamps=True,
        language=language,
        initial_prompt=(spoken[:220] if spoken else None),
    )
    words: List[WordStamp] = []
    for seg in segments:
        for w in seg.words or []:
            token = str(w.word or "").strip()
            if not token:
                continue
            words.append(
                WordStamp(
                    word=token,
                    start=float(w.start or 0.0),
                    end=float(w.end or 0.0),
                    probability=float(getattr(w, "probability", 1.0) or 1.0),
                )
            )
    return words


def _words_from_stable_result(result: Any) -> List[WordStamp]:
    words: List[WordStamp] = []
    segs = getattr(result, "segments", None)
    if segs is None and isinstance(result, dict):
        segs = result.get("segments") or []
    for seg in segs or []:
        raw_words = getattr(seg, "words", None)
        if raw_words is None and isinstance(seg, dict):
            raw_words = seg.get("words") or []
        for w in raw_words or []:
            if isinstance(w, dict):
                token = str(w.get("word") or w.get("text") or "").strip()
                start, end = float(w.get("start") or 0), float(w.get("end") or 0)
                prob = float(w.get("probability") or 1)
            else:
                token = str(getattr(w, "word", "") or getattr(w, "text", "")).strip()
                start = float(getattr(w, "start", 0) or 0)
                end = float(getattr(w, "end", 0) or 0)
                prob = float(getattr(w, "probability", 1) or 1)
            if token:
                words.append(WordStamp(token, start, end, prob))
    return words


# ---------------------------------------------------------------------------
# Forced alignment (source tokens <-> whisper words)
# ---------------------------------------------------------------------------

def force_align(
    source_tokens: Sequence[SourceToken],
    whisper_words: Sequence[WordStamp],
    *,
    match_threshold: float = 0.72,
) -> List[Optional[int]]:
    """
    Needleman–Wunsch mapping: source spoken index -> whisper index (or None).

    Extra Whisper words (hallucinations) become gaps on the source side.
    Missed source words (mumbled TTS) become None so markers still snap to
    the nearest successfully matched neighbor.
    """
    spoken_idx = [i for i, t in enumerate(source_tokens) if t.kind == "spoken"]
    if not spoken_idx or not whisper_words:
        return [None] * len(source_tokens)

    s_norms = [source_tokens[i].normalized for i in spoken_idx]
    w_norms = [normalize_word(w.word) for w in whisper_words]

    n, m = len(s_norms), len(w_norms)
    MATCH, MISMATCH, GAP = 2.0, -1.0, -0.8

    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    ptr = [[0] * (m + 1) for _ in range(n + 1)]  # 0 diag, 1 up (source gap), 2 left (whisper gap)

    for i in range(1, n + 1):
        dp[i][0] = i * GAP
        ptr[i][0] = 1
    for j in range(1, m + 1):
        dp[0][j] = j * GAP
        ptr[0][j] = 2

    for i in range(1, n + 1):
        for j in range(1, m + 1):
            sim = token_similarity(s_norms[i - 1], w_norms[j - 1])
            diag = dp[i - 1][j - 1] + (MATCH if sim >= match_threshold else MISMATCH * (1.0 - sim))
            up = dp[i - 1][j] + GAP
            left = dp[i][j - 1] + GAP
            dp[i][j] = max(diag, up, left)
            if diag >= up and diag >= left:
                ptr[i][j] = 0
            elif up >= left:
                ptr[i][j] = 1
            else:
                ptr[i][j] = 2

    mapping_spoken: List[Optional[int]] = [None] * n
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and ptr[i][j] == 0:
            sim = token_similarity(s_norms[i - 1], w_norms[j - 1])
            if sim >= match_threshold:
                mapping_spoken[i - 1] = j - 1
            i -= 1
            j -= 1
        elif i > 0 and (j == 0 or ptr[i][j] == 1):
            i -= 1
        else:
            j -= 1

    full: List[Optional[int]] = [None] * len(source_tokens)
    for k, src_i in enumerate(spoken_idx):
        full[src_i] = mapping_spoken[k]
    return full


def _nearest_whisper(
    source_tokens: Sequence[SourceToken],
    alignment: Sequence[Optional[int]],
    origin: int,
    direction: Literal["forward", "backward"],
) -> Optional[int]:
    step = 1 if direction == "forward" else -1
    i = origin + step
    while 0 <= i < len(source_tokens):
        if source_tokens[i].kind == "spoken" and alignment[i] is not None:
            return alignment[i]
        i += step
    return None


# ---------------------------------------------------------------------------
# Marker detection
# ---------------------------------------------------------------------------

def detect_shorts_cuts(
    source_tokens: Sequence[SourceToken],
    whisper_words: Sequence[WordStamp],
    alignment: Sequence[Optional[int]],
    *,
    duration: float,
) -> Tuple[List[ShortsCut], List[str]]:
    """
    START time = start of the first spoken word after the marker.
    END time   = end of the last spoken word before the marker.

    Phonetic fallback: if Zynkora/Vexlora appear in Whisper (phonetic TTS mode),
    use those stamps directly and ignore them as overlay candidates later.
    """
    warnings: List[str] = []
    phonetic_hits = _find_phonetic_anchors(whisper_words)

    starts: List[Tuple[float, str, float]] = []  # time, method, conf
    ends: List[Tuple[float, str, float]] = []

    for i, tok in enumerate(source_tokens):
        if tok.kind != "marker":
            continue
        if tok.marker_name == SHORTS_START:
            w_idx = _nearest_whisper(source_tokens, alignment, i, "forward")
            if w_idx is not None:
                starts.append((whisper_words[w_idx].start, "neighbor", 0.9))
            elif phonetic_hits["start"]:
                t = phonetic_hits["start"].pop(0)
                starts.append((t, "phonetic", 0.8))
            else:
                warnings.append("SHORTS START marker found in script but no aligned spoken word after it.")
        elif tok.marker_name == SHORTS_END:
            w_idx = _nearest_whisper(source_tokens, alignment, i, "backward")
            if w_idx is not None:
                ends.append((whisper_words[w_idx].end, "neighbor", 0.9))
            elif phonetic_hits["end"]:
                t = phonetic_hits["end"].pop(0)
                ends.append((t, "phonetic", 0.8))
            else:
                warnings.append("SHORTS END marker found in script but no aligned spoken word before it.")

    # Whisper-only phonetic recovery when the script markers were already stripped
    # from the copy we received, but TTS was generated in phonetic mode.
    if not starts and phonetic_hits["start"]:
        for t in phonetic_hits["start"]:
            starts.append((t, "phonetic", 0.75))
    if not ends and phonetic_hits["end"]:
        for t in phonetic_hits["end"]:
            ends.append((t, "phonetic", 0.75))

    cuts: List[ShortsCut] = []
    pair_n = min(len(starts), len(ends))
    if len(starts) != len(ends):
        warnings.append(
            f"Unbalanced Shorts markers: {len(starts)} START vs {len(ends)} END. Pairing sequentially."
        )

    for k in range(pair_n):
        start_t, start_m, start_c = starts[k]
        end_t, end_m, end_c = ends[k]
        if end_t <= start_t:
            warnings.append(
                f"Dropped inverted Shorts window ({start_t:.2f} -> {end_t:.2f}); STT likely missed a boundary word."
            )
            continue
        start_t = max(0.0, start_t)
        end_t = min(end_t, duration) if duration > 0 else end_t
        cuts.append(
            ShortsCut(
                start_time=start_t,
                end_time=end_t,
                confidence=min(start_c, end_c),
                start_method=start_m,
                end_method=end_m,
            )
        )

    leftover = abs(len(starts) - len(ends))
    if leftover:
        warnings.append(f"{leftover} Shorts marker(s) left unpaired after sequential matching.")

    return cuts, warnings


def _find_phonetic_anchors(words: Sequence[WordStamp]) -> Dict[str, List[float]]:
    hits: Dict[str, List[float]] = {"start": [], "end": []}
    start_n = normalize_word(PHONETIC_START)
    end_n = normalize_word(PHONETIC_END)
    for w in words:
        n = normalize_word(w.word)
        # Whisper may mangle the nonce: keep a fuzzy door open.
        if n == start_n or token_similarity(n, start_n) >= 0.82:
            hits["start"].append(w.end)  # cut begins AFTER the spoken anchor
        elif n == end_n or token_similarity(n, end_n) >= 0.82:
            hits["end"].append(w.start)  # cut ends BEFORE the spoken anchor
    return hits


def is_phonetic_anchor(word: str) -> bool:
    n = normalize_word(word)
    return (
        n == normalize_word(PHONETIC_START)
        or n == normalize_word(PHONETIC_END)
        or token_similarity(n, normalize_word(PHONETIC_START)) >= 0.82
        or token_similarity(n, normalize_word(PHONETIC_END)) >= 0.82
    )


# ---------------------------------------------------------------------------
# Overlay triggers
# ---------------------------------------------------------------------------

def build_alias_map(
    overlay_words: Optional[Sequence[str]] = None,
    overlay_aliases: Optional[Dict[str, Sequence[str]]] = None,
) -> Dict[str, str]:
    """normalized spoken form -> canonical overlay label."""
    mapping: Dict[str, str] = {}

    def add(label: str, alias: str) -> None:
        key = normalize_word(alias)
        if key and key not in mapping:
            mapping[key] = label

    merged: Dict[str, Sequence[str]] = dict(DEFAULT_OVERLAY_ALIASES)
    if overlay_aliases:
        for label, aliases in overlay_aliases.items():
            merged[label] = tuple(aliases)

    requested = [w.strip() for w in (overlay_words or []) if w and w.strip()]
    labels = requested or list(merged.keys())

    for label in labels:
        add(label, label)
        for alias in merged.get(label, ()):
            add(label, alias)
        # If caller asked for "Bitcoin" rather than "BTC", still map bitcoin -> Bitcoin
        if label not in merged:
            add(label, label)

    return mapping


def detect_overlay_triggers(
    source_tokens: Sequence[SourceToken],
    whisper_words: Sequence[WordStamp],
    alignment: Sequence[Optional[int]],
    alias_map: Dict[str, str],
    *,
    min_gap_seconds: float = 0.35,
) -> List[OverlayTrigger]:
    """
    Prefer timestamps from force-aligned source words (script is ground truth).
    Fall back to scanning Whisper n-grams so a misheard 'bit coin' still hits Bitcoin.
    """
    found: List[OverlayTrigger] = []
    alias_keys = sorted(alias_map.keys(), key=len, reverse=True)

    def consider(label: str, t: float, span: str, method: str) -> None:
        if is_phonetic_anchor(span) or is_phonetic_anchor(label):
            return
        for prev in found:
            if prev.word == label and abs(prev.trigger_time - t) < min_gap_seconds:
                if t < prev.trigger_time:
                    prev.trigger_time = t
                    prev.matched_span = span
                    prev.method = method
                return
        found.append(OverlayTrigger(word=label, trigger_time=t, matched_span=span, method=method))

    # 1) Aligned source tokens
    for i, tok in enumerate(source_tokens):
        if tok.kind != "spoken":
            continue
        label = alias_map.get(tok.normalized)
        w_idx = alignment[i]
        if label and w_idx is not None:
            consider(label, whisper_words[w_idx].start, tok.raw, "aligned")

    # Multi-word aliases against consecutive source tokens ("federal reserve")
    spoken_pos = [i for i, t in enumerate(source_tokens) if t.kind == "spoken"]
    for window in (3, 2):
        for k in range(len(spoken_pos) - window + 1):
            idxs = spoken_pos[k : k + window]
            joined = "".join(source_tokens[i].normalized for i in idxs)
            label = alias_map.get(joined)
            w_idx = alignment[idxs[0]]
            if label and w_idx is not None:
                span = " ".join(source_tokens[i].raw for i in idxs)
                consider(label, whisper_words[w_idx].start, span, "aligned_ngram")

    # 2) Whisper fallback (mishears / skipped alignment)
    norms = [normalize_word(w.word) for w in whisper_words]
    for i, w in enumerate(whisper_words):
        if is_phonetic_anchor(w.word):
            continue
        label = alias_map.get(norms[i])
        if label:
            consider(label, w.start, w.word, "whisper")
        for window in (2, 3):
            if i + window > len(norms):
                continue
            joined = "".join(norms[i : i + window])
            label = alias_map.get(joined)
            if label:
                span = " ".join(whisper_words[j].word for j in range(i, i + window))
                consider(label, w.start, span, "whisper_ngram")

    found.sort(key=lambda t: (t.trigger_time, t.word))
    return found


# ---------------------------------------------------------------------------
# Duration
# ---------------------------------------------------------------------------

def probe_audio_duration(audio_path: Optional[str], words: Sequence[WordStamp]) -> float:
    if audio_path and os.path.isfile(audio_path):
        ffprobe = shutil.which("ffprobe")
        if ffprobe:
            try:
                proc = subprocess.run(
                    [
                        ffprobe,
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration",
                        "-of",
                        "csv=p=0",
                        audio_path,
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=20,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    return float(proc.stdout.strip())
            except (ValueError, subprocess.SubprocessError, OSError):
                pass
    if words:
        return max(w.end for w in words)
    return 0.0


# ---------------------------------------------------------------------------
# Public pipeline
# ---------------------------------------------------------------------------

def align_audio(
    source_text: str,
    audio_path: Optional[str] = None,
    *,
    whisper_words: Optional[Sequence[Dict[str, Any]]] = None,
    overlay_words: Optional[Sequence[str]] = None,
    overlay_aliases: Optional[Dict[str, Sequence[str]]] = None,
    tts_mode: TtsMode = "strip",
    whisper_model: Optional[str] = None,
    language: Optional[str] = None,
    include_debug: bool = False,
) -> AlignmentPayload:
    """
    Core entry point. Pass whisper_words in tests / CI to skip local STT.
    """
    if not (source_text or "").strip() and not whisper_words:
        raise ValueError("source_text is required")

    tts_text = prepare_tts_text(source_text, mode=tts_mode)
    source_tokens = tokenize_source(source_text)

    if whisper_words is not None:
        raw_words = words_from_dicts(whisper_words)
    elif audio_path:
        raw_words = extract_word_timestamps(
            audio_path, source_text, model_name=whisper_model, language=language
        )
    else:
        raise ValueError("Provide audio_path or whisper_words")

    words = collapse_spelled_acronyms(raw_words)
    duration = probe_audio_duration(audio_path, words)
    alignment = force_align(source_tokens, words)

    cuts, warnings = detect_shorts_cuts(source_tokens, words, alignment, duration=duration)
    alias_map = build_alias_map(overlay_words, overlay_aliases)
    triggers = detect_overlay_triggers(source_tokens, words, alignment, alias_map)

    matched = sum(1 for x in alignment if x is not None)
    spoken_n = sum(1 for t in source_tokens if t.kind == "spoken")
    if spoken_n and matched / spoken_n < 0.55:
        warnings.append(
            f"Low alignment coverage ({matched}/{spoken_n} spoken tokens). "
            "Boundary words may be misheard; Shorts cuts used nearest neighbors."
        )

    payload = AlignmentPayload(
        full_audio_duration_seconds=duration,
        shorts_cuts=cuts,
        overlay_triggers=triggers,
        warnings=warnings,
        words=words if include_debug else [],
        tts_text=tts_text,
    )
    return payload


def align_episode(
    chunks: Sequence[ChunkInput],
    *,
    overlay_words: Optional[Sequence[str]] = None,
    overlay_aliases: Optional[Dict[str, Sequence[str]]] = None,
    tts_mode: TtsMode = "strip",
    whisper_model: Optional[str] = None,
    language: Optional[str] = None,
) -> AlignmentPayload:
    """
    Assets-maker emits one MP3 per smart_chunk. Offset each chunk onto a
    single timeline so FFmpeg can cut the concatenated master.
    """
    if not chunks:
        raise ValueError("chunks must be non-empty")

    all_cuts: List[ShortsCut] = []
    all_triggers: List[OverlayTrigger] = []
    all_warnings: List[str] = []
    offset = 0.0
    tts_parts: List[str] = []

    for idx, chunk in enumerate(chunks):
        part = align_audio(
            chunk.source_text,
            chunk.audio_path,
            whisper_words=chunk.whisper_words,
            overlay_words=overlay_words,
            overlay_aliases=overlay_aliases,
            tts_mode=tts_mode,
            whisper_model=whisper_model,
            language=language,
        )
        tts_parts.append(part.tts_text)
        for cut in part.shorts_cuts:
            all_cuts.append(
                ShortsCut(
                    start_time=cut.start_time + offset,
                    end_time=cut.end_time + offset,
                    confidence=cut.confidence,
                    start_method=cut.start_method,
                    end_method=cut.end_method,
                )
            )
        for trig in part.overlay_triggers:
            all_triggers.append(
                OverlayTrigger(
                    word=trig.word,
                    trigger_time=trig.trigger_time + offset,
                    matched_span=trig.matched_span,
                    method=trig.method,
                )
            )
        for w in part.warnings:
            all_warnings.append(f"chunk[{idx}]: {w}")
        offset += part.full_audio_duration_seconds

    return AlignmentPayload(
        full_audio_duration_seconds=offset,
        shorts_cuts=all_cuts,
        overlay_triggers=all_triggers,
        warnings=all_warnings,
        tts_text=" ".join(tts_parts).strip(),
    )


# ---------------------------------------------------------------------------
# MoviePy / FFmpeg skeleton
# ---------------------------------------------------------------------------

def build_ffmpeg_trim_cmd(
    background_video: str,
    output_path: str,
    start_time: float,
    end_time: float,
    *,
    mode: TrimMode = "copy",
) -> List[str]:
    """
    copy     — -c copy. Fast, but the cut snaps to the nearest keyframe.
    accurate — re-encode with -c:v libx264 -c:a aac for frame-accurate Shorts.
    """
    duration = max(0.0, end_time - start_time)
    if mode == "copy":
        return [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start_time:.3f}",
            "-i",
            background_video,
            "-t",
            f"{duration:.3f}",
            "-c",
            "copy",
            output_path,
        ]
    return [
        "ffmpeg",
        "-y",
        "-i",
        background_video,
        "-ss",
        f"{start_time:.3f}",
        "-t",
        f"{duration:.3f}",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        output_path,
    ]


def sync_visuals_to_audio(
    payload: AlignmentPayload | Dict[str, Any],
    background_video: str,
    *,
    output_dir: str = "out",
    overlay_hold_seconds: float = 2.4,
    trim_mode: TrimMode = "copy",
    dry_run: bool = True,
    execute: bool = False,
) -> Dict[str, Any]:
    """
    Consume alignment JSON.

    1. Schedule a text overlay at each overlay_triggers[].trigger_time
       (MoviePy TextClip, if installed).
    2. Emit FFmpeg trim commands for each shorts_cuts[] window.

    dry_run=True (default in test env): return commands, do not spawn ffmpeg.
    """
    if isinstance(payload, AlignmentPayload):
        data = payload.to_dict()
    else:
        data = payload

    out_dir = Path(output_dir)
    plan: Dict[str, Any] = {
        "background_video": background_video,
        "overlay_hold_seconds": overlay_hold_seconds,
        "trim_mode": trim_mode,
        "dry_run": dry_run and not execute,
        "ffmpeg_commands": [],
        "shorts_outputs": [],
        "overlay_cues": [],
        "master_output": str(out_dir / "longform_synced.mp4"),
        "notes": [],
    }

    for i, cut in enumerate(data.get("shorts_cuts") or []):
        start_t = float(cut["start_time"])
        end_t = float(cut["end_time"])
        dest = str(out_dir / f"short_{i + 1:02d}_{start_t:.2f}-{end_t:.2f}.mp4")
        cmd = build_ffmpeg_trim_cmd(background_video, dest, start_t, end_t, mode=trim_mode)
        plan["ffmpeg_commands"].append(cmd)
        plan["shorts_outputs"].append(dest)

    for trig in data.get("overlay_triggers") or []:
        plan["overlay_cues"].append(
            {
                "word": trig["word"],
                "appear_at": float(trig["trigger_time"]),
                "hold_seconds": overlay_hold_seconds,
                "position": ["center", "bottom"],
            }
        )

    if trim_mode == "copy":
        plan["notes"].append(
            "copy mode uses -c copy: the Shorts in/out points snap to keyframes. "
            "Use trim_mode='accurate' (-c:v libx264 -c:a aac) for frame-accurate cuts."
        )

    should_run = execute or not dry_run
    if should_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        for cmd, dest in zip(plan["ffmpeg_commands"], plan["shorts_outputs"]):
            subprocess.run(cmd, check=True)
        _compose_moviepy_overlays(
            background_video,
            plan["overlay_cues"],
            plan["master_output"],
            overlay_hold_seconds,
        )
    else:
        plan["notes"].append("dry_run: ffmpeg/MoviePy not executed.")

    return plan


def _compose_moviepy_overlays(
    background_video: str,
    cues: Sequence[Dict[str, Any]],
    output_path: str,
    hold: float,
) -> None:
    """Best-effort MoviePy 1.x / 2.x overlay. Isolated so tests never import moviepy."""
    try:
        try:
            from moviepy import CompositeVideoClip, TextClip, VideoFileClip  # type: ignore

            v2 = True
        except ImportError:
            from moviepy.editor import CompositeVideoClip, TextClip, VideoFileClip  # type: ignore

            v2 = False
    except ImportError as exc:
        raise RuntimeError(
            "moviepy is not installed. FFmpeg trims still ran. "
            "pip install moviepy to burn text overlays."
        ) from exc

    clip = VideoFileClip(background_video)
    layers = [clip]
    for cue in cues:
        if v2:
            txt = TextClip(
                text=str(cue["word"]),
                font_size=72,
                color="white",
                stroke_color="black",
                stroke_width=2,
            )
            txt = txt.with_start(float(cue["appear_at"])).with_duration(hold)
            txt = txt.with_position(("center", "bottom"))
        else:
            txt = TextClip(
                str(cue["word"]),
                fontsize=72,
                color="white",
                stroke_color="black",
                stroke_width=2,
            )
            txt = txt.set_start(float(cue["appear_at"])).set_duration(hold)
            txt = txt.set_position(("center", "bottom"))
        layers.append(txt)

    final = CompositeVideoClip(layers)
    final.write_videofile(output_path, codec="libx264", audio_codec="aac")
    clip.close()
    final.close()


# ---------------------------------------------------------------------------
# FastAPI (optional — mounted from main.py)
# ---------------------------------------------------------------------------

def _model_dump(model: Any) -> Dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump()
    return model.dict()


def build_router():
    from fastapi import APIRouter, HTTPException
    from pydantic import BaseModel, Field

    router = APIRouter(prefix="/align-audio", tags=["audio-aligner"])

    class WhisperWordIn(BaseModel):
        word: str
        start: float
        end: float
        probability: float = 1.0

    class AlignRequest(BaseModel):
        source_text: str = Field(..., min_length=1)
        audio_path: Optional[str] = None
        whisper_words: Optional[List[WhisperWordIn]] = None
        overlay_words: Optional[List[str]] = None
        overlay_aliases: Optional[Dict[str, List[str]]] = None
        tts_mode: TtsMode = "strip"
        whisper_model: Optional[str] = None
        language: Optional[str] = None
        include_debug: bool = False

    class ChunkIn(BaseModel):
        source_text: str
        audio_path: Optional[str] = None
        whisper_words: Optional[List[WhisperWordIn]] = None

    class EpisodeAlignRequest(BaseModel):
        chunks: List[ChunkIn]
        overlay_words: Optional[List[str]] = None
        overlay_aliases: Optional[Dict[str, List[str]]] = None
        tts_mode: TtsMode = "strip"
        whisper_model: Optional[str] = None
        language: Optional[str] = None

    class SyncRequest(BaseModel):
        payload: Dict[str, Any]
        background_video: str
        output_dir: str = "out"
        overlay_hold_seconds: float = 2.4
        trim_mode: TrimMode = "copy"
        dry_run: bool = True

    @router.post("")
    def align_endpoint(req: AlignRequest) -> Dict[str, Any]:
        try:
            payload = align_audio(
                req.source_text,
                req.audio_path,
                whisper_words=[_model_dump(w) for w in req.whisper_words]
                if req.whisper_words is not None
                else None,
                overlay_words=req.overlay_words,
                overlay_aliases=req.overlay_aliases,
                tts_mode=req.tts_mode,
                whisper_model=req.whisper_model,
                language=req.language,
                include_debug=req.include_debug,
            )
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return payload.to_dict(include_debug=req.include_debug)

    @router.post("/episode")
    def align_episode_endpoint(req: EpisodeAlignRequest) -> Dict[str, Any]:
        try:
            chunks = [
                ChunkInput(
                    source_text=c.source_text,
                    audio_path=c.audio_path,
                    whisper_words=[_model_dump(w) for w in c.whisper_words]
                    if c.whisper_words is not None
                    else None,
                )
                for c in req.chunks
            ]
            payload = align_episode(
                chunks,
                overlay_words=req.overlay_words,
                overlay_aliases=req.overlay_aliases,
                tts_mode=req.tts_mode,
                whisper_model=req.whisper_model,
                language=req.language,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return payload.to_dict()

    @router.post("/sync-visuals")
    def sync_endpoint(req: SyncRequest) -> Dict[str, Any]:
        try:
            return sync_visuals_to_audio(
                req.payload,
                req.background_video,
                output_dir=req.output_dir,
                overlay_hold_seconds=req.overlay_hold_seconds,
                trim_mode=req.trim_mode,
                dry_run=req.dry_run,
            )
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except subprocess.CalledProcessError as exc:
            raise HTTPException(status_code=500, detail=f"ffmpeg failed: {exc}") from exc

    @router.get("/tts-preview")
    def tts_preview(source_text: str, mode: TtsMode = "strip") -> Dict[str, str]:
        return {"tts_text": prepare_tts_text(source_text, mode=mode), "mode": mode}

    return router


router = None  # populated on first FastAPI import to keep unittest import light


def get_router():
    global router
    if router is None:
        router = build_router()
    return router


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _cli(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Extract word-level timestamps from TTS audio.")
    parser.add_argument("--audio", help="Path to generated TTS audio (mp3/wav)")
    parser.add_argument("--text", help="Original script with <<<SHORTS START/END>>> markers")
    parser.add_argument("--text-file", help="Read source text from file")
    parser.add_argument("--words-json", help="Precomputed Whisper words JSON (test path)")
    parser.add_argument("--out", default="alignment.json")
    parser.add_argument("--tts-mode", choices=("strip", "phonetic"), default="strip")
    parser.add_argument("--overlay", action="append", default=None, help="Overlay word (repeatable)")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--model", default=None)
    args = parser.parse_args(argv)

    source = args.text or ""
    if args.text_file:
        source = Path(args.text_file).read_text(encoding="utf-8")
    raw_words = None
    if args.words_json:
        raw_words = json.loads(Path(args.words_json).read_text(encoding="utf-8"))
        if isinstance(raw_words, dict):
            raw_words = raw_words.get("words") or raw_words.get("whisper_words")

    payload = align_audio(
        source,
        args.audio,
        whisper_words=raw_words,
        overlay_words=args.overlay,
        tts_mode=args.tts_mode,
        whisper_model=args.model,
        include_debug=args.debug,
    )
    Path(args.out).write_text(payload.to_json(include_debug=args.debug), encoding="utf-8")
    print(payload.to_json(include_debug=args.debug))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
