"""
Video AST — the timeline contract for the Media Compiler.

Text is never a flat string. Every spoken unit is a TextToken with:
  token_id, display_text (on-screen), spoken_text (TTS / WhisperX).

Shorts are never <<<SHORTS START>>> markers. They are chunk flags:
  is_short + short_group_id.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def dump_model(model: BaseModel) -> Dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump(mode="python")
    return model.dict()


class TokenKind(str, Enum):
    WORD = "word"
    NUMERIC = "numeric"
    TICKER = "ticker"
    PAUSE = "pause"


class OverlayKind(str, Enum):
    PRICE_CARD = "price_card"
    BADGE = "badge"
    DRAWTEXT = "drawtext"
    LOWER_THIRD = "lower_third"


class TextToken(BaseModel):
    """One atomic unit of the voiceover, addressable after WhisperX alignment."""

    model_config = ConfigDict(extra="forbid")

    token_id: str = Field(..., min_length=1)
    display_text: str = Field(..., description='On-screen form, e.g. "$67,234"')
    spoken_text: str = Field(..., description='TTS form, e.g. "sixty seven thousand"')
    kind: TokenKind = TokenKind.WORD
    start: Optional[float] = Field(default=None, description="Seconds, filled by aligner")
    end: Optional[float] = Field(default=None, description="Seconds, filled by aligner")
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)

    @property
    def is_timed(self) -> bool:
        return self.start is not None and self.end is not None

    @property
    def requires_timestamp(self) -> bool:
        return self.kind in (TokenKind.NUMERIC, TokenKind.TICKER)


class OverlayCue(BaseModel):
    """A visual that appears for a token window. Times are chunk-local seconds."""

    model_config = ConfigDict(extra="forbid")

    overlay_id: str
    kind: OverlayKind
    token_id: Optional[str] = Field(
        default=None,
        description="If set, start/end are copied from this token after alignment",
    )
    start: Optional[float] = None
    end: Optional[float] = None
    hold_seconds: float = Field(default=2.4, gt=0)
    x: str = Field(default="(W-w)/2", description="FFmpeg overlay x expression")
    y: str = Field(default="H-h-80", description="FFmpeg overlay y expression")
    drawtext: Optional[str] = Field(default=None, description="Used when kind=drawtext")
    payload: Dict[str, Any] = Field(default_factory=dict)


class KenBurns(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zoom_end: float = Field(default=1.08, ge=1.0, le=1.4)
    pan_x: float = Field(default=1.0, ge=0.0, le=1.0)
    pan_y: float = Field(default=0.0, ge=0.0, le=1.0)


class VisualLayer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    background_image: str = Field(..., min_length=1)
    ken_burns: KenBurns = Field(default_factory=KenBurns)
    overlays: List[OverlayCue] = Field(default_factory=list)


class ChunkNode(BaseModel):
    """One TTS take. The renderer never spans two chunks in a single FFmpeg process."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: str
    index: int = Field(..., ge=0)
    tokens: List[TextToken]
    audio_path: str
    visual: VisualLayer
    is_short: bool = False
    short_group_id: Optional[str] = None
    duration: Optional[float] = Field(default=None, description="Audio duration seconds")
    rendered_path: Optional[str] = None

    @model_validator(mode="after")
    def _shorts_consistency(self) -> "ChunkNode":
        if self.short_group_id and not self.is_short:
            self.is_short = True
        if self.is_short and not self.short_group_id:
            raise ValueError(
                f"chunk {self.chunk_id}: is_short=True requires short_group_id"
            )
        ids = [t.token_id for t in self.tokens]
        if len(ids) != len(set(ids)):
            raise ValueError(f"chunk {self.chunk_id}: duplicate token_id")
        return self

    def spoken_script(self) -> str:
        parts = [t.spoken_text.strip() for t in self.tokens if t.spoken_text.strip()]
        return " ".join(parts)

    def token_by_id(self, token_id: str) -> Optional[TextToken]:
        for tok in self.tokens:
            if tok.token_id == token_id:
                return tok
        return None


class RenderSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    width: int = 1920
    height: int = 1080
    fps: int = 30
    video_codec: str = "libx264"
    audio_codec: str = "aac"
    pixel_format: str = "yuv420p"
    crf: int = 18
    preset: str = "veryfast"
    short_width: int = 1080
    short_height: int = 1920
    workers: int = Field(default=4, ge=1, le=32)


class VideoAST(BaseModel):
    """Root timeline document. Persist this on render_jobs.ast."""

    model_config = ConfigDict(extra="forbid")

    ast_version: Literal["1.0"] = "1.0"
    script_id: str
    user_id: Optional[str] = None
    language: str = "en"
    chunks: List[ChunkNode]
    render: RenderSpec = Field(default_factory=RenderSpec)
    output_basename: str = "master"

    @field_validator("chunks")
    @classmethod
    def _chunks_nonempty(cls, value: List[ChunkNode]) -> List[ChunkNode]:
        if not value:
            raise ValueError("VideoAST.chunks must be non-empty")
        indexes = [c.index for c in value]
        if indexes != list(range(len(value))) and sorted(indexes) != indexes:
            # allow non-zero start but require strictly increasing unique indexes
            if len(set(indexes)) != len(indexes) or indexes != sorted(indexes):
                raise ValueError("chunk.index must be unique and strictly increasing")
        ids = [c.chunk_id for c in value]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate chunk_id")
        return value

    def short_groups(self) -> Dict[str, List[ChunkNode]]:
        groups: Dict[str, List[ChunkNode]] = {}
        for chunk in self.chunks:
            if not chunk.short_group_id:
                continue
            groups.setdefault(chunk.short_group_id, []).append(chunk)
        return groups

    def all_tokens(self) -> List[TextToken]:
        out: List[TextToken] = []
        for chunk in self.chunks:
            out.extend(chunk.tokens)
        return out


class CompileResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    master_path: str
    shorts: Dict[str, str] = Field(default_factory=dict)
    chunk_paths: List[str] = Field(default_factory=list)
    ast: VideoAST


class TimelineQAError(Exception):
    """Raised by TimelineQAGate. The job must not render."""

    def __init__(self, failures: List[str]):
        self.failures = failures
        super().__init__("Timeline QA failed: " + "; ".join(failures))
