"""PIL generators for transparent financial overlay PNGs."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Tuple

from media_compiler.ast import OverlayCue, OverlayKind


def _require_pil():
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Pillow is required for overlay rasterization. pip install Pillow.") from exc
    return Image, ImageDraw, ImageFont


def _font(ImageFont: Any, size: int):
    for name in ("DejaVuSans.ttf", "arial.ttf", "Arial.ttf"):
        try:
            return ImageFont.truetype(name, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _rounded_rect(draw: Any, box: Tuple[int, int, int, int], radius: int, fill: Tuple[int, ...]) -> None:
    try:
        draw.rounded_rectangle(box, radius=radius, fill=fill)
    except AttributeError:
        draw.rectangle(box, fill=fill)


def render_overlay_png(cue: OverlayCue, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if cue.kind == OverlayKind.PRICE_CARD:
        img = _price_card(cue.payload)
    elif cue.kind == OverlayKind.BADGE:
        img = _badge(cue.payload)
    elif cue.kind == OverlayKind.LOWER_THIRD:
        img = _lower_third(cue.payload)
    else:
        img = _badge({"label": cue.drawtext or cue.payload.get("label") or cue.overlay_id})
    img.save(dest, "PNG")
    return dest


def _price_card(payload: Dict[str, Any]):
    Image, ImageDraw, ImageFont = _require_pil()
    ticker = str(payload.get("ticker") or "BTC")
    price = str(payload.get("price") or payload.get("value") or "")
    delta = str(payload.get("delta") or "")
    negative = str(delta).startswith("-")
    accent = (239, 68, 68, 255) if negative else (52, 211, 153, 255)

    width, height = 720, 220
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    _rounded_rect(draw, (0, 0, width - 1, height - 1), 28, (12, 18, 34, 220))
    draw.rectangle((0, 0, 12, height), fill=accent)

    title_font = _font(ImageFont, 36)
    price_font = _font(ImageFont, 54)
    delta_font = _font(ImageFont, 28)
    draw.text((36, 24), ticker, font=title_font, fill=(148, 163, 184, 255))
    draw.text((36, 78), price, font=price_font, fill=(248, 250, 252, 255))
    if delta:
        draw.text((36, 160), delta, font=delta_font, fill=accent)
    return img


def _badge(payload: Dict[str, Any]):
    Image, ImageDraw, ImageFont = _require_pil()
    label = str(payload.get("label") or "")
    font = _font(ImageFont, 32)
    dummy = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    probe = ImageDraw.Draw(dummy)
    bbox = probe.textbbox((0, 0), label, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    width = text_w + 64
    height = text_h + 36
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    _rounded_rect(draw, (0, 0, width - 1, height - 1), height // 2, (15, 23, 42, 230))
    draw.text((32, 16), label, font=font, fill=(226, 232, 240, 255))
    return img


def _lower_third(payload: Dict[str, Any]):
    Image, ImageDraw, ImageFont = _require_pil()
    title = str(payload.get("title") or payload.get("label") or "")
    subtitle = str(payload.get("subtitle") or "")
    width, height = 960, 160
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    _rounded_rect(draw, (0, 0, width - 1, height - 1), 18, (2, 6, 23, 210))
    draw.rectangle((0, 0, width, 6), fill=(56, 189, 248, 255))
    draw.text((28, 28), title, font=_font(ImageFont, 40), fill=(248, 250, 252, 255))
    if subtitle:
        draw.text((28, 92), subtitle, font=_font(ImageFont, 24), fill=(148, 163, 184, 255))
    return img
