#!/usr/bin/env python3
"""Video + lyric overlay MP4 renderer using Pillow and FFmpeg."""

from __future__ import annotations

import concurrent.futures
import json
import math
import random
import shutil
import subprocess
import threading
import time
import uuid
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFilter, ImageFont


APP_ROOT = Path(__file__).resolve().parent
FONTS_DIR = APP_ROOT / "web" / "fonts"

FONT_FILES: dict[str, str] = {
    "TikTokSans": "TikTokSans-Bold.ttf",
    "Montserrat": "Montserrat-ExtraBold.ttf",
    "Anton": "Anton-Regular.ttf",
    "BebasNeue": "BebasNeue-Regular.ttf",
    "InstrumentSerif": "InstrumentSerif-Regular.ttf",
    "CourierPrime": "CourierPrime-Bold.ttf",
    "PoppinsLight": "Poppins-Light.ttf",
}
DEFAULT_FONT_KEY = "TikTokSans"

DEFAULT_STYLE: dict[str, Any] = {
    "font": DEFAULT_FONT_KEY,
    "font_size": 76,
    "display_mode": "words",
    "words_per_chunk": 3,
    "lines_visible": 2,
    "uppercase": False,
    "lowercase": False,
    "text_align": "center",
    "position_mode": "fixed",
    "text_color": "#FFFFFF",
    "highlight_color": "#FFE600",
    "stroke_width": 6,
    "stroke_color": "#000000",
    "shadow": True,
    "glow": False,
    "box_bg": "none",
    "box_opacity": 0.65,
    "position_y": 0.50,
    "animation": "pop",
    "color_grade": "none",
    "texture_dim": 0,
    "texture_vignette": 0,
    "texture_grain": 0,
    "video_zoom": 1.0,
    "hook_text": "",
    "hook_duration": 0.0,
    "hook_position_y": 0.19,
}

FOOTAGE_STYLE_KEYS = frozenset({
    "color_grade",
    "texture_dim",
    "texture_vignette",
    "texture_grain",
    "video_zoom",
    "hook_text",
    "hook_duration",
    "hook_position_y",
})
HOOK_FADE_SECONDS = 0.25

MAX_TRIAL_VARIATIONS = 10

TRIAL_COLOR_PALETTES: list[tuple[str, str]] = [
    ("#FFFFFF", "#FFE600"),
    ("#FFFFFF", "#25F4EE"),
    ("#FFFFFF", "#FF3B5C"),
    ("#F5E6D3", "#FFE600"),
    ("#FFFFFF", "#A3FF12"),
    ("#FFF5D6", "#FF9F1C"),
    ("#F2F4F8", "#38BDF8"),
    ("#FFFFFF", "#F472B6"),
    ("#FFE600", "#FFFFFF"),
    ("#F5E6D3", "#FB7185"),
]

COLOR_GRADE_FILTERS: dict[str, str] = {
    "moody": "eq=contrast=1.08:saturation=0.72:brightness=-0.04",
    "warm": "colorbalance=rs=0.08:gs=0.02:bs=-0.08:rm=0.05:bm=-0.05",
    "bw": "hue=s=0,eq=contrast=1.12",
    "contrast": "eq=contrast=1.22:saturation=1.12",
    "none": "",
}

GROUP_TAIL_EXTENSION_SECONDS = 0.15
POP_DURATION_SECONDS = 0.09
POP_MAX_SCALE = 1.14
FADE_DURATION_SECONDS = 0.18
SLIDE_DURATION_SECONDS = 0.20
SLIDE_OFFSET_BASE_PX = 28.0
MAX_RENDER_FPS = 30.0

# Keep in step with ALIGN_MARGIN, RIGHT_SAFE_MARGIN, STACK_STAGGER,
# BOUNCE_SPOTS, ALTERNATE_Y_OFFSETS, and CLIMB_Y_OFFSETS in web/studio_engine.js.
ALIGN_MARGIN = 0.07
RIGHT_SAFE_MARGIN = 0.12
THIN_FONTS = frozenset({"PoppinsLight"})
STACK_STAGGER: tuple[float, ...] = (-0.05, 0.07, -0.03, 0.05, -0.06, 0.04, -0.02, 0.06)
BOUNCE_SPOTS: tuple[tuple[str, float], ...] = (
    ("center", 0.00),
    ("left", -0.14),
    ("right", 0.12),
    ("left", 0.10),
    ("center", -0.15),
    ("right", -0.10),
)
ALTERNATE_Y_OFFSETS: tuple[float, ...] = (-0.05, 0.05)
CLIMB_Y_OFFSETS: tuple[float, ...] = (-0.10, -0.02, 0.06, -0.04)
SCROLL_SLIDE_DURATION_SECONDS = 0.22
SCROLL_TAIL_EXTENSION_SECONDS = 0.35


def resolve_group_placement(
    group_index: int,
    base_pos_y: float,
    base_align: str,
    position_mode: str,
) -> tuple[float, str, float]:
    """Return (pos_y, align, right_margin_ratio) for a display group."""
    mode = str(position_mode or "fixed").strip().lower()
    if mode == "bounce":
        spot_align, dy = BOUNCE_SPOTS[group_index % len(BOUNCE_SPOTS)]
        pos_y = max(0.18, min(0.74, base_pos_y + dy))
        return pos_y, spot_align, RIGHT_SAFE_MARGIN
    if mode == "alternate":
        spot_align = "left" if group_index % 2 == 0 else "right"
        dy = ALTERNATE_Y_OFFSETS[group_index % len(ALTERNATE_Y_OFFSETS)]
        pos_y = max(0.18, min(0.74, base_pos_y + dy))
        return pos_y, spot_align, RIGHT_SAFE_MARGIN
    if mode == "climb":
        dy = CLIMB_Y_OFFSETS[group_index % len(CLIMB_Y_OFFSETS)]
        pos_y = max(0.18, min(0.74, base_pos_y + dy))
        return pos_y, base_align, ALIGN_MARGIN
    return base_pos_y, base_align, ALIGN_MARGIN


def apply_letter_case(text: str, cfg: dict[str, Any]) -> str:
    if bool(cfg.get("uppercase", False)):
        return text.upper()
    if bool(cfg.get("lowercase", False)):
        return text.lower()
    return text

# Social-media frame shapes (width, height ratio). "original" keeps the clip's own shape.
OUTPUT_FRAMES: dict[str, tuple[int, int] | None] = {
    "original": None,
    "9x16": (9, 16),   # TikTok, Reels, Shorts, Stories
    "4x5": (4, 5),     # Instagram / Facebook feed
    "1x1": (1, 1),     # square feed posts
    "4x3": (4, 3),     # classic / feed landscape
    "16x9": (16, 9),   # YouTube, widescreen
}
# Quality = length of the frame's short side, in pixels.
OUTPUT_QUALITIES: dict[str, int] = {"1080": 1080, "4k": 2160}


def _even(value: float) -> int:
    """Round to the nearest even pixel count (H.264 4:2:0 needs even sizes)."""
    return max(2, int(round(value / 2.0)) * 2)


def output_dimensions(source_width: int, source_height: int, frame: str = "original", quality: str = "1080") -> tuple[int, int]:
    """Pick the exported frame size for a frame shape and quality.

    "original" at 1080 keeps the clip's own size, so older exports are unchanged.
    """
    frame = frame if frame in OUTPUT_FRAMES else "original"
    quality = quality if quality in OUTPUT_QUALITIES else "1080"
    ratio = OUTPUT_FRAMES[frame]
    if ratio is None:
        if quality == "1080":
            return _even(source_width), _even(source_height)
        ratio = (source_width, source_height)
    short_side = OUTPUT_QUALITIES[quality]
    rw, rh = ratio
    if rw <= rh:
        return _even(short_side), _even(short_side * rh / rw)
    return _even(short_side * rw / rh), _even(short_side)


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        parsed = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


def _clamp_float(value: Any, low: float, high: float, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(parsed) or math.isinf(parsed):
        return default
    return max(low, min(high, parsed))


def _parse_hex_color(value: Any, fallback: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int]:
    if not isinstance(value, str):
        return fallback
    cleaned = value.strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    if len(cleaned) != 6:
        return fallback
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return fallback


def resolve_font_path(font_name: str | None) -> Path:
    """Resolve a font key to its TTF file, falling back safely to TikTokSans."""
    key = str(font_name or DEFAULT_FONT_KEY).strip()
    filename = FONT_FILES.get(key)
    if filename:
        candidate = FONTS_DIR / filename
        if candidate.is_file():
            return candidate
    fallback = FONTS_DIR / FONT_FILES[DEFAULT_FONT_KEY]
    return fallback


def load_font(
    font_name: str | None,
    size: int,
    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] | None = None,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load and cache a TrueType font at the requested pixel size."""
    clamped_size = max(8, int(size))
    font_path = resolve_font_path(font_name)
    cache_key = (str(font_path), clamped_size)
    if font_cache is not None and cache_key in font_cache:
        return font_cache[cache_key]
    try:
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont = ImageFont.truetype(str(font_path), clamped_size)
    except OSError:
        font = ImageFont.load_default()
    if font_cache is not None:
        font_cache[cache_key] = font
    return font


def _build_word_line_map(words: list[dict[str, Any]], lyric_lines: list[dict[str, Any]] | None) -> dict[int, int]:
    """Infer 0-based word index -> line index mapping from lyric_lines when available."""
    mapping: dict[int, int] = {}
    if not lyric_lines:
        return mapping

    has_explicit_indexes = False
    for pos, line in enumerate(lyric_lines):
        if not isinstance(line, dict):
            continue
        line_id = line.get("index", line.get("line_index", pos))
        try:
            line_num = int(line_id)
        except (TypeError, ValueError):
            line_num = pos
        word_indexes = line.get("word_indexes")
        if isinstance(word_indexes, list) and word_indexes:
            has_explicit_indexes = True
            for raw_idx in word_indexes:
                try:
                    mapping[int(raw_idx)] = line_num
                except (TypeError, ValueError):
                    continue

    if has_explicit_indexes:
        return mapping

    # Fallback: align by per-line word counts when lyric_lines provides "words" lists.
    cursor = 0
    for pos, line in enumerate(lyric_lines):
        if not isinstance(line, dict):
            continue
        line_words = line.get("words")
        if not isinstance(line_words, list):
            continue
        line_id = line.get("index", line.get("line_index", pos))
        try:
            line_num = int(line_id)
        except (TypeError, ValueError):
            line_num = pos
        for _ in line_words:
            if cursor >= len(words):
                break
            mapping[cursor] = line_num
            cursor += 1
    return mapping


def build_display_groups(
    words: list[dict[str, Any]],
    lyric_lines: list[dict[str, Any]] | None,
    style: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Group timed words into on-screen display chunks or paged multi-line blocks."""
    if not words:
        return []

    cfg = {**DEFAULT_STYLE, **(style or {})}
    line_map = _build_word_line_map(words, lyric_lines)

    normalized_lines: list[list[dict[str, Any]]] = []
    current_line_id: int | None = None
    current_line_words: list[dict[str, Any]] = []

    for idx, raw_word in enumerate(words):
        if not isinstance(raw_word, dict):
            continue
        text = str(raw_word.get("word", "")).strip()
        if not text:
            continue
        try:
            start = float(raw_word["start"])
            end = float(raw_word["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end < start:
            end = start

        raw_line_index = raw_word.get("line_index")
        if raw_line_index is not None:
            try:
                line_index = int(raw_line_index)
            except (TypeError, ValueError):
                line_index = line_map.get(idx, 0)
        else:
            line_index = line_map.get(idx, 0)

        word_item = {
            "word": text,
            "start": start,
            "end": end,
            "line_index": line_index,
        }

        if current_line_id is None or line_index != current_line_id:
            if current_line_words:
                normalized_lines.append(current_line_words)
            current_line_id = line_index
            current_line_words = [word_item]
        else:
            current_line_words.append(word_item)

    if current_line_words:
        normalized_lines.append(current_line_words)

    if not normalized_lines:
        return []

    display_mode = str(cfg.get("display_mode", "words")).strip().lower()
    groups: list[dict[str, Any]] = []

    if display_mode == "lines":
        lines_visible = _clamp_int(cfg.get("lines_visible", 2), 1, 4, default=2)
        for i in range(0, len(normalized_lines), lines_visible):
            page = normalized_lines[i : i + lines_visible]
            flat_words = [w for line in page for w in line]
            groups.append(
                {
                    "lines": page,
                    "start": flat_words[0]["start"],
                    "end": max(w["end"] for w in flat_words),
                }
            )
    elif display_mode == "stack":
        # One word per row; rows fill in as each word is sung.
        words_per_chunk = _clamp_int(cfg.get("words_per_chunk", 3), 1, 8, default=3)
        for line in normalized_lines:
            for i in range(0, len(line), words_per_chunk):
                chunk = line[i : i + words_per_chunk]
                groups.append(
                    {
                        "lines": [[w] for w in chunk],
                        "start": chunk[0]["start"],
                        "end": max(w["end"] for w in chunk),
                        "stacked": True,
                    }
                )
    elif display_mode == "scroll":
        # Rolling 3-line focus window (previous / current / next) like Apple Music.
        for li, line in enumerate(normalized_lines):
            groups.append(
                {
                    "lines": [line],
                    "prev_line": normalized_lines[li - 1] if li > 0 else None,
                    "next_line": normalized_lines[li + 1] if li + 1 < len(normalized_lines) else None,
                    "start": line[0]["start"],
                    "end": max(w["end"] for w in line),
                    "scroll": True,
                }
            )
    else:
        words_per_chunk = _clamp_int(cfg.get("words_per_chunk", 3), 1, 8, default=3)
        for line in normalized_lines:
            for i in range(0, len(line), words_per_chunk):
                chunk = line[i : i + words_per_chunk]
                groups.append(
                    {
                        "lines": [chunk],
                        "start": chunk[0]["start"],
                        "end": max(w["end"] for w in chunk),
                    }
                )

    # Extend each group's end slightly without overlapping the next group.
    tail_ext = SCROLL_TAIL_EXTENSION_SECONDS if display_mode == "scroll" else GROUP_TAIL_EXTENSION_SECONDS
    for i, group in enumerate(groups):
        group["group_index"] = i
        extended_end = group["end"] + tail_ext
        if i + 1 < len(groups):
            next_start = groups[i + 1]["start"]
            if next_start > group["end"]:
                extended_end = min(extended_end, next_start)
            else:
                extended_end = group["end"]
        group["end"] = extended_end

    return groups


def _find_active_group(song_time: float, groups: list[dict[str, Any]]) -> tuple[int, dict[str, Any]] | None:
    """Return (index, group) active at song_time, or None."""
    active: tuple[int, dict[str, Any]] | None = None
    for idx, group in enumerate(groups):
        if group["start"] <= song_time < group["end"]:
            active = (idx, group)
    return active


def _find_active_word_id(song_time: float, group: dict[str, Any]) -> tuple[int, int] | None:
    """Return (line_idx, word_idx) of the word currently sung at song_time."""
    active: tuple[int, int] | None = None
    for li, line in enumerate(group["lines"]):
        for wi, w in enumerate(line):
            if w["start"] <= song_time < w["end"]:
                active = (li, wi)
    return active


def _hook_alpha(cfg: dict[str, Any], clip_time: float | None) -> float:
    text = str(cfg.get("hook_text") or "").strip()
    if not text:
        return 0.0
    duration = _clamp_float(cfg.get("hook_duration", 0.0), 0.0, 60.0, 0.0)
    if duration <= 0.0 or clip_time is None:
        return 1.0
    if clip_time < 0.0:
        return 0.0
    if clip_time <= duration:
        return 1.0
    over = clip_time - duration
    if over >= HOOK_FADE_SECONDS:
        return 0.0
    return max(0.0, 1.0 - (over / HOOK_FADE_SECONDS))


def _hook_state_key(cfg: dict[str, Any], clip_time: float | None) -> tuple[Any, ...]:
    text = str(cfg.get("hook_text") or "").strip()
    if not text:
        return ()
    alpha = _hook_alpha(cfg, clip_time)
    if alpha <= 0.005:
        return ()
    if alpha >= 0.995:
        return ("hook_on",)
    return ("hook_fade", round(alpha, 3))


def _wrap_hook_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: float,
    max_lines: int = 3,
) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
            if len(lines) >= max_lines - 1:
                break
    remaining_idx = sum(len(line.split()) for line in lines)
    tail = " ".join(words[remaining_idx:]) if remaining_idx < len(words) else ""
    if tail:
        lines.append(tail)
    elif current and current not in lines:
        lines.append(current)
    return lines[:max_lines]


def _draw_hook_banner(
    canvas: Image.Image,
    width: int,
    height: int,
    cfg: dict[str, Any],
    clip_time: float | None,
    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont],
) -> Image.Image:
    text = str(cfg.get("hook_text") or "").strip()
    alpha = _hook_alpha(cfg, clip_time)
    if not text or alpha <= 0.005:
        return canvas

    scale = width / 1080.0
    font_size = max(14, int(round(44.0 * scale)))
    font = load_font(DEFAULT_FONT_KEY, font_size, font_cache)
    measure = ImageDraw.Draw(canvas)
    max_text_w = width * 0.80
    lines = _wrap_hook_lines(measure, text, font, max_text_w, max_lines=3)
    if not lines:
        return canvas

    # Shrink slightly if any wrapped line still overflows (e.g., very long single word)
    widest = max(measure.textlength(line, font=font) for line in lines)
    if widest > max_text_w and widest > 0:
        font_size = max(12, int(math.floor(font_size * (max_text_w / widest))))
        font = load_font(DEFAULT_FONT_KEY, font_size, font_cache)
        widest = max(measure.textlength(line, font=font) for line in lines)

    line_h = int(round(font_size * 1.28))
    total_h = line_h * len(lines)
    pad_x = max(12, int(round(28.0 * scale)))
    pad_y = max(8, int(round(16.0 * scale)))
    radius = max(8, int(round(22.0 * scale)))

    pos_y = _clamp_float(cfg.get("hook_position_y", 0.19), 0.10, 0.45, 0.19)
    center_y = height * pos_y
    box_w = widest + pad_x * 2
    box_h = total_h + pad_y * 2
    x0 = (width - box_w) / 2.0
    y0 = center_y - box_h / 2.0
    x1 = x0 + box_w
    y1 = y0 + box_h

    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    bg_alpha = max(0, min(255, int(round(178 * alpha))))
    border_alpha = max(0, min(255, int(round(56 * alpha))))
    text_alpha = max(0, min(255, int(round(255 * alpha))))
    draw.rounded_rectangle(
        [x0, y0, x1, y1],
        radius=radius,
        fill=(14, 15, 20, bg_alpha),
        outline=(255, 255, 255, border_alpha),
        width=max(1, int(round(1.5 * scale))),
    )
    top_text_y = center_y - total_h / 2.0
    for idx, line in enumerate(lines):
        cy = top_text_y + (idx + 0.5) * line_h
        draw.text(
            (width / 2.0, cy),
            line,
            font=font,
            fill=(255, 255, 255, text_alpha),
            anchor="mm",
        )
    return Image.alpha_composite(canvas, layer)


def _overlay_state_key(
    song_time: float,
    groups: list[dict[str, Any]],
    style: dict[str, Any],
    clip_time: float | None = None,
) -> tuple[Any, ...]:
    """Compute a cache key representing the visual state of the overlay at song_time."""
    key = _overlay_state_key_base(song_time, groups, style)
    found = _find_active_group(song_time, groups)
    if found is not None and found[1].get("stacked"):
        # Stacked rows appear one by one, so the number shown is part of the look.
        shown = sum(1 for line in found[1]["lines"] for w in line if song_time >= w["start"])
        key = key + ("stacked", shown)
    if found is not None and found[1].get("scroll"):
        elapsed = song_time - found[1]["start"]
        if elapsed < SCROLL_SLIDE_DURATION_SECONDS:
            key = key + ("scroll_dyn", round(song_time, 4))
    hook_key = _hook_state_key(style, clip_time)
    if hook_key:
        return key + hook_key
    return key


def _overlay_state_key_base(
    song_time: float,
    groups: list[dict[str, Any]],
    style: dict[str, Any],
) -> tuple[Any, ...]:
    found = _find_active_group(song_time, groups)
    if found is None:
        return ("empty",)

    gi, group = found
    animation = str(style.get("animation", "pop")).strip().lower()

    if animation == "none":
        return ("none", gi)

    if animation == "fade":
        elapsed = song_time - group["start"]
        remaining = group["end"] - song_time
        if elapsed < FADE_DURATION_SECONDS or remaining < FADE_DURATION_SECONDS:
            return ("fade_dyn", gi, round(song_time, 4))
        return ("fade_steady", gi)

    if animation == "slide":
        elapsed = song_time - group["start"]
        if elapsed < SLIDE_DURATION_SECONDS:
            return ("slide_dyn", gi, round(song_time, 4))
        return ("slide_steady", gi)

    active_word = _find_active_word_id(song_time, group)

    if animation == "pop":
        if active_word is None:
            return ("pop_idle", gi)
        li, wi = active_word
        w = group["lines"][li][wi]
        if (song_time - w["start"]) < POP_DURATION_SECONDS:
            return ("pop_dyn", gi, li, wi, round(song_time, 4))
        return ("pop_settled", gi, li, wi)

    if animation == "karaoke":
        states = tuple(
            0 if song_time < w["start"] else (1 if song_time < w["end"] else 2)
            for line in group["lines"]
            for w in line
        )
        return ("karaoke", gi, states)

    if animation == "typewriter":
        states = tuple(
            0 if song_time < w["start"] else (1 if song_time < w["end"] else 2)
            for line in group["lines"]
            for w in line
        )
        return ("typewriter", gi, states)

    return ("other", gi, round(song_time, 4))


def _fit_font_size(
    draw: ImageDraw.ImageDraw,
    lines_text: list[list[str]],
    font_name: str,
    base_font_size: int,
    max_width: float,
    stroke_w: int,
    pop_headroom: float,
    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont],
) -> tuple[int, ImageFont.FreeTypeFont | ImageFont.ImageFont]:
    """Shrink font_size if needed so every line fits inside max_width."""
    font_size = max(10, base_font_size)
    font = load_font(font_name, font_size, font_cache)

    for _ in range(4):
        widest = 0.0
        for words_in_line in lines_text:
            if not words_in_line:
                continue
            line_str = " ".join(words_in_line)
            w = draw.textlength(line_str, font=font) * pop_headroom + stroke_w * 2
            if w > widest:
                widest = w
        if widest <= max_width or font_size <= 10:
            break
        ratio = max_width / widest
        next_size = max(10, int(math.floor(font_size * ratio)))
        if next_size >= font_size:
            next_size = font_size - 1
        font_size = max(10, next_size)
        font = load_font(font_name, font_size, font_cache)

    return font_size, font


def render_overlay_frame(
    width: int,
    height: int,
    song_time: float,
    groups: list[dict[str, Any]],
    style: dict[str, Any] | None,
    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] | None = None,
    clip_time: float | None = None,
) -> Image.Image:
    """Render a single transparent RGBA lyric overlay frame at song_time."""
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if width <= 0 or height <= 0:
        return canvas

    cfg = {**DEFAULT_STYLE, **(style or {})}
    cache = font_cache if font_cache is not None else {}

    found = _find_active_group(song_time, groups) if groups else None
    if found is None:
        return _draw_hook_banner(canvas, width, height, cfg, clip_time, cache)

    group_index, group = found

    scale = width / 1080.0
    font_name = str(cfg.get("font", DEFAULT_FONT_KEY))
    base_font_size = max(10, int(round(_clamp_float(cfg.get("font_size", 76), 16, 220, 76) * scale)))
    stroke_w = max(0, int(round(_clamp_float(cfg.get("stroke_width", 6), 0, 16, 6) * scale)))
    base_align = str(cfg.get("text_align", "center")).strip().lower()
    if base_align not in ("left", "right"):
        base_align = "center"
    base_pos_y = _clamp_float(cfg.get("position_y", 0.50), 0.12, 0.88, 0.50)
    position_mode = str(cfg.get("position_mode", "fixed")).strip().lower()
    resolved_gi = int(group.get("group_index", group_index))
    pos_y, text_align, right_margin_ratio = resolve_group_placement(
        resolved_gi, base_pos_y, base_align, position_mode
    )
    stacked = bool(group.get("stacked")) or str(cfg.get("display_mode", "")).strip().lower() == "stack"
    is_scroll = bool(group.get("scroll")) or str(cfg.get("display_mode", "")).strip().lower() == "scroll"
    margin_px = width * ALIGN_MARGIN
    right_margin_px = width * right_margin_ratio
    text_rgb = _parse_hex_color(cfg.get("text_color"), (255, 255, 255))
    highlight_rgb = _parse_hex_color(cfg.get("highlight_color"), (255, 230, 0))
    stroke_rgb = _parse_hex_color(cfg.get("stroke_color"), (0, 0, 0))
    use_shadow = bool(cfg.get("shadow", True))
    use_glow = bool(cfg.get("glow", False))
    box_bg_raw = str(cfg.get("box_bg", "none")).strip()
    use_box = bool(box_bg_raw) and box_bg_raw.lower() != "none"
    box_rgb = _parse_hex_color(box_bg_raw, (0, 0, 0)) if use_box else (0, 0, 0)
    box_opacity = _clamp_float(cfg.get("box_opacity", 0.65), 0.0, 1.0, 0.65)
    animation = str(cfg.get("animation", "pop")).strip().lower()

    # Group-level animation parameters
    elapsed_group = max(0.0, song_time - group["start"])
    remaining_group = max(0.0, group["end"] - song_time)
    group_alpha = 1.0
    y_shift_px = 0.0

    if is_scroll:
        t = min(1.0, elapsed_group / SCROLL_SLIDE_DURATION_SECONDS)
        ease = 1.0 - (1.0 - t) ** 3
        y_shift_px = (1.0 - ease) * (SLIDE_OFFSET_BASE_PX * scale)
    elif animation == "fade":
        in_a = min(1.0, elapsed_group / FADE_DURATION_SECONDS)
        out_a = min(1.0, remaining_group / FADE_DURATION_SECONDS)
        group_alpha = max(0.0, min(in_a, out_a))
    elif animation == "slide":
        t = min(1.0, elapsed_group / SLIDE_DURATION_SECONDS)
        ease = 1.0 - (1.0 - t) ** 3
        y_shift_px = (1.0 - ease) * (SLIDE_OFFSET_BASE_PX * scale)
        group_alpha = max(0.0, min(1.0, ease))

    if group_alpha <= 0.005:
        return canvas

    lines_words: list[list[dict[str, Any]]] = group["lines"]
    lines_text: list[list[str]] = [
        [apply_letter_case(w["word"], cfg) for w in line]
        for line in lines_words
    ]
    all_lines_for_fit = list(lines_text)
    if is_scroll:
        if group.get("prev_line"):
            all_lines_for_fit.append([apply_letter_case(w["word"], cfg) for w in group["prev_line"]])
        if group.get("next_line"):
            all_lines_for_fit.append([apply_letter_case(w["word"], cfg) for w in group["next_line"]])

    measure_draw = ImageDraw.Draw(canvas)
    pop_headroom = 1.06 if animation == "pop" else 1.0
    max_fit_width = width - margin_px - right_margin_px
    font_size, base_font = _fit_font_size(
        measure_draw,
        all_lines_for_fit,
        font_name,
        base_font_size,
        max_width=min(width * 0.88, max_fit_width),
        stroke_w=stroke_w,
        pop_headroom=pop_headroom,
        font_cache=cache,
    )

    space_w = measure_draw.textlength(" ", font=base_font)
    line_height = int(round(font_size * 1.28))
    num_lines = len(lines_words)
    total_block_h = num_lines * line_height
    center_y = height * pos_y + y_shift_px
    top_y = center_y - total_block_h / 2.0

    # Prepare layers so box, glow, shadow, and crisp foreground composite cleanly.
    box_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0)) if use_box else None
    glow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0)) if use_glow else None
    shadow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0)) if use_shadow else None
    text_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))

    box_draw = ImageDraw.Draw(box_layer) if box_layer is not None else None
    glow_draw = ImageDraw.Draw(glow_layer) if glow_layer is not None else None
    shadow_draw = ImageDraw.Draw(shadow_layer) if shadow_layer is not None else None
    text_draw = ImageDraw.Draw(text_layer)

    shadow_dx = max(1, int(round(3.0 * scale)))
    shadow_dy = max(1, int(round(4.0 * scale)))

    active_word_id = _find_active_word_id(song_time, group)

    for li, (line_dicts, word_strings) in enumerate(zip(lines_words, lines_text)):
        if not word_strings:
            continue

        word_widths = [measure_draw.textlength(s, font=base_font) for s in word_strings]
        total_line_w = sum(word_widths) + space_w * max(0, len(word_widths) - 1)
        if text_align == "left":
            line_start_x = margin_px
        elif text_align == "right":
            line_start_x = width - right_margin_px - total_line_w
        else:
            line_start_x = (width - total_line_w) / 2.0
            if stacked:
                step = STACK_STAGGER[li % len(STACK_STAGGER)] * width
                limit = max(0.0, (width - 2 * margin_px - total_line_w) / 2.0)
                line_start_x += max(-limit, min(limit, step))
        line_center_y = top_y + (li + 0.5) * line_height

        # Determine which words are visible in this line (matters for typewriter + box bg).
        visible_indices: list[int] = []
        for wi, w_dict in enumerate(line_dicts):
            if (animation == "typewriter" or stacked) and song_time < w_dict["start"]:
                continue
            visible_indices.append(wi)

        if not visible_indices:
            continue

        if box_draw is not None:
            pad_x = max(6, int(round(font_size * 0.36)))
            pad_y = max(4, int(round(font_size * 0.18)))
            radius = max(4, int(round(font_size * 0.28)))
            box_alpha = int(round(255 * box_opacity * group_alpha))
            if box_alpha > 0:
                x0 = line_start_x - pad_x
                x1 = line_start_x + total_line_w + pad_x
                y0 = line_center_y - (font_size * 0.55) - pad_y
                y1 = line_center_y + (font_size * 0.55) + pad_y
                box_draw.rounded_rectangle(
                    [x0, y0, x1, y1],
                    radius=radius,
                    fill=(box_rgb[0], box_rgb[1], box_rgb[2], box_alpha),
                )

        cursor_x = line_start_x
        for wi, (w_dict, word_str, word_w) in enumerate(zip(line_dicts, word_strings, word_widths)):
            word_cx = cursor_x + word_w / 2.0
            cursor_x += word_w + space_w

            if wi not in visible_indices:
                continue

            is_active = active_word_id == (li, wi)
            word_alpha = group_alpha
            word_rgb = text_rgb
            word_font = base_font
            word_cy = line_center_y

            if animation == "pop":
                if is_active:
                    t = min(1.0, max(0.0, (song_time - w_dict["start"]) / POP_DURATION_SECONDS))
                    ease = 1.0 - (1.0 - t) ** 3
                    pop_scale = 1.0 + (POP_MAX_SCALE - 1.0) * ease
                    pop_size = max(font_size, int(round(font_size * pop_scale)))
                    word_font = load_font(font_name, pop_size, cache)
                    word_rgb = highlight_rgb
            elif animation == "karaoke":
                if is_active:
                    word_rgb = highlight_rgb
                    word_cy = line_center_y - max(1.0, 4.0 * scale)
                elif song_time < w_dict["start"]:
                    word_alpha = group_alpha * 0.65
            elif animation == "typewriter":
                if is_active:
                    word_rgb = highlight_rgb

            alpha_byte = max(0, min(255, int(round(255 * word_alpha))))
            if alpha_byte == 0:
                continue

            fill_rgba = (word_rgb[0], word_rgb[1], word_rgb[2], alpha_byte)
            stroke_rgba = (stroke_rgb[0], stroke_rgb[1], stroke_rgb[2], alpha_byte)

            if glow_draw is not None:
                glow_rgb = highlight_rgb if is_active else word_rgb
                glow_alpha = max(0, min(255, int(round(210 * word_alpha))))
                glow_draw.text(
                    (word_cx, word_cy),
                    word_str,
                    font=word_font,
                    fill=(glow_rgb[0], glow_rgb[1], glow_rgb[2], glow_alpha),
                    anchor="mm",
                    stroke_width=max(2, stroke_w + int(round(3 * scale))),
                    stroke_fill=(glow_rgb[0], glow_rgb[1], glow_rgb[2], glow_alpha),
                )

            if shadow_draw is not None:
                shadow_alpha = max(0, min(255, int(round(180 * word_alpha))))
                shadow_draw.text(
                    (word_cx + shadow_dx, word_cy + shadow_dy),
                    word_str,
                    font=word_font,
                    fill=(0, 0, 0, shadow_alpha),
                    anchor="mm",
                    stroke_width=stroke_w,
                    stroke_fill=(0, 0, 0, shadow_alpha),
                )

            text_draw.text(
                (word_cx, word_cy),
                word_str,
                font=word_font,
                fill=fill_rgba,
                anchor="mm",
                stroke_width=stroke_w,
                stroke_fill=stroke_rgba,
            )

    if is_scroll:
        neighbor_size = max(10, int(round(font_size * 0.82)))
        neighbor_font = load_font(font_name, neighbor_size, cache)
        row_gap = int(round(font_size * 1.48))
        for neighbor_key, row_dir, opacity in (("prev_line", -1, 0.36), ("next_line", 1, 0.42)):
            neighbor_words = group.get(neighbor_key)
            if not neighbor_words:
                continue
            neighbor_str = " ".join(apply_letter_case(w["word"], cfg) for w in neighbor_words)
            if not neighbor_str:
                continue
            nw = measure_draw.textlength(neighbor_str, font=neighbor_font)
            if text_align == "left":
                nx = margin_px + nw / 2.0
            elif text_align == "right":
                nx = width - right_margin_px - nw / 2.0
            else:
                nx = width / 2.0
            ny = center_y + row_dir * row_gap
            na = max(0, min(255, int(round(255 * opacity * group_alpha))))
            if na <= 0:
                continue
            if shadow_draw is not None:
                sa = max(0, min(255, int(round(120 * opacity * group_alpha))))
                shadow_draw.text(
                    (nx + shadow_dx, ny + shadow_dy),
                    neighbor_str,
                    font=neighbor_font,
                    fill=(0, 0, 0, sa),
                    anchor="mm",
                )
            text_draw.text(
                (nx, ny),
                neighbor_str,
                font=neighbor_font,
                fill=(text_rgb[0], text_rgb[1], text_rgb[2], na),
                anchor="mm",
            )

    if box_layer is not None:
        canvas = Image.alpha_composite(canvas, box_layer)
    if glow_layer is not None:
        blur_r = max(2.0, 8.0 * scale)
        glow_blurred = glow_layer.filter(ImageFilter.GaussianBlur(radius=blur_r))
        canvas = Image.alpha_composite(canvas, glow_blurred)
    if shadow_layer is not None:
        shadow_blur = max(1.0, 2.5 * scale)
        shadow_blurred = shadow_layer.filter(ImageFilter.GaussianBlur(radius=shadow_blur))
        canvas = Image.alpha_composite(canvas, shadow_blurred)
    canvas = Image.alpha_composite(canvas, text_layer)
    canvas = _draw_hook_banner(canvas, width, height, cfg, clip_time, cache)
    return canvas


def _find_binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        candidate = Path(prefix) / name
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError(f"Required binary '{name}' was not found on PATH.")


def _parse_fps(raw_rate: str | None) -> float:
    if not raw_rate or raw_rate == "0/0":
        return 30.0
    try:
        fps = float(Fraction(raw_rate))
    except (ValueError, ZeroDivisionError):
        return 30.0
    if fps <= 0 or math.isnan(fps) or math.isinf(fps):
        return 30.0
    return fps


def probe_video(video_path: Path) -> dict[str, Any]:
    """Probe video dimensions, fps, duration, and audio presence via ffprobe."""
    ffprobe = _find_binary("ffprobe")
    cmd = [
        ffprobe,
        "-v", "error",
        "-print_format", "json",
        "-show_streams",
        "-show_format",
        str(video_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {video_path}: {result.stderr.strip()}")

    data = json.loads(result.stdout or "{}")
    streams = data.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video_stream is None:
        raise RuntimeError(f"No video stream found in {video_path}")

    width = int(video_stream["width"])
    height = int(video_stream["height"])

    # Account for display rotation metadata (e.g., 90/-90 degree phone videos).
    rotation = 0
    tags = video_stream.get("tags") or {}
    if "rotate" in tags:
        try:
            rotation = int(float(tags["rotate"]))
        except (TypeError, ValueError):
            rotation = 0
    for side in video_stream.get("side_data_list") or []:
        if isinstance(side, dict) and "rotation" in side:
            try:
                rotation = int(float(side["rotation"]))
            except (TypeError, ValueError):
                pass
    if abs(rotation) % 180 == 90:
        width, height = height, width

    source_fps = _parse_fps(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"))
    render_fps = min(source_fps, MAX_RENDER_FPS)

    raw_duration = (data.get("format") or {}).get("duration") or video_stream.get("duration")
    try:
        duration = float(raw_duration)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        nb_frames = video_stream.get("nb_frames")
        try:
            duration = int(nb_frames) / source_fps if nb_frames else 1.0
        except (TypeError, ValueError, ZeroDivisionError):
            duration = 1.0

    has_audio = any(s.get("codec_type") == "audio" for s in streams)

    return {
        "width": width,
        "height": height,
        "source_fps": source_fps,
        "fps": render_fps,
        "duration": duration,
        "has_audio": has_audio,
    }


def _lyric_line_candidates(
    lyric_lines: list[dict[str, Any]] | None,
    offset_seconds: float,
    base_trim_start: float,
    max_trim_start: float,
) -> list[tuple[float, str]]:
    """Return (trim_start_seconds, line_text) pairs for lyric lines inside the clip window."""
    if not lyric_lines:
        return []
    candidates: list[tuple[float, str]] = []
    seen_times: set[float] = set()
    for line in lyric_lines:
        if not isinstance(line, dict):
            continue
        raw_start = line.get("start")
        try:
            line_song_start = float(raw_start)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(line_song_start):
            continue
        clip_trim = round(line_song_start - float(offset_seconds), 2)
        # Allow tiny pre-roll (~0.08s) so the first syllable isn't clipped
        if clip_trim < base_trim_start - 0.05 or clip_trim > max_trim_start:
            continue
        snapped = round(max(base_trim_start, clip_trim - 0.08), 2)
        if snapped in seen_times:
            continue
        seen_times.add(snapped)
        text = str(line.get("text") or line.get("word") or "").strip()
        candidates.append((snapped, text))
    candidates.sort(key=lambda item: item[0])
    return candidates


def _first_lyric_at_trim(
    lyric_lines: list[dict[str, Any]] | None,
    offset_seconds: float,
    trim_start: float,
) -> str:
    if not lyric_lines:
        return ""
    song_t = float(offset_seconds) + float(trim_start)
    for line in lyric_lines:
        if not isinstance(line, dict):
            continue
        try:
            start = float(line.get("start", 0.0))
            end = float(line.get("end", start))
        except (TypeError, ValueError):
            continue
        if end >= song_t - 0.05:
            return str(line.get("text") or line.get("word") or "").strip()
    return ""


def generate_trial_variations(
    base_style: dict[str, Any] | None,
    count: int = 5,
    video_duration: float | None = None,
    options: dict[str, Any] | None = None,
    seed: int = 0,
    lyric_lines: list[dict[str, Any]] | None = None,
    offset_seconds: float = 0.0,
    era_presets: list[dict[str, Any]] | None = None,
    base_trim_start: float = 0.0,
    trim_end_seconds: float | None = None,
) -> list[dict[str, Any]]:
    """Generate up to 10 distinct video/lyric variations for Instagram Trial Reels."""
    cfg = {**DEFAULT_STYLE, **(base_style or {})}
    total = _clamp_int(count, 1, MAX_TRIAL_VARIATIONS, default=5)
    opts = options or {}

    vary_start = bool(opts.get("vary_start", True))
    snap_to_lyrics = bool(opts.get("snap_to_lyrics", False))
    use_era_kit = bool(opts.get("use_era_kit", False))
    vary_zoom = bool(opts.get("vary_zoom", True))
    vary_position = bool(opts.get("vary_position", True))
    vary_font = bool(opts.get("vary_font", not use_era_kit))
    vary_size = bool(opts.get("vary_size", not use_era_kit))
    vary_color = bool(opts.get("vary_color", not use_era_kit))

    raw_hooks = opts.get("hooks")
    hook_pool: list[str] = []
    if isinstance(raw_hooks, list):
        hook_pool = [str(h or "").strip()[:140] for h in raw_hooks if str(h or "").strip()]
    elif isinstance(raw_hooks, str):
        hook_pool = [line.strip()[:140] for line in raw_hooks.splitlines() if line.strip()]

    valid_era_presets: list[dict[str, Any]] = [
        p for p in (era_presets or [])
        if isinstance(p, dict) and isinstance(p.get("style"), dict)
    ]

    rng = random.Random(int(seed) if seed else 0)

    clean_base_trim = max(0.0, float(base_trim_start or 0.0))
    if video_duration is not None and video_duration > 0:
        effective_end = float(video_duration)
        if trim_end_seconds is not None and float(trim_end_seconds) > clean_base_trim + 0.5:
            effective_end = min(effective_end, float(trim_end_seconds))
        playable_span = max(0.0, effective_end - clean_base_trim)
        max_safe_trim = max(0.0, min(8.0 if snap_to_lyrics else 5.0, playable_span - 2.0, playable_span * 0.45))
    else:
        max_safe_trim = 5.0

    # Candidate start trims (either lyric-line snapped or numeric offsets)
    lyric_candidates: list[tuple[float, str]] = []
    if vary_start and snap_to_lyrics and max_safe_trim >= 0.5:
        lyric_candidates = _lyric_line_candidates(
            lyric_lines,
            offset_seconds=offset_seconds,
            base_trim_start=clean_base_trim,
            max_trim_start=clean_base_trim + max_safe_trim,
        )
        # Ensure the clip's own start is always included as a clean option
        if lyric_candidates and abs(lyric_candidates[0][0] - clean_base_trim) > 0.35:
            lyric_candidates.insert(0, (round(clean_base_trim, 2), _first_lyric_at_trim(lyric_lines, offset_seconds, clean_base_trim)))

    if not vary_start or max_safe_trim < 0.5:
        trim_pool = [round(clean_base_trim, 2)] * total
        lyric_label_map: dict[float, str] = {}
    elif lyric_candidates:
        trim_pool = [t for t, _ in lyric_candidates]
        lyric_label_map = {t: label for t, label in lyric_candidates}
    elif max_safe_trim >= 5.0:
        trim_pool = [round(clean_base_trim + d, 2) for d in (2.0, 5.0, 0.0, 2.5, 3.5, 4.5, 1.5, 3.0, 4.0, 5.0)]
        lyric_label_map = {}
    else:
        ratios = [0.40, 1.00, 0.0, 0.50, 0.70, 0.90, 0.30, 0.60, 0.80, 1.00]
        trim_pool = [round(clean_base_trim + r * max_safe_trim, 1) for r in ratios]
        lyric_label_map = {}

    zoom_pool = [1.04, 1.07, 1.10, 1.03, 1.06, 1.09, 1.05, 1.08, 1.11, 1.12]
    pos_deltas = [-0.07, 0.07, -0.04, 0.10, -0.10, 0.04, -0.06, 0.09, -0.03, 0.08]
    size_deltas = [-6, 6, -4, 8, -8, 4, -10, 10, -2, 6]

    base_font = str(cfg.get("font") or DEFAULT_FONT_KEY)
    # Thin fonts look out of place on bold styles, so only mix them in when already chosen.
    all_fonts = [f for f in FONT_FILES if f not in THIN_FONTS or f == base_font]
    font_pool = [f for f in all_fonts if f != base_font] + ([base_font] if base_font in all_fonts else [])

    base_pair = (
        str(cfg.get("text_color") or "#FFFFFF").upper(),
        str(cfg.get("highlight_color") or "#FFE600").upper(),
    )
    color_pool = [p for p in TRIAL_COLOR_PALETTES if p != base_pair]
    if base_pair in TRIAL_COLOR_PALETTES:
        color_pool.append(base_pair)

    era_pool = list(valid_era_presets)
    if seed:
        rng.shuffle(trim_pool)
        rng.shuffle(zoom_pool)
        rng.shuffle(pos_deltas)
        rng.shuffle(size_deltas)
        rng.shuffle(font_pool)
        rng.shuffle(color_pool)
        if era_pool:
            rng.shuffle(era_pool)

    base_pos_y = _clamp_float(cfg.get("position_y", 0.55), 0.12, 0.88, 0.55)
    base_font_size = _clamp_int(cfg.get("font_size", 72), 28, 140, 72)
    base_zoom = _clamp_float(cfg.get("video_zoom", 1.0), 1.0, 1.5, 1.0)

    variations: list[dict[str, Any]] = []
    for idx in range(total):
        variant_style = dict(cfg)
        preset_name = ""

        if use_era_kit and era_pool:
            chosen_preset = era_pool[idx % len(era_pool)]
            preset_name = str(chosen_preset.get("name") or "")
            for k, v in chosen_preset["style"].items():
                if k not in FOOTAGE_STYLE_KEYS:
                    variant_style[k] = v

        trim_sec = round(trim_pool[idx % len(trim_pool)], 2) if vary_start else round(clean_base_trim, 2)
        start_lyric = lyric_label_map.get(trim_sec) or (
            _first_lyric_at_trim(lyric_lines, offset_seconds, trim_sec) if lyric_lines else ""
        )

        if vary_zoom:
            zoom_val = round(min(1.25, max(1.0, zoom_pool[idx % len(zoom_pool)])), 3)
            variant_style["video_zoom"] = zoom_val
        else:
            variant_style["video_zoom"] = base_zoom

        effective_base_pos = _clamp_float(variant_style.get("position_y", base_pos_y), 0.12, 0.88, base_pos_y)
        if vary_position:
            pos_y = round(_clamp_float(effective_base_pos + pos_deltas[idx % len(pos_deltas)], 0.20, 0.80, effective_base_pos), 3)
            variant_style["position_y"] = pos_y
        else:
            variant_style["position_y"] = effective_base_pos

        if not (use_era_kit and era_pool):
            if vary_font and font_pool:
                variant_style["font"] = font_pool[idx % len(font_pool)]

            if vary_size:
                new_size = _clamp_int(base_font_size + size_deltas[idx % len(size_deltas)], 28, 140, base_font_size)
                variant_style["font_size"] = new_size

            if vary_color and color_pool:
                text_col, hi_col = color_pool[idx % len(color_pool)]
                variant_style["text_color"] = text_col
                variant_style["highlight_color"] = hi_col

        hook_text = ""
        if hook_pool:
            hook_text = hook_pool[idx % len(hook_pool)]
            variant_style["hook_text"] = hook_text
        elif variant_style.get("hook_text"):
            hook_text = str(variant_style.get("hook_text") or "").strip()

        variations.append(
            {
                "index": idx + 1,
                "trim_start_seconds": trim_sec,
                "style": variant_style,
                "summary": {
                    "trim_start_seconds": trim_sec,
                    "start_lyric": start_lyric,
                    "preset_name": preset_name,
                    "hook_text": hook_text,
                    "video_zoom": variant_style["video_zoom"],
                    "position_y": variant_style["position_y"],
                    "font": variant_style["font"],
                    "font_size": variant_style["font_size"],
                    "text_color": variant_style["text_color"],
                    "highlight_color": variant_style["highlight_color"],
                },
            }
        )

    return variations


def build_filter_complex(
    style: dict[str, Any] | None,
    render_fps: float | None = None,
    source_fps: float | None = None,
    output_size: tuple[int, int] | None = None,
    audio_offset: float | None = None,
    frame_size: tuple[int, int] | None = None,
) -> str:
    """Build the FFmpeg filter_complex string for zoom, textures, and RGBA lyric overlay.

    output_size fills the frame (scale up, then trim the overflow from the centre).
    audio_offset, when given, lines up input 2 (the song audio) with the clip.
    """
    cfg = {**DEFAULT_STYLE, **(style or {})}
    bg_filters: list[str] = []

    if output_size is not None:
        out_w, out_h = output_size
        bg_filters.append(
            f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={out_w}:{out_h},setsar=1"
        )

    zoom = _clamp_float(cfg.get("video_zoom", 1.0), 1.0, 1.5, 1.0)
    if zoom > 1.001:
        target_dims = output_size or frame_size
        if target_dims is not None:
            zw, zh = target_dims
            bg_filters.append(
                f"crop=iw/{zoom:.4f}:ih/{zoom:.4f}:(iw-ow)/2:(ih-oh)/2,"
                f"scale={int(zw)}:{int(zh)}:flags=lanczos"
            )
        else:
            bg_filters.append(
                f"crop=iw/{zoom:.4f}:ih/{zoom:.4f}:(iw-ow)/2:(ih-oh)/2,"
                f"scale=trunc(iw*{zoom:.4f}/2)*2:trunc(ih*{zoom:.4f}/2)*2:flags=lanczos"
            )

    if render_fps is not None and source_fps is not None and source_fps > render_fps + 0.01:
        bg_filters.append(f"fps={render_fps:.6f}")

    color_grade = str(cfg.get("color_grade", "none")).strip().lower()
    grade_expr = COLOR_GRADE_FILTERS.get(color_grade, "")
    if grade_expr:
        bg_filters.append(grade_expr)

    dim = _clamp_float(cfg.get("texture_dim", 0), 0.0, 100.0, 0.0)
    if dim > 0:
        bg_filters.append(f"eq=brightness=-{dim * 0.0035:.3f}")

    vignette = _clamp_float(cfg.get("texture_vignette", 0), 0.0, 100.0, 0.0)
    if vignette > 0:
        angle = 0.25 + (vignette / 100.0) * 1.15
        bg_filters.append(f"vignette=angle={angle:.3f}")

    grain = _clamp_float(cfg.get("texture_grain", 0), 0.0, 100.0, 0.0)
    if grain > 0:
        strength = max(1, int(grain * 0.35))
        bg_filters.append(f"noise=alls={strength}:allf=t+u")

    if bg_filters:
        bg_chain = f"[0:v]{','.join(bg_filters)}[bg]"
    else:
        bg_chain = "[0:v]null[bg]"

    graph = f"{bg_chain};[bg][1:v]overlay=0:0:shortest=1,format=yuv420p[outv]"
    if audio_offset is not None:
        if audio_offset >= 0:
            # The clip starts partway into the song: skip ahead in the song audio.
            graph += f";[2:a]atrim=start={audio_offset:.6f},asetpts=PTS-STARTPTS[aout]"
        else:
            # The clip starts before the song does: wait before the song comes in.
            delay_ms = int(round(-audio_offset * 1000))
            graph += f";[2:a]adelay={delay_ms}:all=1[aout]"
    return graph


def render_video_with_lyrics(
    video_path: Path,
    output_path: Path,
    words: list[dict[str, Any]],
    lyric_lines: list[dict[str, Any]] | None,
    offset_seconds: float,
    style: dict[str, Any] | None,
    progress_callback: Callable[[int], None] | None = None,
    output_frame: str = "original",
    quality: str = "1080",
    audio_path: Path | None = None,
    trim_start_seconds: float = 0.0,
    trim_end_seconds: float | None = None,
) -> Path:
    """Render an MP4 with burned-in styled lyrics and optional video textures.

    output_frame/quality pick the exported shape and size (see OUTPUT_FRAMES).
    audio_path swaps the clip's own sound for that audio, starting at the
    clip's place in the song (offset_seconds).
    trim_start_seconds skips the first N seconds of the clip while keeping
    lyrics and replacement song audio in sync.
    """
    video_path = Path(video_path)
    output_path = Path(output_path)
    if not video_path.is_file():
        raise FileNotFoundError(f"Source video not found: {video_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    cfg = {**DEFAULT_STYLE, **(style or {})}
    meta = probe_video(video_path)
    width, height = output_dimensions(meta["width"], meta["height"], output_frame, quality)
    resize = (width, height) != (meta["width"], meta["height"])
    if audio_path is not None:
        audio_path = Path(audio_path)
        if not audio_path.is_file():
            raise FileNotFoundError(f"Song audio not found: {audio_path}")
    fps: float = meta["fps"]
    source_fps: float = meta["source_fps"]
    duration: float = meta["duration"]
    has_audio: bool = meta["has_audio"]

    trim_start = _clamp_float(trim_start_seconds, 0.0, max(0.0, duration - 0.5), 0.0)
    has_trim_end = False
    if trim_end_seconds is not None:
        clamped_end = _clamp_float(trim_end_seconds, trim_start + 0.5, duration, duration)
        effective_duration = max(0.5, clamped_end - trim_start)
        has_trim_end = clamped_end < duration - 0.02
    else:
        effective_duration = max(0.5, duration - trim_start)

    groups = build_display_groups(words, lyric_lines, cfg)
    filter_complex = build_filter_complex(
        cfg,
        render_fps=fps,
        source_fps=source_fps,
        output_size=(width, height) if resize else None,
        audio_offset=(float(offset_seconds) + trim_start) if audio_path is not None else None,
        frame_size=(width, height),
    )

    ffmpeg = _find_binary("ffmpeg")
    cmd = [ffmpeg, "-y"]
    if trim_start > 0.0:
        cmd.extend(["-ss", f"{trim_start:.3f}"])
    cmd.extend([
        "-i", str(video_path),
        "-f", "rawvideo",
        "-pix_fmt", "rgba",
        "-s", f"{width}x{height}",
        "-r", f"{fps:.6f}",
        "-i", "pipe:0",
    ])
    if audio_path is not None:
        cmd.extend(["-i", str(audio_path)])
    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-map", "[aout]" if audio_path is not None else "0:a?",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "19",
        "-movflags", "+faststart",
    ])
    if audio_path is not None or has_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "256k" if audio_path is not None else "192k"])
    if audio_path is not None or has_trim_end:
        # Never let the song or clip run past the trimmed end.
        cmd.extend(["-t", f"{effective_duration:.3f}"])
    cmd.append(str(output_path))

    total_frames = max(1, int(math.ceil(effective_duration * fps)))
    empty_frame = b"\x00" * (width * height * 4)
    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

    if progress_callback is not None:
        progress_callback(0)

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    last_key: tuple[Any, ...] | None = None
    last_bytes: bytes = empty_frame
    last_reported_pct = 0
    broken_pipe = False

    try:
        assert proc.stdin is not None
        for frame_idx in range(total_frames):
            clip_time = frame_idx / fps
            song_time = clip_time + float(offset_seconds) + trim_start
            state_key = _overlay_state_key(song_time, groups, cfg, clip_time=clip_time)

            if state_key == ("empty",):
                frame_bytes = empty_frame
            elif state_key == last_key:
                frame_bytes = last_bytes
            else:
                img = render_overlay_frame(width, height, song_time, groups, cfg, font_cache, clip_time=clip_time)
                frame_bytes = img.tobytes()
                last_key = state_key
                last_bytes = frame_bytes

            try:
                proc.stdin.write(frame_bytes)
            except BrokenPipeError:
                broken_pipe = True
                break

            if progress_callback is not None:
                pct = min(98, int(((frame_idx + 1) * 98) / total_frames))
                if pct > last_reported_pct:
                    last_reported_pct = pct
                    progress_callback(pct)
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass

    stderr_bytes = b""
    if proc.stderr is not None:
        try:
            stderr_bytes = proc.stderr.read()
        finally:
            proc.stderr.close()
    returncode = proc.wait()
    if returncode != 0:
        err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        tail = "\n".join(err_text.splitlines()[-12:])
        raise RuntimeError(f"FFmpeg render failed (exit {returncode}): {tail}")
    if broken_pipe and not output_path.is_file():
        raise RuntimeError("FFmpeg closed the overlay pipe unexpectedly before producing output.")

    if progress_callback is not None and last_reported_pct < 100:
        progress_callback(100)

    return output_path


class RenderJobManager:
    """Thread-safe background job queue for single or batch MP4 lyric renders."""

    def __init__(self, max_workers: int = 2) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._futures: dict[str, concurrent.futures.Future[Path]] = {}
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=max(1, int(max_workers)),
            thread_name_prefix="lyric-render",
        )

    def submit_job(
        self,
        video_path: Path | str,
        output_path: Path | str,
        words: list[dict[str, Any]],
        lyric_lines: list[dict[str, Any]] | None = None,
        offset_seconds: float = 0.0,
        style: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        output_frame: str = "original",
        quality: str = "1080",
        audio_path: Path | str | None = None,
        trim_start_seconds: float = 0.0,
        trim_end_seconds: float | None = None,
    ) -> str:
        """Enqueue a video render job and return its unique job_id."""
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        record: dict[str, Any] = {
            "id": job_id,
            "status": "queued",
            "progress": 0,
            "video_path": str(video_path),
            "output_path": str(output_path),
            "error": None,
            "created_at": now,
            "updated_at": now,
            "metadata": dict(metadata) if metadata else {},
        }

        with self._lock:
            self._jobs[job_id] = record

        def _update(status: str | None = None, progress: int | None = None, error: str | None = None) -> None:
            with self._lock:
                job = self._jobs[job_id]
                if status is not None:
                    job["status"] = status
                if progress is not None:
                    job["progress"] = max(0, min(100, int(progress)))
                if error is not None:
                    job["error"] = error
                job["updated_at"] = time.time()

        def _runner() -> Path:
            _update(status="running", progress=0)
            try:
                result_path = render_video_with_lyrics(
                    video_path=Path(video_path),
                    output_path=Path(output_path),
                    words=words,
                    lyric_lines=lyric_lines,
                    offset_seconds=offset_seconds,
                    style=style,
                    progress_callback=lambda pct: _update(progress=pct),
                    output_frame=output_frame,
                    quality=quality,
                    audio_path=Path(audio_path) if audio_path else None,
                    trim_start_seconds=trim_start_seconds,
                    trim_end_seconds=trim_end_seconds,
                )
                _update(status="completed", progress=100)
                return result_path
            except Exception as exc:
                _update(status="failed", error=str(exc))
                raise

        future = self._executor.submit(_runner)
        with self._lock:
            self._futures[job_id] = future
        return job_id

    def submit_batch(self, jobs: list[dict[str, Any]]) -> list[str]:
        """Enqueue multiple render jobs and return their job IDs in order."""
        return [
            self.submit_job(
                video_path=item["video_path"],
                output_path=item["output_path"],
                words=item["words"],
                lyric_lines=item.get("lyric_lines"),
                offset_seconds=float(item.get("offset_seconds", 0.0)),
                style=item.get("style"),
                metadata=item.get("metadata"),
                output_frame=str(item.get("output_frame", "original")),
                quality=str(item.get("quality", "1080")),
                audio_path=item.get("audio_path"),
                trim_start_seconds=float(item.get("trim_start_seconds", 0.0)),
                trim_end_seconds=float(item["trim_end_seconds"]) if item.get("trim_end_seconds") is not None else None,
            )
            for item in jobs
        ]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        """Return a snapshot dict for job_id, or None if unknown."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            return {**job, "metadata": dict(job["metadata"])}

    def list_jobs(self) -> list[dict[str, Any]]:
        """Return snapshots of all known jobs."""
        with self._lock:
            return [{**job, "metadata": dict(job["metadata"])} for job in self._jobs.values()]

    def wait_for_job(self, job_id: str, timeout: float | None = None) -> dict[str, Any] | None:
        """Block until job_id finishes (or timeout) and return its snapshot."""
        with self._lock:
            future = self._futures.get(job_id)
        if future is not None:
            try:
                future.result(timeout=timeout)
            except Exception:
                pass
        return self.get_job(job_id)

    def shutdown(self, wait: bool = True) -> None:
        """Shut down the background worker pool."""
        self._executor.shutdown(wait=wait)
