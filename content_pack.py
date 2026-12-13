#!/usr/bin/env python3
"""Turn one song's lyric timing into a ready-to-import Final Cut Pro content pack.

One song becomes one FCPXML file holding several projects: the full song
(vertical and horizontal) plus short hook clips in more than one text style,
all with the song audio already on the timeline. Styles are typographic
presets (for example lime "brat"-style or white "reel"-style text).

Inputs it understands: timing CSV (from the timing window), aligner JSON
(optionally wrapped in RTF), and LRC files.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zlib
from collections import Counter
from dataclasses import dataclass, field, replace
from fractions import Fraction
from html import escape
from pathlib import Path

import lyric_fcpxml
from lyric_fcpxml import WordTiming


AUDIO_EXTENSIONS = (".wav", ".aif", ".aiff", ".m4a", ".mp3", ".flac", ".caf")
TIMING_EXTENSIONS = (".csv", ".json", ".rtf", ".lrc")
BASIC_TITLE_UID = ".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"
LRC_LINE_RE = re.compile(r"^\s*((?:\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\])+)(.*)$")
LRC_STAMP_RE = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")
FONT_DIRS = (
    Path("/System/Library/Fonts/Supplemental"),
    Path("/System/Library/Fonts"),
    Path("/Library/Fonts"),
    Path.home() / "Library/Fonts",
)


# --------------------------------------------------------------------------
# Style presets
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Style:
    name: str
    font: str = "Arial Narrow"
    font_face: str = "Regular"
    text_color: str = "#000000"
    background: str | None = "#8ACE00"  # None = leave a gap for your own footage
    size: float = 130.0  # font size for "build" and "line" modes, in pixels
    word_size: float = 210.0  # font size for "word" mode
    case: str = "lower"  # lower | upper | asis
    stretch: float = 1.0  # horizontal stretch of each title (1 = none)
    shadow: bool = False
    extra_text_attrs: dict[str, str] = field(default_factory=dict)
    title_uid: str = BASIC_TITLE_UID
    title_name: str = "Basic Title"
    filters: tuple[tuple[str, str, str], ...] = ()  # (effect uid, effect name, filter xml)


PRESETS: dict[str, Style] = {
    # Lime background, black lowercase Arial Narrow (the album-cover look).
    "brat": Style("brat"),
    # Black text on white (the "deluxe" variant).
    "deluxe": Style("deluxe", background="#FFFFFF"),
    # White lowercase text over your own footage, like the reference reel.
    "reel": Style("reel", text_color="#FFFFFF", background=None, size=105.0, word_size=170.0, shadow=True),
    # White text on black.
    "noir": Style("noir", text_color="#FFFFFF", background="#000000"),
    # Black text on hot pink.
    "pop": Style("pop", background="#FF5CA8"),
    # Black capitals on yellow, like a poster.
    "poster": Style("poster", case="upper", background="#FFE14D"),
}


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    match = HEX_RE.match(value.strip())
    if not match:
        raise ValueError(f"Colour must look like #8ACE00, got {value!r}.")
    raw = match.group(1)
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def hex_to_fcp(value: str) -> str:
    r, g, b = hex_to_rgb(value)
    return f"{r / 255:.4g} {g / 255:.4g} {b / 255:.4g} 1"


def apply_case(text: str, case: str) -> str:
    if case == "lower":
        return text.lower()
    if case == "upper":
        return text.upper()
    return text


# --------------------------------------------------------------------------
# Text measurement (reads advance widths straight from the font file)
# --------------------------------------------------------------------------


class FontMetrics:
    """Minimal TrueType reader: per-character advance widths."""

    def __init__(self, path: Path | None):
        self.path = path
        self.units_per_em = 1000
        self.advances: list[int] = []
        self.cmap: dict[int, int] = {}
        if path is not None:
            try:
                self._load(path.read_bytes())
            except (OSError, struct.error, KeyError, ValueError):
                self.advances, self.cmap = [], {}

    def _load(self, data: bytes) -> None:
        num_tables = struct.unpack(">H", data[4:6])[0]
        tables: dict[str, tuple[int, int]] = {}
        for i in range(num_tables):
            tag, _check, offset, length = struct.unpack(">4sIII", data[12 + 16 * i: 28 + 16 * i])
            tables[tag.decode("latin-1")] = (offset, length)
        head = tables["head"][0]
        self.units_per_em = struct.unpack(">H", data[head + 18: head + 20])[0]
        hhea = tables["hhea"][0]
        metric_count = struct.unpack(">H", data[hhea + 34: hhea + 36])[0]
        hmtx = tables["hmtx"][0]
        self.advances = [
            struct.unpack(">H", data[hmtx + 4 * i: hmtx + 4 * i + 2])[0] for i in range(metric_count)
        ]
        cmap = tables["cmap"][0]
        sub_count = struct.unpack(">H", data[cmap + 2: cmap + 4])[0]
        best: tuple[int, int] | None = None
        for i in range(sub_count):
            platform, encoding, offset = struct.unpack(">HHI", data[cmap + 4 + 8 * i: cmap + 12 + 8 * i])
            fmt = struct.unpack(">H", data[cmap + offset: cmap + offset + 2])[0]
            if (platform, fmt) in {(3, 12), (0, 12)}:
                best = (cmap + offset, 12)
                break
            if (platform == 3 and encoding == 1 or platform == 0) and fmt == 4 and best is None:
                best = (cmap + offset, 4)
        if best is None:
            raise ValueError("No usable cmap")
        start, fmt = best
        if fmt == 4:
            seg_x2 = struct.unpack(">H", data[start + 6: start + 8])[0]
            segs = seg_x2 // 2
            ends_at = start + 14
            starts_at = ends_at + seg_x2 + 2
            deltas_at = starts_at + seg_x2
            ranges_at = deltas_at + seg_x2
            for s in range(segs):
                end = struct.unpack(">H", data[ends_at + 2 * s: ends_at + 2 * s + 2])[0]
                begin = struct.unpack(">H", data[starts_at + 2 * s: starts_at + 2 * s + 2])[0]
                delta = struct.unpack(">h", data[deltas_at + 2 * s: deltas_at + 2 * s + 2])[0]
                range_offset = struct.unpack(">H", data[ranges_at + 2 * s: ranges_at + 2 * s + 2])[0]
                for code in range(begin, min(end, 0xFFFE) + 1):
                    if range_offset == 0:
                        glyph = (code + delta) & 0xFFFF
                    else:
                        at = ranges_at + 2 * s + range_offset + 2 * (code - begin)
                        glyph = struct.unpack(">H", data[at: at + 2])[0]
                        if glyph:
                            glyph = (glyph + delta) & 0xFFFF
                    if glyph:
                        self.cmap[code] = glyph
        else:
            groups = struct.unpack(">I", data[start + 12: start + 16])[0]
            for g in range(groups):
                begin, end, glyph = struct.unpack(">III", data[start + 16 + 12 * g: start + 28 + 12 * g])
                for code in range(begin, min(end, begin + 0x3000) + 1):
                    self.cmap[code] = glyph + code - begin

    def width(self, text: str, size: float) -> float:
        if not self.advances:
            return len(text) * 0.45 * size  # rough fallback for narrow fonts
        total = 0
        fallback = self.units_per_em // 2
        for char in unicodedata.normalize("NFC", text):
            glyph = self.cmap.get(ord(char))
            if glyph is None:
                total += fallback
            else:
                total += self.advances[min(glyph, len(self.advances) - 1)]
        return total / self.units_per_em * size


def find_font_file(font: str, face: str = "Regular") -> Path | None:
    names = [f"{font} {face}", font] if face and face != "Regular" else [font]
    for directory in FONT_DIRS:
        for name in names:
            candidate = directory / f"{name}.ttf"
            if candidate.is_file():
                return candidate
    return None


# --------------------------------------------------------------------------
# Loading timing files into lyric lines
# --------------------------------------------------------------------------


Line = list[WordTiming]


def _words_to_line(words: list[tuple[str, float, float]], start_index: int) -> Line:
    line: Line = []
    for word, start, end in words:
        if not word.strip():
            continue
        line.append(WordTiming(start_index + len(line), word.strip(), float(start), max(float(start), float(end))))
    return line


def read_text_maybe_rtf(path: Path) -> str:
    if path.suffix.lower() != ".rtf":
        return path.read_text(encoding="utf-8")
    if shutil.which("textutil"):
        result = subprocess.run(
            ["textutil", "-convert", "txt", "-stdout", str(path)],
            capture_output=True, text=True, check=True,
        )
        return result.stdout
    raw = path.read_text(encoding="utf-8", errors="replace")
    raw = re.sub(r"\\[a-z]+-?\d* ?|[{}]", "", raw.replace("\\{", "\0L").replace("\\}", "\0R"))
    return raw.replace("\0L", "{").replace("\0R", "}").replace("\\\n", "\n")


def lines_from_aligner_json(data: object) -> list[Line]:
    """Accepts {result: {segments: [{words: [...]}, ...]}} or a flat word list."""
    segments = None
    if isinstance(data, dict):
        result = data.get("result", data)
        if isinstance(result, dict):
            segments = result.get("segments")
            if segments is None and isinstance(result.get("words"), list):
                segments = [{"words": result["words"]}]
    elif isinstance(data, list):
        if data and isinstance(data[0], dict) and "words" in data[0]:
            segments = data
        else:
            segments = [{"words": data}]
    if not isinstance(segments, list):
        raise ValueError("JSON does not contain timed segments or words.")
    lines: list[Line] = []
    index = 1
    for segment in segments:
        words = segment.get("words") if isinstance(segment, dict) else None
        if not words and isinstance(segment, dict) and "text" in segment:
            words = [{"word": segment["text"], "start": segment["start"], "end": segment["end"]}]
        triples = []
        for w in words or []:
            text = str(w.get("word", w.get("text", "")))
            if "start" not in w or "end" not in w:
                raise ValueError("Every JSON word needs start and end times.")
            triples.append((text, float(w["start"]), float(w["end"])))
        line = _words_to_line(triples, index)
        if line:
            lines.append(line)
            index += len(line)
    return lines


def parse_lrc(text: str) -> list[tuple[float, str]]:
    entries: list[tuple[float, str]] = []
    for raw in text.splitlines():
        match = LRC_LINE_RE.match(raw)
        if not match:
            continue
        lyric = match.group(2).strip()
        for stamp in LRC_STAMP_RE.finditer(match.group(1)):
            minutes, seconds, frac = stamp.groups()
            value = int(minutes) * 60 + int(seconds) + (int(frac) / (10 ** len(frac)) if frac else 0.0)
            entries.append((value, lyric))
    entries.sort(key=lambda item: item[0])
    return entries


def lines_from_lrc(text: str) -> list[Line]:
    """LRC only has line starts; word times are spread evenly (an estimate)."""
    entries = parse_lrc(text)
    lines: list[Line] = []
    index = 1
    for position, (start, lyric) in enumerate(entries):
        words = lyric.split()
        if not words:
            continue
        natural = 0.32 * len(words) + 0.4
        next_start = entries[position + 1][0] if position + 1 < len(entries) else start + natural
        span = max(0.1 * len(words), min(next_start - start, natural))
        weights = [max(len(w), 2) for w in words]
        total = sum(weights)
        cursor = start
        triples = []
        for word, weight in zip(words, weights):
            length = span * weight / total
            triples.append((word, cursor, cursor + length))
            cursor += length
        line = _words_to_line(triples, index)
        lines.append(line)
        index += len(line)
    return lines


def lines_from_flat_words(words: list[WordTiming], lyrics_text: str | None = None) -> list[Line]:
    if lyrics_text and lyrics_text.strip():
        lyric_lines = lyric_fcpxml.lyric_lines_from_text(lyrics_text)
        if sum(len(line.words) for line in lyric_lines) == len(words):
            lines: list[Line] = []
            cursor = 0
            for lyric_line in lyric_lines:
                lines.append(words[cursor: cursor + len(lyric_line.words)])
                cursor += len(lyric_line.words)
            return lines
        print("warning: lyrics word count does not match the timing; splitting lines by pauses.", file=sys.stderr)
    lines = []
    current: Line = []
    for word in words:
        if current and (word.start - current[-1].end > 0.6 or len(current) >= 6):
            lines.append(current)
            current = []
        current.append(word)
    if current:
        lines.append(current)
    return lines


def load_lines(timing_path: Path, lyrics_text: str | None = None) -> tuple[list[Line], list[str]]:
    """Return lyric lines and human-readable notes about the source."""
    suffix = timing_path.suffix.lower()
    notes: list[str] = []
    if suffix == ".csv":
        words = lyric_fcpxml.read_timings_csv(timing_path)
        lines = lines_from_flat_words(words, lyrics_text)
    elif suffix in {".json", ".rtf"}:
        text = read_text_maybe_rtf(timing_path)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{timing_path.name} is not readable JSON: {exc}") from exc
        lines = lines_from_aligner_json(data)
        if lyrics_text and lyrics_text.strip():
            flat = [w for line in lines for w in line]
            lines = lines_from_flat_words(flat, lyrics_text)
    elif suffix == ".lrc":
        lines = lines_from_lrc(timing_path.read_text(encoding="utf-8"))
        notes.append("LRC files only time whole lines, so word timing inside each line is estimated.")
    else:
        raise ValueError(f"Unsupported timing file: {timing_path.name}")
    lines = [line for line in lines if line]
    if not lines:
        raise ValueError(f"{timing_path.name} has no timed lyrics.")
    return lines, notes


def check_timing(lines: list[Line], audio_seconds: float | None) -> list[str]:
    """Plain-language warnings when the timing looks wrong for the audio."""
    warnings: list[str] = []
    words = [w for line in lines for w in line]
    last_end = max(w.end for w in words)
    if audio_seconds and last_end > audio_seconds + 0.5:
        warnings.append(
            f"Lyrics run to {last_end:.1f} s but the audio is only {audio_seconds:.1f} s long."
        )
    if audio_seconds and audio_seconds > 60 and last_end < audio_seconds * 0.5:
        warnings.append(
            f"Lyrics stop at {last_end:.1f} s but the song is {audio_seconds:.1f} s long. "
            "The timing may be squeezed or belong to a different file."
        )
    sung = words[-1].end - words[0].start
    if len(words) >= 20 and sung > 0 and len(words) / sung > 6:
        warnings.append(
            f"About {len(words) / sung:.1f} words per second, which is faster than people sing. "
            "Check that the timing matches this audio."
        )
    return warnings


# --------------------------------------------------------------------------
# Audio
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class AudioInfo:
    path: Path
    seconds: float | None
    rate: int = 48000
    channels: int = 2


def probe_audio(path: Path) -> AudioInfo:
    seconds: float | None = None
    rate, channels = 48000, 2
    if shutil.which("afinfo"):
        try:
            out = subprocess.run(["afinfo", str(path)], capture_output=True, text=True, timeout=30).stdout
            if m := re.search(r"estimated duration:\s*([\d.]+)", out):
                seconds = float(m.group(1))
            if m := re.search(r"(\d+) ch,\s*(\d+) Hz", out):
                channels, rate = int(m.group(1)), int(m.group(2))
        except (OSError, subprocess.SubprocessError):
            pass
    if seconds is None and shutil.which("ffprobe"):
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                capture_output=True, text=True, timeout=30,
            ).stdout.strip()
            seconds = float(out) if out else None
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return AudioInfo(path, seconds, rate, channels)


# --------------------------------------------------------------------------
# Choosing hook clips
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Window:
    label: str
    first_line: int
    last_line: int
    start: float
    end: float


def normalize_line(line: Line) -> str:
    return " ".join(lyric_fcpxml.normalize_word(w.word) for w in line).strip()


def pick_hooks(
    lines: list[Line], count: int = 3, target: float = 20.0, max_length: float = 30.0,
    audio_seconds: float | None = None,
) -> list[Window]:
    """Best-guess hook windows: favour the most repeated lyric lines (likely the chorus)."""
    if count <= 0 or not lines:
        return []
    keys = [normalize_line(line) for line in lines]
    repeats = Counter(keys)
    candidates: list[tuple[float, Window]] = []
    for first in range(len(lines)):
        start = max(0.0, lines[first][0].start - 0.3)
        last = first
        while last + 1 < len(lines) and lines[last][-1].end - start < target:
            if lines[last + 1][-1].end + 0.6 - start > max_length:
                break
            last += 1
        end = lines[last][-1].end + 0.6
        if audio_seconds:
            end = min(end, audio_seconds)
        if end - start < min(8.0, target * 0.5):
            continue
        covered = keys[first: last + 1]
        score = sum(repeats[k] for k in covered) / len(covered)
        starts_block = first == 0 or repeats[keys[first - 1]] < repeats[keys[first]]
        score += 0.75 if starts_block and repeats[keys[first]] > 1 else 0.0
        candidates.append((score, Window("", first, last, start, end)))
    candidates.sort(key=lambda item: (-item[0], item[1].start))
    picked: list[Window] = []
    used_openers: set[str] = set()
    for score, window in candidates:
        opener = keys[window.first_line]
        overlaps = any(window.start < p.end and p.start < window.end for p in picked)
        if overlaps or opener in used_openers:
            continue
        picked.append(window)
        used_openers.add(opener)
        if len(picked) == count:
            break
    picked.sort(key=lambda w: w.start)
    return [replace(w, label=f"hook {i}") for i, w in enumerate(picked, start=1)]


# --------------------------------------------------------------------------
# Layout: what text is on screen, where, and when
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Canvas:
    name: str  # vertical | horizontal
    width: int
    height: int
    text_width: float  # widest a line of lyrics may be
    caption_y: float  # caption height above centre, in pixels
    scale: float  # multiplier on the style's font sizes


CANVASES = {
    # Text kept inside the area TikTok / Reels / Shorts buttons do not cover.
    "vertical": Canvas("vertical", 1080, 1920, 760.0, 590.0, 1.0),
    "horizontal": Canvas("horizontal", 1920, 1080, 1500.0, 400.0, 1.0),
}


@dataclass(frozen=True)
class Placed:
    text: str
    start: int  # frame
    end: int  # frame (exclusive)
    x: float  # pixels right of centre
    y: float  # pixels above centre
    size: float


def split_rows(widths: list[float], space: float, max_width: float) -> list[list[int]]:
    """Split a line's words into balanced rows that fit max_width."""
    total = sum(widths) + space * (len(widths) - 1)
    rows_needed = max(1, math.ceil(total / max_width))
    while True:
        target = total / rows_needed
        rows: list[list[int]] = [[]]
        row_width = 0.0
        for i, w in enumerate(widths):
            extra = w if not rows[-1] else space + w
            if rows[-1] and (row_width + extra > max_width or (row_width + extra > target * 1.15 and len(rows) < rows_needed)):
                rows.append([i])
                row_width = w
            else:
                rows[-1].append(i)
                row_width += extra
        if len(rows) <= rows_needed + 1 or rows_needed >= len(widths):
            return rows
        rows_needed += 1


class Layout:
    def __init__(self, style: Style, canvas: Canvas, fps: Fraction):
        self.style = style
        self.canvas = canvas
        self.fps = fps
        self.metrics = FontMetrics(find_font_file(style.font, style.font_face))

    def frame(self, seconds: float) -> int:
        return max(0, int(math.floor(seconds * float(self.fps) + 0.5)))

    def measure(self, text: str, size: float) -> float:
        return self.metrics.width(text, size) * self.style.stretch

    def fit_size(self, texts: list[str], size: float) -> float:
        widest = max((self.measure(t, size) for t in texts), default=0.0)
        if widest > self.canvas.text_width:
            size *= self.canvas.text_width / widest
        return size

    def hold_until(self, lines: list[Line], i: int) -> float:
        """Keep a line up until the next one starts, unless the pause is long."""
        last_end = lines[i][-1].end
        if i + 1 < len(lines):
            next_start = lines[i + 1][0].start
            if next_start - last_end <= 1.5:
                return max(last_end, next_start)
        return last_end + 0.6

    def place(self, lines: list[Line], mode: str, time_shift: float = 0.0) -> list[Placed]:
        placed: list[Placed] = []
        for i, line in enumerate(lines):
            line_end = self.hold_until(lines, i) - time_shift
            texts = [apply_case(w.word, self.style.case) for w in line]
            if mode == "word":
                placed.extend(self._place_words(line, texts, lines, i, time_shift))
            elif mode == "line":
                placed.extend(self._place_line(line, texts, line_end, time_shift))
            else:
                placed.extend(self._place_build(line, texts, line_end, time_shift))
        return [p for p in placed if p.end > p.start and p.end > 0]

    def _rows(self, texts: list[str], size: float) -> tuple[list[list[int]], list[float], float]:
        widths = [self.measure(t, size) for t in texts]
        space = self.measure(" ", size)
        return split_rows(widths, space, self.canvas.text_width), widths, space

    def _row_y(self, row: int, rows: int, size: float) -> float:
        pitch = size * 1.25
        return ((rows - 1) / 2 - row) * pitch

    def _place_words(self, line: Line, texts: list[str], lines: list[Line], i: int, shift: float) -> list[Placed]:
        out = []
        for j, (word, text) in enumerate(zip(line, texts)):
            size = self.fit_size([text], self.style.word_size * self.canvas.scale)
            if j + 1 < len(line):
                until = line[j + 1].start
            else:
                until = self.hold_until(lines, i)
            if until - word.end > 0.8:
                until = word.end + 0.4
            out.append(Placed(text, self.frame(word.start - shift), self.frame(until - shift), 0.0, 0.0, size))
        return out

    def _place_line(self, line: Line, texts: list[str], line_end: float, shift: float) -> list[Placed]:
        size = self.fit_size(texts, self.style.size * self.canvas.scale)
        rows, _w, _s = self._rows(texts, size)
        start = self.frame(line[0].start - shift)
        end = self.frame(line_end)
        return [
            Placed(" ".join(texts[k] for k in row), start, end, 0.0, self._row_y(r, len(rows), size), size)
            for r, row in enumerate(rows)
        ]

    def _place_build(self, line: Line, texts: list[str], line_end: float, shift: float) -> list[Placed]:
        """Words pop on one at a time and spread across a fixed-width box."""
        size = self.fit_size(texts, self.style.size * self.canvas.scale)
        rows, widths, space = self._rows(texts, size)
        natural = [sum(widths[k] for k in row) + space * (len(row) - 1) for row in rows]
        box = min(self.canvas.text_width, max(max(natural), self.canvas.text_width * 0.5 if len(line) > 1 else 0))
        left = -box / 2
        out: list[Placed] = []
        end_frame = self.frame(line_end)
        for r, row in enumerate(rows):
            y = self._row_y(r, len(rows), size)
            for visible in range(1, len(row) + 1):
                shown = row[:visible]
                seg_start = self.frame(line[row[visible - 1]].start - shift)
                if visible < len(row):
                    seg_end = self.frame(line[row[visible]].start - shift)
                else:
                    seg_end = end_frame
                if len(shown) == 1:
                    xs = [left + widths[shown[0]] / 2]
                else:
                    gap = (box - sum(widths[k] for k in shown)) / (len(shown) - 1)
                    xs, cursor = [], left
                    for k in shown:
                        xs.append(cursor + widths[k] / 2)
                        cursor += widths[k] + gap
                for k, x in zip(shown, xs):
                    word_start = max(seg_start, self.frame(line[k].start - shift))
                    out.append(Placed(texts[k], word_start, max(seg_end, word_start + 1), x, y, size))
        return merge_segments(out)


def merge_segments(items: list[Placed]) -> list[Placed]:
    """Join back-to-back pieces of the same word that did not move."""
    merged: list[Placed] = []
    for item in sorted(items, key=lambda p: (p.start, p.y, p.x)):
        for n, prev in enumerate(merged):
            if prev.text == item.text and prev.end == item.start and abs(prev.x - item.x) < 0.5 and abs(prev.y - item.y) < 0.5 and prev.size == item.size:
                merged[n] = replace(prev, end=item.end)
                break
        else:
            merged.append(item)
    return merged


# --------------------------------------------------------------------------
# Style sample: copy a look you built in Final Cut Pro
# --------------------------------------------------------------------------


def styles_from_sample(looks: tuple[Style, ...], sample: Path) -> tuple[Style, ...]:
    """Apply a style sample to every look.

    With several looks, each keeps its own text colour so it stays readable on
    its own background (white on noir, black on lime...).
    """
    styled = tuple(style_from_sample(look, sample) for look in looks)
    if len(looks) > 1:
        styled = tuple(replace(new, text_color=old.text_color) for new, old in zip(styled, looks))
    return styled


def style_from_sample(base: Style, sample: Path) -> Style:
    """Copy the first title's template, text style and effects from an FCPXML export.

    Build one title in Final Cut Pro the way you like (font, colour, blur,
    glow...), export it with File > Export XML, and every generated title
    copies that look.
    """
    try:
        root = ET.parse(sample).getroot()
    except ET.ParseError as exc:
        raise ValueError(f"{sample.name} is not valid FCPXML: {exc}") from exc
    effects = {e.get("id"): e for e in root.iter("effect")}
    title = next(root.iter("title"), None)
    if title is None:
        raise ValueError(f"{sample.name} has no title clip to copy a style from.")
    updates: dict[str, object] = {}
    template = effects.get(title.get("ref"))
    if template is not None and template.get("uid"):
        updates["title_uid"] = template.get("uid")
        updates["title_name"] = template.get("name") or "Title"
    style_el = next((ts for d in title.iter("text-style-def") for ts in d.iter("text-style")), None)
    if style_el is not None:
        attrs = dict(style_el.attrib)
        if "font" in attrs:
            updates["font"] = attrs.pop("font")
        if "fontFace" in attrs:
            updates["font_face"] = attrs.pop("fontFace")
        if "fontSize" in attrs:
            size = float(attrs.pop("fontSize"))
            updates["word_size"] = size * base.word_size / base.size
            updates["size"] = size
        if "fontColor" in attrs:
            parts = [float(v) for v in attrs.pop("fontColor").split()[:3]]
            updates["text_color"] = "#" + "".join(f"{round(max(0, min(1, v)) * 255):02X}" for v in parts)
        attrs.pop("alignment", None)
        attrs.pop("ref", None)
        updates["extra_text_attrs"] = attrs
        updates["shadow"] = False
    transform = title.find("adjust-transform")
    if transform is not None and transform.get("scale"):
        sx, _, sy = transform.get("scale").partition(" ")
        try:
            updates["stretch"] = float(sx) / float(sy or sx)
        except (ValueError, ZeroDivisionError):
            pass
    filters = []
    for flt in title.findall("filter-video"):
        effect = effects.get(flt.get("ref"))
        if effect is None or not effect.get("uid"):
            continue
        flt_copy = ET.fromstring(ET.tostring(flt))
        flt_copy.set("ref", "{REF}")
        filters.append((effect.get("uid"), effect.get("name") or "Effect", ET.tostring(flt_copy, encoding="unicode")))
    updates["filters"] = tuple(filters)
    return replace(base, **updates)


# --------------------------------------------------------------------------
# FCPXML writing
# --------------------------------------------------------------------------


def caption_rows(caption: str, style: Style, canvas: Canvas, size: float = 56.0) -> list[Placed]:
    """Wrap the top caption into centred rows that stay inside the safe width."""
    metrics = FontMetrics(find_font_file(style.font, style.font_face))
    words = caption.split()
    if not words:
        return []
    max_width = canvas.text_width
    widths = [metrics.width(w, size) * 1.08 for w in words]  # small margin for font differences
    while max(widths) > max_width:
        size *= 0.9
        widths = [metrics.width(w, size) * 1.08 for w in words]
    rows = split_rows(widths, metrics.width(" ", size) * 1.08, max_width)
    pitch = size * 1.2
    return [
        Placed(" ".join(words[k] for k in row), 0, 1, 0.0, canvas.caption_y - r * pitch, size)
        for r, row in enumerate(rows)
    ]


def fcp_time(frames: int, fps: Fraction) -> str:
    value = Fraction(frames) / fps
    return f"{value.numerator}/{value.denominator}s" if value.denominator != 1 else f"{value.numerator}s"


def write_solid_png(path: Path, width: int, height: int, colour: str) -> None:
    r, g, b = hex_to_rgb(colour)
    row = b"\x00" + bytes((r, g, b)) * width
    raw = zlib.compress(row * height, 9)

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


@dataclass
class ProjectSpec:
    name: str
    canvas: Canvas
    mode: str
    start: float  # seconds into the song
    end: float
    lines: list[Line]
    label: str = ""
    style: Style | None = None  # look for this project; None = the pack's main look
    caption: str | None = None  # top caption for this project (already filled in)


class PackWriter:
    """Builds one FCPXML document; every id is unique across the file."""

    def __init__(self, fps: Fraction):
        self.fps = fps
        self.resources: list[str] = []
        self.counter = 0
        self.formats: dict[str, str] = {}
        self.effect_ids: dict[str, str] = {}
        self.asset_ids: dict[Path, str] = {}
        self.events: list[tuple[str, list[str]]] = []

    def new_id(self, prefix: str = "r") -> str:
        self.counter += 1
        return f"{prefix}{self.counter}"

    def video_format(self, canvas: Canvas) -> str:
        if canvas.name not in self.formats:
            fid = self.new_id()
            frame = fcp_time(1, self.fps)
            rate = f"{float(self.fps):g}".replace(".", "")
            self.resources.append(
                f'<format id="{fid}" name="FFVideoFormat{canvas.height}p{rate}" frameDuration="{frame}" '
                f'width="{canvas.width}" height="{canvas.height}" colorSpace="1-1-1 (Rec. 709)"/>'
            )
            self.formats[canvas.name] = fid
        return self.formats[canvas.name]

    def still_format(self, canvas: Canvas) -> str:
        key = f"still-{canvas.name}"
        if key not in self.formats:
            fid = self.new_id()
            self.resources.append(
                f'<format id="{fid}" name="FFVideoFormatRateUndefined" width="{canvas.width}" '
                f'height="{canvas.height}" colorSpace="1-13-1"/>'
            )
            self.formats[key] = fid
        return self.formats[key]

    def effect(self, uid: str, name: str) -> str:
        if uid not in self.effect_ids:
            eid = self.new_id()
            self.resources.append(f'<effect id="{eid}" name="{escape(name, True)}" uid="{escape(uid, True)}"/>')
            self.effect_ids[uid] = eid
        return self.effect_ids[uid]

    def still_asset(self, path: Path, canvas: Canvas) -> str:
        if path not in self.asset_ids:
            aid = self.new_id()
            fmt = self.still_format(canvas)
            self.resources.append(
                f'<asset id="{aid}" name="{escape(path.stem, True)}" start="0s" duration="0s" hasVideo="1" '
                f'format="{fmt}" videoSources="1"><media-rep kind="original-media" '
                f'src="{escape(path.resolve().as_uri(), True)}"/></asset>'
            )
            self.asset_ids[path] = aid
        return self.asset_ids[path]

    def audio_asset(self, audio: AudioInfo, fallback_seconds: float) -> str:
        if audio.path not in self.asset_ids:
            aid = self.new_id()
            seconds = audio.seconds or fallback_seconds
            frames = int(math.ceil(seconds * float(self.fps)))
            self.resources.append(
                f'<asset id="{aid}" name="{escape(audio.path.stem, True)}" start="0s" duration="{fcp_time(frames, self.fps)}" '
                f'hasAudio="1" audioSources="1" audioChannels="{audio.channels}" audioRate="{audio.rate}">'
                f'<media-rep kind="original-media" src="{escape(audio.path.resolve().as_uri(), True)}"/></asset>'
            )
            self.asset_ids[audio.path] = aid
        return self.asset_ids[audio.path]

    def title_xml(self, item: Placed, style: Style, lane: int, canvas: Canvas, name_prefix: str = "") -> str:
        title_ref = self.effect(style.title_uid, style.title_name)
        ts_id = self.new_id("ts")
        attrs = {
            "font": style.font,
            "fontSize": f"{item.size:.0f}",
            "fontFace": style.font_face,
            "fontColor": hex_to_fcp(style.text_color),
            "alignment": "center",
        }
        if style.shadow:
            attrs.update({"shadowColor": "0 0 0 0.6", "shadowOffset": "0 0", "shadowBlurRadius": "12"})
        attrs.update(style.extra_text_attrs)
        attr_text = " ".join(f'{k}="{escape(str(v), True)}"' for k, v in attrs.items())
        # Position is a percentage of the frame height (Apple FCPXML spec).
        px = item.x / canvas.height * 100
        py = item.y / canvas.height * 100
        filters = "".join(
            xml.replace('ref="{REF}"', f'ref="{self.effect(uid, name)}"') for uid, name, xml in style.filters
        )
        label = escape(f"{name_prefix}{item.text}", True)
        return (
            f'<title ref="{title_ref}" lane="{lane}" offset="{fcp_time(item.start, self.fps)}" name="{label}" '
            f'start="0s" duration="{fcp_time(item.end - item.start, self.fps)}">'
            f'<text><text-style ref="{ts_id}">{escape(item.text)}</text-style></text>'
            f'<text-style-def id="{ts_id}"><text-style {attr_text}/></text-style-def>'
            f'<adjust-transform position="{px:.4f} {py:.4f}" scale="{style.stretch:g} 1"/>'
            f"{filters}</title>"
        )

    def add_project(
        self, event: str, spec: ProjectSpec, style: Style, audio: AudioInfo | None,
        background: Path | None, caption: str | None,
    ) -> int:
        layout = Layout(style, spec.canvas, self.fps)
        start_frame = layout.frame(spec.start)
        duration = max(1, layout.frame(spec.end) - start_frame)
        placed = layout.place(spec.lines, spec.mode, time_shift=Fraction(start_frame) / self.fps)
        placed = [replace(p, end=min(p.end, duration)) for p in placed if p.start < duration]
        lanes: list[int] = []
        children: list[str] = []
        for item in sorted(placed, key=lambda p: (p.start, -p.y, p.x)):
            lane = next((n for n, free in enumerate(lanes) if free <= item.start), None)
            if lane is None:
                lanes.append(item.end)
                lane = len(lanes) - 1
            else:
                lanes[lane] = item.end
            children.append(self.title_xml(item, style, lane + 1, spec.canvas))
        if caption:
            cap_style = replace(
                style, font="Arial", font_face="Bold", stretch=1.0, filters=(), case="asis",
                extra_text_attrs={}, shadow=style.background is None,
                title_uid=BASIC_TITLE_UID, title_name="Basic Title",
            )
            for row in caption_rows(caption, cap_style, spec.canvas):
                children.append(self.title_xml(replace(row, end=duration), cap_style, len(lanes) + 1, spec.canvas, "caption: "))
                lanes.append(duration)
        if audio is not None:
            aid = self.audio_asset(audio, spec.end + 1)
            children.append(
                f'<asset-clip ref="{aid}" lane="-1" offset="0s" name="{escape(audio.path.stem, True)}" '
                f'start="{fcp_time(start_frame, self.fps)}" duration="{fcp_time(duration, self.fps)}" audioRole="music"/>'
            )
        dur = fcp_time(duration, self.fps)
        body = "".join(children)
        if background is not None:
            bid = self.still_asset(background, spec.canvas)
            spine = f'<video ref="{bid}" offset="0s" name="Background" start="0s" duration="{dur}">{body}</video>'
        else:
            spine = f'<gap name="Drop footage here" offset="0s" start="0s" duration="{dur}">{body}</gap>'
        fmt = self.video_format(spec.canvas)
        project = (
            f'<project name="{escape(spec.name, True)}"><sequence format="{fmt}" duration="{dur}" tcStart="0s" '
            f'tcFormat="NDF" audioLayout="stereo" audioRate="48k"><spine>{spine}</spine></sequence></project>'
        )
        for name, projects in self.events:
            if name == event:
                projects.append(project)
                break
        else:
            self.events.append((event, [project]))
        return len(placed)

    def xml(self) -> str:
        resources = "\n    ".join(self.resources)
        events = "\n    ".join(
            f'<event name="{escape(name, True)}">\n      ' + "\n      ".join(projects) + "\n    </event>"
            for name, projects in self.events
        )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.10">\n'
            f"  <resources>\n    {resources}\n  </resources>\n  <library>\n    {events}\n  </library>\n</fcpxml>\n"
        )


# --------------------------------------------------------------------------
# Building a pack
# --------------------------------------------------------------------------


@dataclass
class PackOptions:
    style: Style
    modes: tuple[str, ...] = ("build", "word")
    hooks: int = 3
    hook_length: float = 20.0
    horizontal: bool = True
    caption: str | None = None
    fps: Fraction = Fraction(30)
    looks: tuple[Style, ...] = ()  # empty = just `style`; the first look is the main one
    captions: tuple[str, ...] = ()  # a bank of captions that take turns across clips
    hook_lengths: tuple[float, ...] = ()  # empty = just `hook_length`
    max_projects: int | None = None  # refuse to build more clips than this


@dataclass
class Song:
    name: str
    audio: Path
    timing: Path
    lyrics_text: str | None = None
    caption: str | None = None
    captions: tuple[str, ...] = ()


@dataclass
class PackResult:
    folder: Path
    fcpxml: Path
    projects: list[dict[str, object]]
    warnings: list[str]
    notes_path: Path


MODE_LABELS = {"build": "words build up", "word": "one word", "line": "full lines"}


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[/:\\]+", "-", value).strip().strip(".")
    return cleaned or "Song"


def lines_in_window(lines: list[Line], first: int, last: int) -> list[Line]:
    return lines[first: last + 1]


CAPTION_MAX_CHARS = 200


def pack_looks(options: PackOptions) -> tuple[Style, ...]:
    """The looks to build, without repeats. The first one is the main look."""
    looks: list[Style] = []
    for look in options.looks or (options.style,):
        if all(look.name != other.name for other in looks):
            looks.append(look)
    return tuple(looks)


def caption_bank(song: Song, options: PackOptions) -> tuple[str, ...]:
    """Captions to rotate through. A song's own captions win over the pack's."""
    for bank in (
        song.captions, (song.caption,) if song.caption else (),
        options.captions, (options.caption,) if options.caption else (),
    ):
        cleaned = tuple(c.strip() for c in bank if c and c.strip())
        if cleaned:
            return cleaned
    return ()


def fill_caption(caption: str, lines: list[Line]) -> str | None:
    """Swap {line} for the clip's first lyric line (lowercase) and keep it short."""
    first = " ".join(w.word for w in lines[0]).lower() if lines else ""
    text = caption.replace("{line}", first).strip()[:CAPTION_MAX_CHARS].strip()
    return text or None


def ascii_part(value: str) -> str:
    return re.sub(r"[/:\\]+", "-", value.encode("ascii", "ignore").decode("ascii")).strip() or "look"


def hook_windows(lines: list[Line], audio: AudioInfo, options: PackOptions) -> list[Window]:
    """Hook windows for every requested length, skipping repeats of the same lines."""
    lengths: list[float] = []
    for length in options.hook_lengths or (options.hook_length,):
        if length not in lengths:
            lengths.append(length)
    windows: list[Window] = []
    seen: set[tuple[int, int]] = set()
    for length in lengths:
        found = pick_hooks(lines, options.hooks, length, max(length + 10, 30.0), audio.seconds)
        number = 0
        for window in found:
            if (window.first_line, window.last_line) in seen:
                continue
            seen.add((window.first_line, window.last_line))
            number += 1
            label = f"hook {number} {length:g}s" if len(lengths) > 1 else f"hook {number}"
            windows.append(replace(window, label=label))
    return windows


def plan_projects(song: Song, lines: list[Line], audio: AudioInfo, options: PackOptions) -> list[ProjectSpec]:
    vertical, horizontal = CANVASES["vertical"], CANVASES["horizontal"]
    last_end = max(w.end for line in lines for w in line)
    song_end = audio.seconds or (last_end + 2.0)
    looks = pack_looks(options)
    bank = caption_bank(song, options)
    main = looks[0]
    specs = [
        ProjectSpec(
            f"{song.name} - full song - vertical", vertical, options.modes[0], 0.0, song_end, lines, "full",
            main, fill_caption(bank[0], lines) if bank else None,
        )
    ]
    if options.horizontal:
        specs.append(
            ProjectSpec(f"{song.name} - full song - horizontal", horizontal, "line", 0.0, song_end, lines, "full", main)
        )
    taken = {spec.name for spec in specs}
    for hook_index, window in enumerate(hook_windows(lines, audio, options)):
        clip_lines = lines_in_window(lines, window.first_line, window.last_line)
        for look_index, look in enumerate(looks):
            for mode_index, mode in enumerate(options.modes):
                # Shift by hook, look and mode so no caption sticks to one text style or look.
                turn = hook_index + look_index + mode_index
                name = f"{song.name} - {window.label} - {MODE_LABELS.get(mode, mode)}"
                if len(looks) > 1:
                    name += f" - {ascii_part(look.name)}"
                unique, n = name, 2
                while unique in taken:
                    unique, n = f"{name} {n}", n + 1
                taken.add(unique)
                specs.append(
                    ProjectSpec(
                        unique, vertical, mode, window.start, window.end, clip_lines, window.label,
                        look, fill_caption(bank[turn % len(bank)], clip_lines) if bank else None,
                    )
                )
    return specs


def fmt_clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def write_notes(path: Path, song: Song, specs: list[ProjectSpec], warnings: list[str], style: Style) -> None:
    styles = [spec.style or style for spec in specs]
    look_names = list(dict.fromkeys(st.name for st in styles))
    captions = {spec.caption for spec in specs if spec.caption}
    variants = len(look_names) > 1 or len(captions) > 1
    footage = any(st.background is None for st in styles)
    solid = any(st.background is not None for st in styles)
    out = [f"# {song.name} - content pack", ""]
    if warnings:
        out += ["## Check first", ""] + [f"- {w}" for w in warnings] + [""]
    out += [
        "## In Final Cut Pro",
        "",
        f"1. Double-click `{safe_name(song.name)} content.fcpxml` (or File > Import > XML).",
        "2. Open the new event. Every clip below is its own project, with the song already on it.",
        "3. Play one project to check timing.",
    ]
    step = 4
    if footage:
        out.append(f"{step}. Each footage project sits on a gap named \"Drop footage here\". Drag your footage onto it and choose Replace. The words stay on top.")
        step += 1
    if solid:
        out.append(f"{step}. To add blur or glow: style one title, File > Export XML, then run the pack again with that file as the style sample.")
        step += 1
    out += [
        f"{step}. Select all the vertical projects, then File > Share to export them in one go.",
        "",
        "## Projects",
        "",
    ]
    if variants:
        out += [
            "| Project | From | Length | First line | Look | Caption | Export as |",
            "|---|---|---|---|---|---|---|",
        ]
    else:
        out += [
            "| Project | From | Length | First line | Export as |",
            "|---|---|---|---|---|",
        ]
    for spec, spec_style in zip(specs, styles):
        first = " ".join(w.word for w in spec.lines[0]) if spec.lines else ""
        file_name = safe_name(spec.name).replace(" ", "_").lower() + ".mp4"
        if variants:
            caption = (spec.caption or "").replace("|", "/").replace("\n", " ")
            out.append(
                f"| {spec.name} | {fmt_clock(spec.start)} | {spec.end - spec.start:.0f} s | {first} "
                f"| {spec_style.name} | {caption} | `{file_name}` |"
            )
        else:
            out.append(
                f"| {spec.name} | {fmt_clock(spec.start)} | {spec.end - spec.start:.0f} s | {first} | `{file_name}` |"
            )
    out += [
        "",
        "## Posting ideas",
        "",
        "- Post the hook clips on different days; keep the one people watch to the end most.",
        "- Same clip, two text styles: post both and compare.",
        "- Hook clips are a best guess (the most repeated lyrics). Swap them if another part is stronger.",
    ]
    if variants:
        out.append("- Test one change at a time: same hook with a different look, or same look with a different caption. Keep whichever holds viewers longest.")
    out.append("")
    seen: set[str] = set()
    for spec in specs:
        if spec.label.startswith("hook") and spec.label not in seen:
            seen.add(spec.label)
            first = " ".join(w.word for w in spec.lines[0]).lower()
            out.append(f"- {spec.label} caption idea: \"{first}\"")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def build_pack(song: Song, options: PackOptions, out_root: Path, copy_audio: bool = True) -> PackResult:
    folder = out_root / safe_name(song.name)
    folder.mkdir(parents=True, exist_ok=True)
    audio_path = song.audio
    if copy_audio:
        media = folder / "media"
        media.mkdir(exist_ok=True)
        target = media / song.audio.name
        if song.audio.resolve() != target.resolve():
            shutil.copy2(song.audio, target)
        audio_path = target
    audio = probe_audio(audio_path)
    lines, notes = load_lines(song.timing, song.lyrics_text)
    warnings = notes + check_timing(lines, audio.seconds)
    style = pack_looks(options)[0]
    specs = plan_projects(song, lines, audio, options)
    if options.max_projects is not None and len(specs) > options.max_projects:
        raise ValueError(
            f"This would make {len(specs)} clips; the limit is {options.max_projects}. "
            "Pick fewer looks, hooks or lengths."
        )
    writer = PackWriter(options.fps)
    backgrounds: dict[tuple[str, str], Path] = {}
    main_colour = style.background.upper() if style.background else None
    project_rows = []
    for spec in specs:
        spec_style = spec.style or style
        background = None
        if spec_style.background:
            colour = spec_style.background.upper()
            key = (spec.canvas.name, colour)
            if key not in backgrounds:
                canvas = spec.canvas
                suffix = "" if colour == main_colour else f" {colour.lstrip('#')}"
                png = folder / "media" / f"background {canvas.width}x{canvas.height}{suffix}.png"
                png.parent.mkdir(exist_ok=True)
                write_solid_png(png, canvas.width, canvas.height, spec_style.background)
                backgrounds[key] = png
            background = backgrounds[key]
        count = writer.add_project(
            f"{song.name} content", spec, spec_style, audio, background,
            spec.caption if spec.canvas.name == "vertical" else None,
        )
        project_rows.append({
            "name": spec.name, "format": spec.canvas.name, "start": round(spec.start, 2),
            "length": round(spec.end - spec.start, 2), "titles": count,
        })
    fcpxml_path = folder / f"{safe_name(song.name)} content.fcpxml"
    fcpxml_path.write_text(writer.xml(), encoding="utf-8")
    flat_lines = [
        WordTiming(n, " ".join(w.word for w in line), line[0].start, line[-1].end)
        for n, line in enumerate(lines, start=1)
    ]
    (folder / f"{safe_name(song.name)} lyrics.srt").write_text(
        lyric_fcpxml.timings_to_srt(flat_lines), encoding="utf-8"
    )
    notes_path = folder / "posting notes.md"
    write_notes(notes_path, song, specs, warnings, style)
    return PackResult(folder, fcpxml_path, project_rows, warnings, notes_path)


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def song_from_folder(folder: Path) -> Song:
    files = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))
    audio = [p for p in files if p.suffix.lower() in AUDIO_EXTENSIONS]
    if not audio:
        raise ValueError(f"{folder.name}: no audio file found.")
    stems = ("vocal", "stem", "acapella", "acappella", "instrumental")
    audio.sort(key=lambda p: (any(s in p.name.lower() for s in stems), -p.stat().st_size))
    timing = sorted(
        (p for p in files if p.suffix.lower() in TIMING_EXTENSIONS),
        key=lambda p: TIMING_EXTENSIONS.index(p.suffix.lower()),
    )
    if not timing:
        raise ValueError(f"{folder.name}: no timing file (.csv, .json, .rtf or .lrc) found.")
    lyrics = next((p for p in files if p.suffix.lower() == ".txt" and "caption" not in p.name.lower()), None)
    caption_file = next((p for p in files if p.suffix.lower() == ".txt" and "caption" in p.name.lower()), None)
    captions = tuple(
        line.strip() for line in caption_file.read_text(encoding="utf-8").splitlines() if line.strip()
    ) if caption_file else ()
    return Song(
        folder.name, audio[0], timing[0], lyrics.read_text(encoding="utf-8") if lyrics else None,
        captions[0] if captions else None, captions,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Make a Final Cut Pro content pack (full song + hook clips) from lyric timing.",
    )
    parser.add_argument("folders", nargs="*", type=Path, help="Song folders: audio + timing file (+ optional lyrics.txt, caption.txt).")
    parser.add_argument("--audio", type=Path, help="Song audio (instead of a folder).")
    parser.add_argument("--timing", type=Path, help="Timing file: .csv, .json, .rtf or .lrc.")
    parser.add_argument("--lyrics", type=Path, help="Lyrics text file; sets line breaks.")
    parser.add_argument("--name", help="Song name. Default: audio file name.")
    parser.add_argument("--out", type=Path, default=Path.home() / "Movies" / "Lyric Content Packs")
    parser.add_argument("--style", choices=sorted(PRESETS), default="brat")
    parser.add_argument("--looks", help="Several looks at once, e.g. brat,noir,pop. The first is the main one; replaces --style.")
    parser.add_argument("--style-sample", type=Path, help="FCPXML export of one title styled in Final Cut Pro to copy.")
    parser.add_argument("--background", help="Background colour like #8ACE00, or 'none' for your own footage.")
    parser.add_argument("--text-color", help="Text colour like #000000.")
    parser.add_argument("--font", help="Font name, e.g. 'Arial Narrow'.")
    parser.add_argument("--case", choices=("lower", "upper", "asis"))
    parser.add_argument("--stretch", type=float, help="Horizontal stretch, e.g. 1.2.")
    parser.add_argument("--modes", default="build,word", help="Text styles for hook clips: build, word, line.")
    parser.add_argument("--hooks", type=int, default=3, help="How many hook clips. Default 3.")
    parser.add_argument("--hook-length", type=float, default=20.0, help="Target hook length in seconds.")
    parser.add_argument("--hook-lengths", help="Several hook lengths in seconds, e.g. 7,15,30.")
    parser.add_argument(
        "--caption", action="append",
        help='Text pinned at the top of vertical clips, e.g. "pov: ...". Repeat for several; {line} adds the clip\'s first lyric.',
    )
    parser.add_argument("--captions-file", type=Path, help="Text file with one caption per line.")
    parser.add_argument("--no-horizontal", action="store_true", help="Skip the 16:9 full-song project.")
    parser.add_argument("--fps", type=Fraction, default=Fraction(30))
    parser.add_argument("--reference-audio", action="store_true", help="Point at the audio where it is instead of copying it into the pack.")
    return parser.parse_args(argv)


def style_from_args(args: argparse.Namespace, preset: str | None = None, keep_colour: bool = False) -> Style:
    style = PRESETS[preset or args.style]
    if args.style_sample:
        sampled = style_from_sample(style, args.style_sample)
        style = replace(sampled, text_color=style.text_color) if keep_colour else sampled
    updates: dict[str, object] = {}
    if args.background:
        if args.background.lower() == "none":
            updates["background"] = None
        else:
            hex_to_rgb(args.background)
            updates["background"] = args.background
    if args.text_color:
        hex_to_rgb(args.text_color)
        updates["text_color"] = args.text_color
    for key in ("font", "case", "stretch"):
        if getattr(args, key) is not None:
            updates[key] = getattr(args, key)
    return replace(style, **updates)


def parse_modes(value: str) -> tuple[str, ...]:
    modes = tuple(m.strip() for m in value.split(",") if m.strip())
    bad = [m for m in modes if m not in MODE_LABELS]
    if bad or not modes:
        raise ValueError(f"Modes must be build, word or line (got {value!r}).")
    return modes


def parse_looks(value: str) -> tuple[str, ...]:
    names = tuple(dict.fromkeys(n.strip() for n in value.split(",") if n.strip()))
    bad = [n for n in names if n not in PRESETS]
    if bad or not names:
        raise ValueError(f"Looks must be from: {', '.join(sorted(PRESETS))} (got {value!r}).")
    return names


def parse_hook_lengths(value: str) -> tuple[float, ...]:
    try:
        lengths = tuple(float(v) for v in value.split(",") if v.strip())
    except ValueError:
        raise ValueError(f"Hook lengths must be numbers like 7,15,30 (got {value!r}).") from None
    if not lengths or any(length <= 0 for length in lengths):
        raise ValueError(f"Hook lengths must be numbers above zero, like 7,15,30 (got {value!r}).")
    return lengths


def options_from_args(args: argparse.Namespace) -> PackOptions:
    looks: tuple[Style, ...] = ()
    if args.looks:
        names = parse_looks(args.looks)
        if len(names) > 1 and (args.background or args.text_color):
            raise ValueError(
                "--background and --text-color only work with one look; "
                "with several looks each one keeps its own colours."
            )
        looks = tuple(style_from_args(args, name, keep_colour=len(names) > 1) for name in names)
    captions = [c for c in (args.caption or [])]
    if args.captions_file:
        captions += args.captions_file.read_text(encoding="utf-8").splitlines()
    captions = [c.strip() for c in captions if c.strip()]
    return PackOptions(
        style=looks[0] if looks else style_from_args(args), modes=parse_modes(args.modes), hooks=args.hooks,
        hook_length=args.hook_length, horizontal=not args.no_horizontal, fps=args.fps,
        looks=looks, captions=tuple(captions),
        hook_lengths=parse_hook_lengths(args.hook_lengths) if args.hook_lengths else (),
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    options = options_from_args(args)
    songs: list[Song] = []
    if args.audio or args.timing:
        if not (args.audio and args.timing):
            raise ValueError("Give both --audio and --timing.")
        lyrics = args.lyrics.read_text(encoding="utf-8") if args.lyrics else None
        songs.append(Song(args.name or args.audio.stem, args.audio, args.timing, lyrics))
    failed = 0
    for folder in args.folders:
        try:
            songs.append(song_from_folder(folder))
        except (ValueError, OSError) as exc:
            failed += 1
            print(f"{folder.name}: skipped - {exc}", file=sys.stderr)
    if not songs:
        raise ValueError("Give one or more song folders, or --audio and --timing.")
    for song in songs:
        try:
            result = build_pack(song, options, args.out, copy_audio=not args.reference_audio)
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            failed += 1
            print(f"{song.name}: skipped - {exc}", file=sys.stderr)
            continue
        print(f"{song.name}: {len(result.projects)} projects -> {result.fcpxml}")
        for warning in result.warnings:
            print(f"  check: {warning}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
