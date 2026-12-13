#!/usr/bin/env python3
"""Generate Final Cut Pro XML lyric titles from word-level lyric timings.

Reads a word timings CSV (for example one exported from the manual timing
window) and writes FCPXML plus optional SRT/VTT/CSV sidecars.
"""

from __future__ import annotations

import argparse
import csv
import io
import math
import html
import re
import sys
import unicodedata
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from typing import Iterable


WORD_RE = re.compile(r"\S+")
NORMALIZED_WORD_RE = re.compile(r"[\w\u0027\u2019\u02BC]+", re.UNICODE)
LANGUAGE_SECTION_TAG_RE = re.compile(r"^\s*\[([A-Za-z]{2,8}(?:-[A-Za-z0-9]{2,8})?)\]\s*$")
BRACKETED_LINE_RE = re.compile(r"^\s*\[(.*?)\]\s*$")
TITLE_CLIP_GAP_SECONDS = 0.01
DEFAULT_WORDS_PER_CLIP = 1
MAX_WORDS_PER_CLIP = 8



@dataclass(frozen=True)
class WordTiming:
    index: int
    word: str
    start: float
    end: float
    match_status: str = ""
    confidence: float | None = None
    transcript_word: str = ""
    section_index: int | None = None
    section_label: str = ""
    reviewed: bool | None = None

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)



@dataclass(frozen=True)
class LyricLine:
    index: int
    text: str
    words: list[str]
    section_index: int
    section_label: str
    language: str | None
    break_before: int = 0


@dataclass(frozen=True)
class PreparedLyrics:
    text: str
    has_language_sections: bool


@dataclass(frozen=True)
class LyricSection:
    index: int
    label: str
    words: list[str]




def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert a word timings CSV into Final Cut Pro lyric title FCPXML."
    )
    parser.add_argument(
        "--csv", type=Path, required=True, help="Word timings CSV to convert."
    )
    parser.add_argument(
        "--lyrics",
        type=Path,
        help="Exact lyrics text file, used for line grouping and markers.",
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=Path("lyrics_titles.fcpxml"),
        help="FCPXML output path. Default: lyrics_titles.fcpxml",
    )
    parser.add_argument("--fps", type=Fraction, default=Fraction(30, 1))
    parser.add_argument(
        "--format",
        choices=("vertical", "horizontal"),
        default="vertical",
        help="Project dimensions. Default: vertical",
    )
    parser.add_argument(
        "--offset",
        type=float,
        default=0.0,
        help="Global timing offset in seconds applied to exported clips.",
    )
    parser.add_argument(
        "--clip-gap",
        type=float,
        default=TITLE_CLIP_GAP_SECONDS,
        help=f"Gap kept between adjacent title clips. Default: {TITLE_CLIP_GAP_SECONDS}",
    )
    parser.add_argument(
        "--min-duration",
        type=float,
        default=0.10,
        help="Minimum title duration in seconds. Default: 0.10",
    )
    parser.add_argument("--uppercase", action="store_true", help="Uppercase title text.")
    parser.add_argument(
        "--group",
        choices=("word", "line"),
        default="word",
        help="Emit one title per word (default) or one per lyric line. Line mode "
        "aggregates WordTiming start/end per line from lyric_lines_from_text().",
    )
    parser.add_argument(
        "--word-lane",
        action="store_true",
        help="With --group line, also emit word titles on lane 2.",
    )
    parser.add_argument(
        "--title",
        default=None,
        help='Event/project name. Default: derived from --lyrics/--csv/--output stem, e.g. --title "Song - Chorus".',
    )
    parser.add_argument(
        "--style-fcpxml",
        type=Path,
        default=None,
        help="Sample FCPXML to copy <text-style> font/size/color from instead of hardcoded Helvetica 120.",
    )
    parser.add_argument(
        "--no-sidecars",
        action="store_true",
        help="Skip writing .srt/.vtt/.csv sidecars next to --output.",
    )
    return parser.parse_args()



def read_lyrics_words(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return lyrics_words_from_text(text)


def prepare_lyrics_text(text: str) -> PreparedLyrics:
    lines: list[str] = []
    has_language_sections = False
    for line in text.splitlines():
        if LANGUAGE_SECTION_TAG_RE.match(line):
            has_language_sections = True
            continue
        if BRACKETED_LINE_RE.match(line):
            raise ValueError(
                f"Invalid language section tag: {line.strip()}. "
                "Use tags like [en], [es], or [pt-BR] on their own line."
            )
        lines.append(line)
    if text.endswith(("\n", "\r")):
        lines.append("")
    return PreparedLyrics("\n".join(lines), has_language_sections)


def lyrics_text_has_language_sections(text: str) -> bool:
    return prepare_lyrics_text(text).has_language_sections


def lyrics_words_from_text(text: str) -> list[str]:
    text = prepare_lyrics_text(text).text
    return [match.group(0) for match in WORD_RE.finditer(text)]


def lyric_sections_from_text(text: str) -> list[LyricSection]:
    sections: list[LyricSection] = []
    pending_label = ""
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal pending_label, current_lines
        section_text = "\n".join(current_lines)
        words = [match.group(0) for match in WORD_RE.finditer(section_text)]
        if words:
            label = pending_label or f"Section {len(sections) + 1}"
            sections.append(LyricSection(len(sections) + 1, label, words))
            pending_label = ""
        current_lines = []

    for line in text.splitlines():
        tag_match = LANGUAGE_SECTION_TAG_RE.match(line)
        if tag_match:
            flush()
            pending_label = tag_match.group(1)
            continue
        if BRACKETED_LINE_RE.match(line):
            raise ValueError(
                f"Invalid language section tag: {line.strip()}. "
                "Use tags like [en], [es], or [pt-BR] on their own line."
            )
        if not line.strip():
            flush()
            continue
        current_lines.append(line)
    flush()
    return sections


def lyric_lines_from_text(text: str, default_language: str | None = None) -> list[LyricLine]:
    """Preserve exact non-empty lyric lines and their language/section context."""
    lines: list[LyricLine] = []
    section_index = 1
    section_label = "Section 1"
    language = default_language
    section_has_words = False
    pending_blank_lines = 0
    pending_section_break = False
    for raw_line in text.splitlines():
        tag_match = LANGUAGE_SECTION_TAG_RE.match(raw_line)
        if tag_match:
            if section_has_words or pending_section_break:
                section_index += 1
            section_label = tag_match.group(1)
            language = tag_match.group(1).split("-", 1)[0].lower()
            section_has_words = False
            pending_section_break = False
            continue
        if BRACKETED_LINE_RE.match(raw_line):
            raise ValueError(
                f"Invalid language section tag: {raw_line.strip()}. "
                "Use tags like [en], [es], or [pt-BR] on their own line."
            )
        if not raw_line.strip():
            pending_blank_lines += 1
            pending_section_break = pending_section_break or section_has_words
            continue
        if pending_section_break and lines:
            section_index += 1
            section_label = f"Section {section_index}"
            section_has_words = False
            pending_section_break = False
        words = [match.group(0) for match in WORD_RE.finditer(raw_line)]
        if not words:
            continue
        lines.append(
            LyricLine(
                index=len(lines) + 1,
                text=raw_line,
                words=words,
                section_index=section_index,
                section_label=section_label,
                language=language,
                break_before=pending_blank_lines if lines else 0,
            )
        )
        pending_blank_lines = 0
        section_has_words = True
    return lines


def normalize_word(word: str) -> str:
    nfd = unicodedata.normalize('NFD', word)
    stripped = ''.join(c for c in nfd if unicodedata.category(c) != 'Mn')
    folded = stripped.casefold()
    folded = folded.replace('\u2019', "'").replace('\u02bc', "'")
    matches = NORMALIZED_WORD_RE.findall(folded)
    return "".join(matches)


def read_timings_rows(reader: csv.DictReader, source: object) -> list[WordTiming]:
    timings: list[WordTiming] = []
    required = {"index", "word", "start", "end"}
    missing = required.difference(reader.fieldnames or [])
    if missing:
        raise ValueError(f"{source} is missing CSV columns: {', '.join(sorted(missing))}")
    for row in reader:
        reviewed_value = str(row.get("reviewed") or "").strip().casefold()
        if reviewed_value and reviewed_value not in {"true", "false", "1", "0", "yes", "no"}:
            raise ValueError(f"{source} has invalid reviewed value: {row.get('reviewed')}")
        timings.append(
            WordTiming(
                index=int(row["index"]),
                word=row["word"],
                start=float(row["start"]),
                end=float(row["end"]),
                match_status=str(row.get("match_status") or ""),
                confidence=(
                    float(row["confidence"])
                    if row.get("confidence") not in {None, ""}
                    else None
                ),
                transcript_word=str(row.get("transcript_word") or ""),
                section_index=(
                    int(row["section_index"])
                    if row.get("section_index") not in {None, ""}
                    else None
                ),
                section_label=str(row.get("section_label") or ""),
                reviewed=(
                    reviewed_value in {"true", "1", "yes"}
                    if reviewed_value
                    else None
                ),
            )
        )
    return timings


def read_timings_csv(path: Path) -> list[WordTiming]:
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return read_timings_rows(reader, path)


def serialize_timings_csv(timings: Iterable[WordTiming]) -> str:
    timing_list = list(timings)
    metadata_fields = [
        "match_status",
        "confidence",
        "transcript_word",
        "section_index",
        "section_label",
        "reviewed",
    ]
    include_metadata = any(
        timing.match_status
        or timing.confidence is not None
        or timing.transcript_word
        or timing.section_index is not None
        or timing.section_label
        or timing.reviewed is not None
        for timing in timing_list
    )
    fieldnames = ["index", "word", "start", "end"]
    if include_metadata:
        fieldnames.extend(metadata_fields)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for timing in timing_list:
        row = {
                "index": timing.index,
                "word": timing.word,
                "start": f"{timing.start:.3f}",
                "end": f"{timing.end:.3f}",
            }
        if include_metadata:
            row.update(
                    {
                        "match_status": timing.match_status,
                        "confidence": (
                            f"{timing.confidence:.2f}"
                            if timing.confidence is not None
                            else ""
                        ),
                        "transcript_word": timing.transcript_word,
                        "section_index": (
                            str(timing.section_index)
                            if timing.section_index is not None
                            else ""
                        ),
                        "section_label": timing.section_label,
                        "reviewed": (
                            "true" if timing.reviewed else "false"
                            if timing.reviewed is not None
                            else ""
                        ),
                    }
                )
        writer.writerow(row)
    return output.getvalue()


def write_timings_csv(path: Path, timings: Iterable[WordTiming]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(serialize_timings_csv(timings), encoding="utf-8")


def canonicalize_and_validate_timings(timings: Iterable[WordTiming]) -> list[WordTiming]:
    """Round editable timings to CSV precision and enforce correction invariants."""
    canonical: list[WordTiming] = []
    previous_end: float | None = None
    for position, timing in enumerate(timings, start=1):
        if not math.isfinite(timing.start) or not math.isfinite(timing.end):
            raise ValueError(f"Row {position} start and end must be finite numbers.")
        start = round(timing.start, 3)
        end = round(timing.end, 3)
        if start < 0 or end < 0:
            raise ValueError(f"Row {position} start and end must be nonnegative.")
        if end <= start:
            raise ValueError(f"Row {position} must have a positive duration after rounding to 3 decimals.")
        if previous_end is not None and start < previous_end:
            raise ValueError(f"Row {position} overlaps the previous row.")
        canonical_timing = replace(timing, start=start, end=end)
        canonical.append(canonical_timing)
        previous_end = end
    if not canonical:
        raise ValueError("CSV does not contain any timing rows.")
    return canonical


def seconds_to_fcpx_time(seconds: float, fps: Fraction) -> str:
    seconds = max(0.0, seconds)
    frame = math.floor(seconds * float(fps) + 1e-9)
    time_fraction = Fraction(frame, 1) / fps
    return f"{time_fraction.numerator}/{time_fraction.denominator}s"


def project_dimensions(format_name: str) -> tuple[int, int]:
    if format_name == "vertical":
        return 1080, 1920
    return 1920, 1080


def normalize_timings(
    timings: Iterable[WordTiming],
    offset: float,
    min_duration: float,
    *,
    clip_gap: float = TITLE_CLIP_GAP_SECONDS,
) -> list[WordTiming]:
    offset_timings: list[WordTiming] = []
    for timing in timings:
        start = max(0.0, timing.start + offset)
        end = max(start + min_duration, timing.end + offset)
        offset_timings.append(
            WordTiming(
                index=timing.index,
                word=timing.word,
                start=start,
                end=end,
                match_status=timing.match_status,
                confidence=timing.confidence,
                transcript_word=timing.transcript_word,
                section_index=timing.section_index,
                section_label=timing.section_label,
            )
        )

    normalized: list[WordTiming] = []
    for index, timing in enumerate(offset_timings):
        start = max(timing.start, normalized[-1].end if normalized else 0.0)
        end = max(start + min_duration, timing.end)
        if index + 1 < len(offset_timings):
            next_start = max(offset_timings[index + 1].start, start)
            if next_start > start:
                end = min(max(end, next_start - clip_gap), next_start)

        normalized.append(
            WordTiming(
                index=timing.index,
                word=timing.word,
                start=start,
                end=end,
                match_status=timing.match_status,
                confidence=timing.confidence,
                transcript_word=timing.transcript_word,
                section_index=timing.section_index,
                section_label=timing.section_label,
            )
        )

    return normalized


DEFAULT_TEXT_STYLE_ATTRS: dict[str, str] = {
    "font": "Helvetica Neue",
    "fontSize": "120",
    "fontFace": "Bold",
    "alignment": "center",
    "lineSpacing": "0",
    "fontColor": "1 1 1 1",
}


def aggregate_timings_to_lines(
    lines: list[LyricLine], timings: list[WordTiming]
) -> list[WordTiming]:
    """Aggregate word timings into one WordTiming per lyric line.

    Consumes timings sequentially: line N covers the next len(line.words)
    timings, with start = first word start and end = last word end. The
    display word becomes the exact line text so existing title rendering
    can be reused. Cuts timeline clip counts ~5-8x vs per-word titles.
    """
    aggregated: list[WordTiming] = []
    cursor = 0
    for line in lines:
        count = len(line.words)
        window = timings[cursor : cursor + count]
        if not window:
            break
        aggregated.append(
            WordTiming(
                index=line.index,
                word=line.text,
                start=window[0].start,
                end=window[-1].end,
                section_index=line.section_index,
                section_label=line.section_label,
            )
        )
        cursor += len(window)
    return aggregated


def group_timings_by_word_count(
    timings: Iterable[WordTiming], words_per_clip: int = DEFAULT_WORDS_PER_CLIP
) -> list[WordTiming]:
    """Combine consecutive word timings into fixed-size title clips.

    The source timing rows stay word-level. Only the title export is grouped,
    which makes this setting reversible without rerunning alignment.
    """
    if not 1 <= words_per_clip <= MAX_WORDS_PER_CLIP:
        raise ValueError(
            f"Words per clip must be between 1 and {MAX_WORDS_PER_CLIP}."
        )
    timing_list = list(timings)
    grouped: list[WordTiming] = []
    for start in range(0, len(timing_list), words_per_clip):
        chunk = timing_list[start : start + words_per_clip]
        first, last = chunk[0], chunk[-1]
        grouped.append(
            WordTiming(
                index=first.index,
                word=" ".join(timing.word for timing in chunk),
                start=first.start,
                end=last.end,
                section_index=first.section_index,
                section_label=first.section_label,
            )
        )
    return grouped


def derive_project_title(
    explicit: str | None, *candidates: Path | None
) -> str:
    """Name the event/project from filename instead of hardcoded text."""
    if explicit and explicit.strip():
        return explicit.strip()
    for candidate in candidates:
        if candidate is not None and str(candidate).strip():
            stem = Path(str(candidate)).stem.strip()
            if stem:
                return stem
    return "Lyric Titles"


def load_text_style_from_fcpxml(path: Path) -> dict[str, str]:
    """Copy <text-style> font/size/color from a real FCP export.

    Returns the attribute dict of the first <text-style> element that
    carries font styling (preferring ones inside <text-style-def>).
    """
    import xml.etree.ElementTree as ET

    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise ValueError(f"{path} is not valid XML: {exc}") from exc
    defs_first: list[dict[str, str]] = []
    others: list[dict[str, str]] = []
    for elem in root.iter("text-style"):
        attrs = dict(elem.attrib)
        if not attrs:
            continue
        if "font" in attrs or "fontSize" in attrs or "fontColor" in attrs:
            # ElementTree loses parent info; prefer defs by tag order is
            # unreliable, so collect all and prefer later <text-style-def>
            # matches via a second pass below.
            others.append(attrs)
    for elem in root.iter("text-style-def"):
        for child in elem.iter("text-style"):
            if child.attrib and (
                "font" in child.attrib
                or "fontSize" in child.attrib
                or "fontColor" in child.attrib
            ):
                defs_first.append(dict(child.attrib))
    ordered = defs_first + others
    if not ordered:
        raise ValueError(
            f"{path} does not contain a styled <text-style> element to copy."
        )
    return ordered[0]


def format_text_style_element(attrs: dict[str, str] | None) -> str:
    merged = dict(DEFAULT_TEXT_STYLE_ATTRS)
    if attrs:
        merged.update({k: v for k, v in attrs.items() if v is not None})
    parts = " ".join(
        f'{key}="{html.escape(str(value), quote=True)}"'
        for key, value in merged.items()
    )
    return f"<text-style {parts}/>"


def build_markers_xml(line_timings: list[WordTiming], fps: Fraction) -> str:
    """Emit <marker> chapters per section + line for snapping cuts."""
    if not line_timings:
        return ""
    frame = seconds_to_fcpx_time(1 / float(fps), fps)
    markers: list[str] = []
    seen_sections: set[tuple[int | None, str]] = set()
    for timing in line_timings:
        key = (timing.section_index, timing.section_label)
        if key not in seen_sections:
            seen_sections.add(key)
            label = timing.section_label or (
                f"Section {timing.section_index}"
                if timing.section_index is not None
                else "Section"
            )
            markers.append(
                f"""      <marker start="{seconds_to_fcpx_time(timing.start, fps)}" duration="{frame}" value="{html.escape(label, quote=True)}"/>"""
            )
        markers.append(
            f"""      <marker start="{seconds_to_fcpx_time(timing.start, fps)}" duration="{frame}" value="{html.escape(timing.word, quote=True)}"/>"""
        )
    return "\n".join(markers)


def format_srt_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(max(0.0, seconds) * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_vtt_timestamp(seconds: float) -> str:
    return format_srt_timestamp(seconds).replace(",", ".")


def timings_to_srt(timings: Iterable[WordTiming], uppercase: bool = False) -> str:
    lines: list[str] = []
    for number, timing in enumerate(timings, start=1):
        text = timing.word.upper() if uppercase else timing.word
        lines.append(str(number))
        lines.append(
            f"{format_srt_timestamp(timing.start)} --> {format_srt_timestamp(timing.end)}"
        )
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def timings_to_vtt(timings: Iterable[WordTiming], uppercase: bool = False) -> str:
    lines = ["WEBVTT", ""]
    for timing in timings:
        text = timing.word.upper() if uppercase else timing.word
        lines.append(
            f"{format_vtt_timestamp(timing.start)} --> {format_vtt_timestamp(timing.end)}"
        )
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def export_sidecars(
    output: Path, timings: Iterable[WordTiming], uppercase: bool = False
) -> dict[str, Path]:
    """Write .srt/.vtt + canonical CSV next to the FCPXML output."""
    timing_list = list(timings)
    srt_path = output.with_suffix(".srt")
    vtt_path = output.with_suffix(".vtt")
    csv_path = output.with_suffix(".csv")
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text(timings_to_srt(timing_list, uppercase), encoding="utf-8")
    vtt_path.write_text(timings_to_vtt(timing_list, uppercase), encoding="utf-8")
    write_timings_csv(csv_path, timing_list)
    return {"srt": srt_path, "vtt": vtt_path, "csv": csv_path}


def title_clip_xml(
    timing: WordTiming,
    fps: Fraction,
    uppercase: bool,
    lane: int = 1,
    style_id: str | None = None,
    style_attrs: dict[str, str] | None = None,
    position: tuple[float, float] = (0.0, 0.0),
) -> str:
    text = timing.word.upper() if uppercase else timing.word
    safe_text = html.escape(text, quote=True)
    offset = seconds_to_fcpx_time(timing.start, fps)
    duration = seconds_to_fcpx_time(timing.duration, fps)
    name = html.escape(f"{timing.index:04d} {text}", quote=True)
    style_ref = style_id or f"ts{timing.index}"
    return f"""        <title ref="r2" lane="{lane}" offset="{offset}" name="{name}" duration="{duration}" start="0s">
          <text>
            <text-style ref="{style_ref}">{safe_text}</text-style>
          </text>
          <text-style-def id="{style_ref}">
            {format_text_style_element(style_attrs)}
          </text-style-def>
          <adjust-transform position="{position[0]:g} {position[1]:g}" scale="1 1"/>
        </title>"""


def write_fcpxml(
    path: Path,
    timings: Iterable[WordTiming],
    fps: Fraction,
    format_name: str,
    uppercase: bool,
    title: str = "Lyric Titles",
    markers_xml: str = "",
    style_attrs: dict[str, str] | None = None,
    word_lane_timings: Iterable[WordTiming] | None = None,
) -> None:
    xml = build_fcpxml_text(
        timings,
        fps,
        format_name,
        uppercase,
        title=title,
        markers_xml=markers_xml,
        style_attrs=style_attrs,
        word_lane_timings=word_lane_timings,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(xml, encoding="utf-8")


def build_fcpxml_text(
    timings: Iterable[WordTiming],
    fps: Fraction,
    format_name: str,
    uppercase: bool,
    title: str = "Lyric Titles",
    markers_xml: str = "",
    style_attrs: dict[str, str] | None = None,
    word_lane_timings: Iterable[WordTiming] | None = None,
) -> str:
    timing_list = list(timings)
    width, height = project_dimensions(format_name)
    clips = "\n".join(
        title_clip_xml(timing, fps, uppercase, style_attrs=style_attrs)
        for timing in timing_list
    )
    if word_lane_timings is not None:
        word_clips = "\n".join(
            title_clip_xml(
                timing,
                fps,
                uppercase,
                lane=2,
                style_id=f"tsw{timing.index}",
                style_attrs=style_attrs,
            )
            for timing in word_lane_timings
        )
        if word_clips:
            clips = f"{clips}\n{word_clips}" if clips else word_clips
    all_ends = [timing.end for timing in timing_list]
    if word_lane_timings is not None:
        all_ends.extend(timing.end for timing in word_lane_timings)
    duration = seconds_to_fcpx_time(max(all_ends, default=0.0) + 1.0, fps)
    frame_duration = seconds_to_fcpx_time(1 / float(fps), fps)
    safe_title = html.escape(title, quote=True)
    markers_block = f"\n{markers_xml}" if markers_xml else ""
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.10">
  <resources>
    <format id="r1" name="FFVideoFormat{height}p{float(fps):g}" frameDuration="{frame_duration}" width="{width}" height="{height}" colorSpace="1-1-1 (Rec. 709)"/>
    <effect id="r2" name="Basic Title" uid=".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"/>
  </resources>
  <library>
    <event name="{safe_title}">
      <project name="{safe_title}">
        <sequence format="r1" duration="{duration}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
            <gap name="Lyric Timing Bed" offset="0s" duration="{duration}" start="0s">
{clips}
            </gap>{markers_block}
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""
    return xml


def main() -> int:
    args = parse_args()
    style_attrs: dict[str, str] | None = None
    if args.style_fcpxml:
        style_attrs = load_text_style_from_fcpxml(args.style_fcpxml)
    title = derive_project_title(args.title, args.lyrics, args.csv, args.output)
    timings = read_timings_csv(args.csv)

    offset = args.offset
    normalized_words = normalize_timings(
        timings, offset, args.min_duration, clip_gap=args.clip_gap
    )
    word_lane_timings: list[WordTiming] | None = None
    markers_xml = ""
    if args.group == "line":
        if not args.lyrics:
            raise SystemExit("--group line requires --lyrics for line boundaries.")
        lyrics_text = args.lyrics.read_text(encoding="utf-8")
        lines = lyric_lines_from_text(lyrics_text)
        if not lines:
            raise SystemExit(f"{args.lyrics} does not contain any lyric lines.")
        expected = sum(len(line.words) for line in lines)
        if expected != len(normalized_words):
            print(
                f"warning: lyric lines hold {expected} words but timings hold "
                f"{len(normalized_words)}; aggregating sequentially.",
                file=sys.stderr,
            )
        line_timings = aggregate_timings_to_lines(lines, normalized_words)
        export_timings = normalize_timings(
            line_timings, 0.0, args.min_duration, clip_gap=args.clip_gap
        )
        if args.word_lane:
            word_lane_timings = normalized_words
    else:
        if args.word_lane:
            print("warning: --word-lane only applies with --group line.", file=sys.stderr)
        export_timings = normalized_words
        if args.lyrics and args.lyrics.exists():
            try:
                lines = lyric_lines_from_text(
                    args.lyrics.read_text(encoding="utf-8")
                )
                if lines:
                    marker_lines = aggregate_timings_to_lines(lines, normalized_words)
                    if marker_lines:
                        markers_xml = build_markers_xml(
                            normalize_timings(
                                marker_lines, 0.0, args.min_duration, clip_gap=args.clip_gap
                            ),
                            args.fps,
                        )
            except (ValueError, OSError) as exc:
                print(f"warning: skipping markers: {exc}", file=sys.stderr)
    if args.group == "line":
        markers_xml = build_markers_xml(export_timings, args.fps)
    write_fcpxml(
        args.output,
        export_timings,
        args.fps,
        args.format,
        args.uppercase,
        title=title,
        markers_xml=markers_xml,
        style_attrs=style_attrs,
        word_lane_timings=word_lane_timings,
    )
    print(f"Wrote {args.output}")
    if not args.no_sidecars:
        sidecars = export_sidecars(args.output, export_timings, args.uppercase)
        for kind, sidecar_path in sidecars.items():
            print(f"Wrote {sidecar_path} ({kind})")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)