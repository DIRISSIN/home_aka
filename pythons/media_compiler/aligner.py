"""
Force-alignment: spoken_text → timestamps on token_id.

Backend order: WhisperX, then stable-ts. Never asks an LLM for clocks.
Tests inject word_segments to skip the model.
"""

from __future__ import annotations

import os
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Sequence, Tuple

from media_compiler.ast import ChunkNode, TextToken, TokenKind, VideoAST


def normalize_word(token: str) -> str:
    if not token:
        return ""
    decomposed = unicodedata.normalize("NFKD", token)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return "".join(ch for ch in stripped.lower() if ch.isalnum())


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 4 and longer.startswith(shorter):
        return 0.92
    ratio = SequenceMatcher(None, a, b).ratio()
    if len(shorter) / max(len(longer), 1) < 0.6 and not longer.startswith(shorter):
        return min(ratio, 0.55)
    return ratio


def expand_spoken_units(tokens: Sequence[TextToken]) -> List[Tuple[str, str]]:
    """Each spoken word from a token, tagged with that token_id."""
    units: List[Tuple[str, str]] = []
    for tok in tokens:
        if tok.kind == TokenKind.PAUSE:
            continue
        for piece in tok.spoken_text.split():
            norm = normalize_word(piece)
            if norm:
                units.append((tok.token_id, norm))
    return units


def words_from_segments(raw: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    words: List[Dict[str, Any]] = []
    for item in raw:
        token = str(item.get("word") or item.get("text") or "").strip()
        if not token:
            continue
        words.append(
            {
                "word": token,
                "start": float(item.get("start") or 0.0),
                "end": float(item.get("end") or item.get("start") or 0.0),
                "score": float(item.get("score") or item.get("confidence") or 1.0),
            }
        )
    return words


def extract_whisperx_words(
    audio_path: str,
    language: str = "en",
    *,
    model_name: Optional[str] = None,
    spoken_text: Optional[str] = None,
) -> List[Dict[str, Any]]:
    try:
        import whisperx  # type: ignore
    except ImportError as exc:
        raise ImportError("whisperx is not installed") from exc

    if not os.path.isfile(audio_path):
        raise FileNotFoundError(audio_path)

    device = os.getenv("WHISPERX_DEVICE", "cpu")
    compute = os.getenv("WHISPERX_COMPUTE", "int8")
    model_name = model_name or os.getenv("WHISPER_MODEL", "base")

    audio = whisperx.load_audio(audio_path)
    model = whisperx.load_model(model_name, device, compute_type=compute)
    result = model.transcribe(audio, language=language, batch_size=8)
    align_model, metadata = whisperx.load_align_model(
        language_code=result.get("language") or language, device=device
    )
    aligned = whisperx.align(
        result["segments"], align_model, metadata, audio, device, return_char_alignments=False
    )
    return words_from_segments(aligned.get("word_segments") or [])


def extract_stable_ts_words(
    audio_path: str,
    language: str = "en",
    *,
    model_name: Optional[str] = None,
    spoken_text: Optional[str] = None,
) -> List[Dict[str, Any]]:
    try:
        import stable_whisper  # type: ignore
    except ImportError as exc:
        raise ImportError("stable-ts is not installed") from exc

    if not os.path.isfile(audio_path):
        raise FileNotFoundError(audio_path)

    model_name = model_name or os.getenv("WHISPER_MODEL", "base")
    model = stable_whisper.load_model(model_name)
    if spoken_text:
        result = model.align(audio_path, spoken_text, language=language, original_split=True)
    else:
        result = model.transcribe(audio_path, language=language, word_timestamps=True)
    words: List[Dict[str, Any]] = []
    segs = getattr(result, "segments", None) or []
    for seg in segs:
        for w in getattr(seg, "words", None) or []:
            token = str(getattr(w, "word", "") or getattr(w, "text", "")).strip()
            if not token:
                continue
            words.append(
                {
                    "word": token,
                    "start": float(getattr(w, "start", 0) or 0),
                    "end": float(getattr(w, "end", 0) or 0),
                    "score": float(getattr(w, "probability", 1) or 1),
                }
            )
    return words


def extract_aligned_words(
    audio_path: str,
    language: str = "en",
    *,
    model_name: Optional[str] = None,
    spoken_text: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """WhisperX first, stable-ts if WhisperX is not installed."""
    errors: List[str] = []
    for backend, fn in (
        ("whisperx", extract_whisperx_words),
        ("stable-ts", extract_stable_ts_words),
    ):
        try:
            return fn(
                audio_path, language, model_name=model_name, spoken_text=spoken_text
            )
        except ImportError as exc:
            errors.append(f"{backend}: {exc}")
    raise RuntimeError(
        "No local STT backend. Install whisperx or stable-ts, or pass word_segments=. "
        + "; ".join(errors)
    )


def _align_units(
    units: List[Tuple[str, str]],
    whisper_words: Sequence[Dict[str, Any]],
    *,
    threshold: float = 0.72,
) -> List[Optional[int]]:
    """Needleman–Wunsch: spoken unit index → whisper word index."""
    if not units or not whisper_words:
        return [None] * len(units)

    s_norms = [u[1] for u in units]
    w_norms = [normalize_word(w["word"]) for w in whisper_words]
    n, m = len(s_norms), len(w_norms)
    MATCH, MISMATCH, GAP = 2.0, -1.0, -0.8
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    ptr = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = i * GAP
        ptr[i][0] = 1
    for j in range(1, m + 1):
        dp[0][j] = j * GAP
        ptr[0][j] = 2
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            sim = _similarity(s_norms[i - 1], w_norms[j - 1])
            diag = dp[i - 1][j - 1] + (MATCH if sim >= threshold else MISMATCH * (1.0 - sim))
            up = dp[i - 1][j] + GAP
            left = dp[i][j - 1] + GAP
            best = max(diag, up, left)
            dp[i][j] = best
            ptr[i][j] = 0 if diag >= up and diag >= left else (1 if up >= left else 2)

    mapping: List[Optional[int]] = [None] * n
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and ptr[i][j] == 0:
            if _similarity(s_norms[i - 1], w_norms[j - 1]) >= threshold:
                mapping[i - 1] = j - 1
            i -= 1
            j -= 1
        elif i > 0 and (j == 0 or ptr[i][j] == 1):
            i -= 1
        else:
            j -= 1
    return mapping


def align_chunk(
    chunk: ChunkNode,
    *,
    word_segments: Optional[Sequence[Dict[str, Any]]] = None,
    language: str = "en",
    model_name: Optional[str] = None,
) -> ChunkNode:
    if word_segments is not None:
        words = words_from_segments(word_segments)
    elif os.path.isfile(chunk.audio_path):
        words = extract_aligned_words(
            chunk.audio_path,
            language,
            model_name=model_name,
            spoken_text=chunk.spoken_script(),
        )
    else:
        words = []
    if words:
        chunk.duration = max(chunk.duration or 0.0, max(w["end"] for w in words))

    units = expand_spoken_units(chunk.tokens)
    mapping = _align_units(units, words)

    spans: Dict[str, List[Dict[str, Any]]] = {}
    scores: Dict[str, List[float]] = {}
    for unit, w_idx in zip(units, mapping):
        if w_idx is None:
            continue
        token_id = unit[0]
        spans.setdefault(token_id, []).append(words[w_idx])
        scores.setdefault(token_id, []).append(float(words[w_idx]["score"]))

    for tok in chunk.tokens:
        hits = spans.get(tok.token_id)
        if not hits:
            continue
        tok.start = min(h["start"] for h in hits)
        tok.end = max(h["end"] for h in hits)
        tok.confidence = min(scores.get(tok.token_id) or [1.0])

    _resolve_overlay_windows(chunk)
    return chunk


def _resolve_overlay_windows(chunk: ChunkNode) -> None:
    for cue in chunk.visual.overlays:
        if not cue.token_id:
            if cue.start is not None and cue.end is None:
                cue.end = cue.start + cue.hold_seconds
            continue
        tok = chunk.token_by_id(cue.token_id)
        if tok is None or not tok.is_timed:
            continue
        cue.start = tok.start
        cue.end = max(tok.end or 0.0, (tok.start or 0.0) + cue.hold_seconds)


def align_ast(
    ast: VideoAST,
    *,
    word_segments_by_chunk: Optional[Dict[str, Sequence[Dict[str, Any]]]] = None,
    model_name: Optional[str] = None,
) -> VideoAST:
    injected = word_segments_by_chunk or {}
    for chunk in ast.chunks:
        align_chunk(
            chunk,
            word_segments=injected.get(chunk.chunk_id),
            language=ast.language,
            model_name=model_name,
        )
    return ast
