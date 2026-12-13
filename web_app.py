#!/usr/bin/env python3
"""Local web UI for generating Final Cut Pro lyric title XML."""

from __future__ import annotations

import argparse
import csv
import errno
import io
import json
import math
import mimetypes
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass
from decimal import Decimal
from email import policy
from email.parser import BytesParser
from fractions import Fraction
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import audio_match
import content_pack
import lyric_fcpxml
import project_store
import video_render


APP_ROOT = Path(__file__).resolve().parent
STATIC_ROOT = APP_ROOT / "web"
# Static files are kept in memory and tagged by size + modified time, so a page
# switch only re-checks them (a 304) instead of re-sending fonts and scripts.
STATIC_FILE_CACHE: dict[Path, tuple[tuple[int, int], str, str, bytes]] = {}
STATIC_IMMUTABLE_DIRS = {"fonts"}
DEFAULT_OUTPUT_NAME = "lyrics_titles.fcpxml"
MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_AUDIO_BYTES = 300 * 1024 * 1024
MAX_VIDEO_BYTES = 1500 * 1024 * 1024
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".webm", ".mkv"})
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
MEDIA_CHUNK_BYTES = 64 * 1024
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 7430
MANUAL_CLIP_JOIN_GAP_SECONDS = Decimal("0.8")
PACKS_ROOT = Path.home() / "Movies" / "Lyric Content Packs"
PACK_STYLE_NAMES = set(content_pack.PRESETS)
PACK_MAX_PROJECTS = 60
PACK_MAX_CAPTIONS = 20
PACK_CAPTION_CHARS = 200
PACK_MAX_HOOK_LENGTHS = 4

PROJECT_STORE = project_store.ProjectStore()
RENDER_JOBS = video_render.RenderJobManager(max_workers=2)


@dataclass
class ManualTimingSession:
    """A short-lived, isolated audio/lyrics snapshot for the timing window."""

    identifier: str
    directory: Path
    audio_path: Path
    audio_name: str
    words: list[dict[str, object]]
    lyric_lines: list[dict[str, object]]
    word_to_line: list[int]
    options: dict[str, object]
    lyrics_text: str = ""


class ManualTimingSessions:
    """Own temporary audio snapshots until their timing window is closed."""

    def __init__(self) -> None:
        self._sessions: dict[str, ManualTimingSession] = {}
        self._lock = threading.Lock()

    def create(
        self, audio_name: str, audio_bytes: bytes, lyrics_text: str,
        options: dict[str, object],
    ) -> ManualTimingSession:
        if not audio_bytes:
            raise ValueError("Choose a vocal stem before timing words manually.")
        orig_name = Path(audio_name or "audio.wav").name
        suffix = Path(orig_name).suffix or ".wav"
        is_video_ext = suffix.lower() in VIDEO_EXTENSIONS
        size_limit = MAX_VIDEO_BYTES if is_video_ext else MAX_AUDIO_BYTES
        if len(audio_bytes) > size_limit:
            limit_mb = size_limit // (1024 * 1024)
            raise ValueError(f"Media file is larger than the {limit_mb} MB local upload limit.")
        if not lyrics_text.strip():
            raise ValueError("Paste lyrics before timing words manually.")
        lines = lyric_fcpxml.lyric_lines_from_text(lyrics_text)
        words: list[dict[str, object]] = []
        lyric_lines: list[dict[str, object]] = []
        word_to_line: list[int] = []
        for line in lines:
            line_word_indexes: list[int] = []
            for word in line.words:
                word_index = len(words)
                line_word_indexes.append(word_index)
                word_to_line.append(line.index)
                words.append(
                    {
                        "index": len(words) + 1,
                        "word": word,
                        "section_index": line.section_index,
                        "section_label": line.section_label,
                        "line_index": line.index,
                    }
                )
            lyric_lines.append(
                {
                    "index": line.index,
                    "text": line.text,
                    "words": line.words,
                    "word_indexes": line_word_indexes,
                    "section_index": line.section_index,
                    "section_label": line.section_label,
                    "language": line.language,
                    "break_before": line.break_before,
                }
            )
        # The parser deliberately consumes language markers, but a lyrics
        # document containing only markers is still not usable for timing.
        if not words:
            raise ValueError("Paste at least one lyric word before timing manually.")
        identifier = uuid.uuid4().hex
        directory = Path(tempfile.mkdtemp(prefix="lyric-manual-timing-"))
        uploaded_path = directory / f"audio{suffix}"
        uploaded_path.write_bytes(audio_bytes)

        needs_extract = is_video_ext
        if not needs_extract:
            try:
                probe = audio_match.probe_media(uploaded_path)
                if probe.get("has_video"):
                    needs_extract = True
            except Exception:
                needs_extract = False

        if needs_extract:
            extracted_path = directory / "extracted.wav"
            try:
                audio_match.extract_audio_wav(uploaded_path, extracted_path)
            except Exception as exc:
                shutil.rmtree(directory, ignore_errors=True)
                raise ValueError(f"Could not extract audio from video: {exc}") from exc
            audio_path = extracted_path
            resolved_audio_name = f"{Path(orig_name).stem or 'audio'}.wav"
        else:
            audio_path = uploaded_path
            resolved_audio_name = orig_name

        session = ManualTimingSession(
            identifier, directory, audio_path, resolved_audio_name,
            words, lyric_lines, word_to_line, dict(options), lyrics_text,
        )
        with self._lock:
            self._sessions[identifier] = session
        return session

    def get(self, identifier: str) -> ManualTimingSession:
        with self._lock:
            session = self._sessions.get(identifier)
        if session is None:
            raise KeyError(identifier)
        return session

    def delete(self, identifier: str) -> None:
        with self._lock:
            session = self._sessions.pop(identifier, None)
        if session is not None:
            shutil.rmtree(session.directory, ignore_errors=True)

    def clear(self) -> None:
        with self._lock:
            identifiers = list(self._sessions)
        for identifier in identifiers:
            self.delete(identifier)


MANUAL_TIMING_SESSIONS = ManualTimingSessions()


@dataclass(frozen=True)
class MultipartField:
    name: str
    filename: str
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8")


def parse_csv_text(csv_text: str) -> list[lyric_fcpxml.WordTiming]:
    if not csv_text.strip():
        raise ValueError("Choose a CSV file before generating FCPXML.")
    encoded_size = len(csv_text.encode("utf-8"))
    if encoded_size > MAX_CSV_BYTES:
        raise ValueError("CSV is larger than the 2 MB local preview limit.")
    reader = csv.DictReader(io.StringIO(csv_text))
    try:
        timings = lyric_fcpxml.read_timings_rows(reader, "CSV")
        return lyric_fcpxml.canonicalize_and_validate_timings(timings)
    except ValueError as exc:
        message = str(exc)
        if "invalid literal" in message or "could not convert string to float" in message:
            raise ValueError(
                "CSV has invalid numeric values. Check index, start, and end."
            ) from exc
        raise


def parse_fraction(value: object, field_name: str) -> Fraction:
    try:
        fraction = Fraction(str(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{field_name} must be a number, such as 30 or 24000/1001.") from exc
    if fraction <= 0:
        raise ValueError(f"{field_name} must be greater than 0.")
    return fraction


def normalize_output_name(value: object) -> str:
    name = str(value or DEFAULT_OUTPUT_NAME).strip() or DEFAULT_OUTPUT_NAME
    name = Path(name).name
    name = SAFE_FILENAME_RE.sub("_", name)
    if not name.endswith(".fcpxml"):
        name = f"{name}.fcpxml"
    return name


def build_composition_fcpxml(csv_text: str, options: dict[str, object], document: object) -> tuple[str, str]:
    """Build editable per-word titles from a versioned, browser-resolved document."""
    if not isinstance(document, dict) or document.get("version") != 1:
        raise ValueError("Composition document version is unsupported.")
    rows = parse_csv_text(csv_text)
    by_index = {row.index: row for row in rows}
    groups = document.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("Composition must contain at least one word group.")
    placements: dict[int, dict[str, object]] = {}
    group_ends: dict[int, float] = {}
    seen: list[int] = []
    for group_number, group in enumerate(groups, start=1):
        if not isinstance(group, dict) or not isinstance(group.get("wordRefs"), list):
            raise ValueError(f"Group {group_number} is invalid.")
        if group.get("needsReview"):
            raise ValueError(f"Group {group_number} needs layout review before export.")
        refs = group["wordRefs"]
        if not 1 <= len(refs) <= 3:
            raise ValueError(f"Group {group_number} must contain one to three words.")
        int_refs: list[int] = []
        for ref in refs:
            try:
                int_refs.append(int(ref))
            except (TypeError, ValueError) as exc:
                raise ValueError("Composition word references are invalid.") from exc
        ref_positions: list[int] = [
            pos for r in int_refs if (pos := next((i for i, row in enumerate(rows) if row.index == r), None)) is not None
        ]
        if len(ref_positions) != len(int_refs):
            raise ValueError("Composition word references do not match the timing CSV.")
        if ref_positions != list(range(ref_positions[0], ref_positions[0] + len(ref_positions))):
            raise ValueError(f"Group {group_number} must reference adjacent lyric words.")
        end = 0.0
        for index in int_refs:
            if index not in by_index or index in seen:
                raise ValueError("Composition word references do not match the timing CSV.")
            seen.append(index)
            end = max(end, by_index[index].end)
            placement = (group.get("placements") or {}).get(str(index))
            if not isinstance(placement, dict):
                raise ValueError(f"Word {index} has no saved placement.")
            try:
                x, y, size = float(placement["x"]), float(placement["y"]), float(placement["size"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Word {index} placement is invalid.") from exc
            if not all(math.isfinite(n) for n in (x, y, size)) or size < 12 or size > 800:
                raise ValueError(f"Word {index} placement is outside supported limits.")
            placements[index] = {"x": x, "y": y, "size": size, "group": group_number}
        group_ends[group_number] = end
    if seen != [row.index for row in rows]:
        raise ValueError("Composition must reference every timing word once, in lyric order.")
    fps = parse_fraction(options.get("fps", "30"), "FPS")
    format_name = str(options.get("format", "vertical"))
    if format_name not in {"vertical", "horizontal"}: raise ValueError("Format must be vertical or horizontal.")
    width, height = lyric_fcpxml.project_dimensions(format_name)
    if document.get("videoFormat") != format_name or document.get("width") != width or document.get("height") != height:
        raise ValueError("Composition video format does not match the export settings.")
    shape = document.get("shape")
    if not isinstance(shape, dict) or shape.get("type") not in {"rectangle", "ellipse", "triangle"}:
        raise ValueError("Composition boundary is invalid.")
    try:
        sx, sy, sw, sh = (float(shape[k]) for k in ("cx", "cy", "w", "h"))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Composition boundary is invalid.") from exc
    if not all(math.isfinite(v) for v in (sx, sy, sw, sh)) or not (0 <= sx <= 100 and 0 <= sy <= 100 and 20 <= sw <= 100 and 20 <= sh <= 100):
        raise ValueError("Composition boundary is outside supported limits.")
    if any(not (0 <= p["x"] <= width and 0 <= p["y"] <= height) for p in placements.values()):
        raise ValueError("A word placement is outside the video frame.")
    left, top = (sx - sw / 2) * width / 100, (sy - sh / 2) * height / 100
    shape_w, shape_h = sw * width / 100, sh * height / 100
    for p in placements.values():
        x, y = p["x"], p["y"]
        if x < left or x > left + shape_w or y < top or y > top + shape_h:
            raise ValueError("A word placement is outside the selected composition boundary.")
        if shape["type"] == "ellipse" and ((x - (left + shape_w / 2)) / (shape_w / 2)) ** 2 + ((y - (top + shape_h / 2)) / (shape_h / 2)) ** 2 > 1:
            raise ValueError("A word placement is outside the selected composition boundary.")
        if shape["type"] == "triangle":
            triangle = ((sx * width / 100, top), (left + shape_w, top + shape_h), (left, top + shape_h))
            (ax, ay), (bx, by), (cx, cy) = triangle
            area = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            a = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / area
            b = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / area
            if min(a, b, 1 - a - b) < 0:
                raise ValueError("A word placement is outside the selected composition boundary.")
    font = str(document.get("font", "Helvetica Neue"))[:100]
    color = "0 0 0 1" if str(document.get("color", "white")).lower() == "black" else "1 1 1 1"
    clips = []
    quantize = lambda value: math.floor(value * float(fps) + 0.5) / float(fps)
    lane_ends: list[float] = []
    title_ends: list[float] = []
    for row in rows:
        p = placements[row.index]; group_end = group_ends[int(p["group"])]
        start = quantize(row.start)
        end = max(quantize(group_end), start + 1 / float(fps))
        lane = next((i + 1 for i, lane_end in enumerate(lane_ends) if lane_end <= start), len(lane_ends) + 1)
        if lane > len(lane_ends): lane_ends.append(end)
        else: lane_ends[lane - 1] = end
        style_id = f"compose{row.index}"
        attrs = {"font": font, "fontSize": f"{p['size']:g}", "fontFace": "Regular", "alignment": "center", "fontColor": color}
        timing = lyric_fcpxml.WordTiming(row.index, row.word, start, end, row.match_status)
        clips.append(lyric_fcpxml.title_clip_xml(timing, fps, bool(options.get("uppercase")), lane=lane, style_id=style_id, style_attrs=attrs, position=((p["x"] - width / 2) / height * 100, (height / 2 - p["y"]) / height * 100)))
        title_ends.append(end)
    duration = lyric_fcpxml.seconds_to_fcpx_time(max(title_ends, default=0) + 1, fps)
    frame = lyric_fcpxml.seconds_to_fcpx_time(1 / float(fps), fps)
    safe = "Composed Lyrics"
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.10"><resources>
  <format id="r1" name="FFVideoFormat{height}p{float(fps):g}" frameDuration="{frame}" width="{width}" height="{height}" colorSpace="1-1-1 (Rec. 709)"/>
  <effect id="r2" name="Basic Title" uid=".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"/>
</resources><library><event name="{safe}"><project name="{safe}"><sequence format="r1" duration="{duration}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k"><spine><gap name="Composition" offset="0s" duration="{duration}" start="0s">{''.join(clips)}</gap></spine></sequence></project></event></library></fcpxml>'''
    return normalize_output_name(options.get("output_name", "lyrics_composed.fcpxml")), xml


def _saved_song_timing_csv(project: dict[str, object]) -> str:
    """A saved song's word timing as the CSV the pack builder reads."""
    timings: list[lyric_fcpxml.WordTiming] = []
    for position, word in enumerate(project.get("words") or [], start=1):
        if not isinstance(word, dict):
            continue
        timings.append(
            lyric_fcpxml.WordTiming(
                index=int(word.get("index") or position),
                word=str(word.get("word", "")),
                start=float(word.get("start", 0.0)),
                end=float(word.get("end", 0.0)),
            )
        )
    if not timings:
        raise ValueError("That saved song has no timed words yet.")
    return lyric_fcpxml.serialize_timings_csv(timings)


def make_content_pack(
    form: dict[str, "MultipartField"],
    packs_root: Path | None = None,
    store: project_store.ProjectStore | None = None,
) -> dict[str, object]:
    """Build a content pack from a saved song, or from uploaded audio and a timing file."""
    try:
        options = json.loads(form["options"].text if "options" in form else "{}")
    except json.JSONDecodeError as exc:
        raise ValueError("Content pack settings are invalid.") from exc
    if not isinstance(options, dict):
        raise ValueError("Content pack settings are invalid.")
    project_id = str(options.get("project_id") or "").strip()
    project: dict[str, object] | None = None
    project_audio: Path | None = None
    audio = form.get("audio")
    timing = form.get("timing")
    if project_id:
        store = store or PROJECT_STORE
        project = store.get_project(project_id)
        project_audio = store.get_project_audio_path(project_id)
        if project is None or project_audio is None:
            raise ValueError("That saved song was not found.")
        timing_suffix = ".csv"
    else:
        if audio is None or not audio.content:
            raise ValueError("Choose the song audio.")
        if timing is None or not timing.content:
            raise ValueError("Choose the lyric timing file.")
        timing_suffix = Path(timing.filename).suffix.lower()
        if timing_suffix not in content_pack.TIMING_EXTENSIONS:
            raise ValueError("Timing must be a .csv, .json, .rtf or .lrc file.")
    raw_looks = options.get("looks")
    if raw_looks is None:
        raw_looks = [options.get("style", "brat")]
    if not isinstance(raw_looks, list) or not raw_looks:
        raise ValueError("Pick at least one look.")
    look_names: list[str] = []
    for raw in raw_looks:
        if not isinstance(raw, str) or raw not in PACK_STYLE_NAMES:
            raise ValueError("Unknown look.")
        if raw not in look_names:
            look_names.append(raw)
    raw_captions = options.get("captions")
    if raw_captions is None:
        raw_captions = [options.get("caption") or ""]
    if not isinstance(raw_captions, list):
        raise ValueError("Captions are invalid.")
    captions = [str(c).strip()[:PACK_CAPTION_CHARS] for c in raw_captions if str(c or "").strip()]
    if len(captions) > PACK_MAX_CAPTIONS:
        raise ValueError(f"Use at most {PACK_MAX_CAPTIONS} captions.")
    raw_lengths = options.get("hook_lengths")
    if raw_lengths is None:
        raw_lengths = [options.get("hook_length", 20)]
    if not isinstance(raw_lengths, list) or not raw_lengths:
        raise ValueError("Hook lengths are invalid.")
    if len(raw_lengths) > PACK_MAX_HOOK_LENGTHS:
        raise ValueError(f"Use at most {PACK_MAX_HOOK_LENGTHS} hook lengths.")
    try:
        hook_lengths = tuple(max(5.0, min(60.0, float(v))) for v in raw_lengths)
    except (TypeError, ValueError) as exc:
        raise ValueError("Hook lengths must be numbers of seconds.") from exc
    modes = options.get("modes") or ["build", "word"]
    if not isinstance(modes, list):
        raise ValueError("Text styles are invalid.")
    looks = tuple(content_pack.PRESETS[name] for name in look_names)
    pack_options = content_pack.PackOptions(
        style=looks[0],
        modes=content_pack.parse_modes(",".join(str(m) for m in modes)),
        hooks=max(0, min(8, int(options.get("hooks", 3)))),
        hook_length=hook_lengths[0],
        horizontal=bool(options.get("horizontal", True)),
        fps=parse_fraction(options.get("fps", "30"), "FPS"),
        looks=looks,
        captions=tuple(captions),
        hook_lengths=hook_lengths,
        max_projects=PACK_MAX_PROJECTS,
    )
    if project is not None and project_audio is not None:
        audio_name = project_audio.name
        default_name = str(project.get("name") or "") or project_audio.stem
    else:
        audio_name = Path(audio.filename).name or "song.wav"
        default_name = Path(audio_name).stem
    song_name = str(options.get("name") or "").strip()[:120] or default_name
    with tempfile.TemporaryDirectory(prefix="lyric-pack-") as tmp:
        tmp_dir = Path(tmp)
        timing_path = tmp_dir / f"timing{timing_suffix}"
        if project is not None and project_audio is not None:
            audio_path = project_audio
            timing_path.write_text(_saved_song_timing_csv(project), encoding="utf-8")
        else:
            audio_path = tmp_dir / audio_name
            audio_path.write_bytes(audio.content)
            timing_path.write_bytes(timing.content)
        sample = form.get("sample")
        if sample is not None and sample.content:
            sample_path = tmp_dir / "sample.fcpxml"
            sample_path.write_bytes(sample.content)
            pack_options.looks = content_pack.styles_from_sample(pack_options.looks, sample_path)
            pack_options.style = pack_options.looks[0]
        lyrics = form.get("lyrics")
        lyrics_text = lyrics.text if lyrics and lyrics.text.strip() else None
        if lyrics_text is None and project is not None:
            lyrics_text = str(project.get("lyrics_text") or "") or None
        song = content_pack.Song(song_name, audio_path, timing_path, lyrics_text)
        result = content_pack.build_pack(song, pack_options, packs_root or PACKS_ROOT)
    return {
        "ok": True,
        "folder": str(result.folder),
        "fcpxml": str(result.fcpxml),
        "notes": str(result.notes_path),
        "projects": result.projects,
        "warnings": result.warnings,
    }


def open_content_pack(payload: dict[str, object], packs_root: Path | None = None) -> list[str]:
    """Command that reveals a pack in Finder or opens it in Final Cut Pro."""
    root = (packs_root or PACKS_ROOT).resolve()
    path = Path(str(payload.get("path", ""))).resolve()
    if not path.is_relative_to(root) or path.suffix != ".fcpxml" or not path.is_file():
        raise ValueError("That content pack was not found.")
    action = payload.get("action")
    if action == "finder":
        return ["open", "-R", str(path)]
    if action == "fcp":
        return ["open", str(path)]
    raise ValueError("Unknown action.")


def manual_timing_export(
    session: ManualTimingSession, rows: object, grouping: str = "word",
) -> dict[str, object]:
    """Serialize a completed manual session without altering its capture times.

    Manual timing deliberately bypasses normalize_timings(): that function is
    useful for automatic alignment cleanup, but its offset, minimum duration,
    and clip-gap behavior would move hand-captured positions.
    """
    if not isinstance(grouping, str) or grouping not in {"word", "line"}:
        raise ValueError("Grouping must be word or line.")
    snapshots = session.words if grouping == "word" else session.lyric_lines
    noun = "word" if grouping == "word" else "line"
    if not isinstance(rows, list) or len(rows) != len(snapshots):
        raise ValueError(f"Every lyric {noun} must have a timing before export.")
    timings: list[lyric_fcpxml.WordTiming] = []
    for position, (snapshot, row) in enumerate(zip(snapshots, rows), start=1):
        if not isinstance(row, dict):
            raise ValueError(f"{noun.capitalize()} {position} has an invalid timing.")
        expected_text = snapshot["word"] if grouping == "word" else snapshot["text"]
        if str(row.get("word", "")) != str(expected_text):
            raise ValueError(f"{noun.capitalize()} {position} no longer matches this timing session.")
        if row.get("index") not in {None, ""}:
            try:
                submitted_index = int(row["index"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{noun.capitalize()} {position} has an invalid timing.") from exc
            if submitted_index != int(snapshot["index"]):
                raise ValueError(f"{noun.capitalize()} {position} no longer matches this timing session.")
        try:
            start = float(row["start"])
            end = float(row["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{noun.capitalize()} {position} is missing a start or end time.") from exc
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
            raise ValueError(f"{noun.capitalize()} {position} must have a positive audio-relative duration.")
        timings.append(
            lyric_fcpxml.WordTiming(
                index=int(snapshot["index"]),
                word=str(expected_text),
                start=start,
                end=end,
                match_status="manual",
                section_index=int(snapshot["section_index"]),
                section_label=str(snapshot["section_label"]),
                reviewed=True,
            )
        )

    fps = parse_fraction(session.options.get("fps", "30"), "FPS")
    format_name = str(session.options.get("format", "vertical"))
    if format_name not in {"vertical", "horizontal"}:
        raise ValueError("Format must be vertical or horizontal.")
    # Find short pauses from the raw capture timeline, before any frame
    # rounding.  The raw session rows (and their CSV) remain authoritative;
    # this only changes the temporary title clips emitted for Final Cut.
    export_ends = [timing.end for timing in timings]
    for position, timing in enumerate(timings[:-1]):
        next_start = timings[position + 1].start
        gap = Decimal(str(next_start)) - Decimal(str(timing.end))
        if 0 < gap < MANUAL_CLIP_JOIN_GAP_SECONDS:
            export_ends[position] = next_start

    # Nearest-frame starts/ends are the only export adjustment. A very short
    # capture still gets one title frame rather than silently disappearing.
    # Joined ends use the next clip's captured start, so both sides round the
    # shared boundary from precisely the same value.
    def frame_time(seconds: float) -> float:
        return math.floor(seconds * float(fps) + 0.5) / float(fps)

    frame_timings = [
        lyric_fcpxml.WordTiming(
            index=timing.index,
            word=timing.word,
            start=frame_time(timing.start),
            end=max(frame_time(export_ends[position]), frame_time(timing.start) + 1 / float(fps)),
            match_status=timing.match_status,
            section_index=timing.section_index,
            section_label=timing.section_label,
            reviewed=timing.reviewed,
        )
        for position, timing in enumerate(timings)
    ]
    output_prefix = "manual_line" if grouping == "line" else "manual_word"
    output_name = normalize_output_name(session.options.get("output_name", DEFAULT_OUTPUT_NAME))
    xml = lyric_fcpxml.build_fcpxml_text(
        frame_timings,
        fps,
        format_name,
        bool(session.options.get("uppercase", False)),
    )
    return {
        "ok": True,
        "csv_name": f"{output_prefix}_timings.csv",
        "csv_text": lyric_fcpxml.serialize_timings_csv(timings),
        "output_name": output_name,
        "fcpxml": xml,
    }


def build_project_words_from_session(
    session: ManualTimingSession,
    rows: object,
    grouping: str = "word",
) -> list[dict[str, object]]:
    """Validate manual timing rows against a session and return word-level timing dicts."""
    if not isinstance(grouping, str) or grouping not in {"word", "line"}:
        raise ValueError("Grouping must be word or line.")
    snapshots = session.words if grouping == "word" else session.lyric_lines
    noun = "word" if grouping == "word" else "line"
    if not isinstance(rows, list) or len(rows) != len(snapshots):
        raise ValueError(f"Every lyric {noun} must have a timing before saving.")

    timed_words: list[dict[str, object]] = []
    for position, (snapshot, row) in enumerate(zip(snapshots, rows), start=1):
        if not isinstance(row, dict):
            raise ValueError(f"{noun.capitalize()} {position} has an invalid timing.")
        expected_text = snapshot["word"] if grouping == "word" else snapshot["text"]
        if str(row.get("word", "")) != str(expected_text):
            raise ValueError(f"{noun.capitalize()} {position} no longer matches this timing session.")
        if row.get("index") not in {None, ""}:
            try:
                submitted_index = int(row["index"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{noun.capitalize()} {position} has an invalid timing.") from exc
            if submitted_index != int(snapshot["index"]):
                raise ValueError(f"{noun.capitalize()} {position} no longer matches this timing session.")
        try:
            start = float(row["start"])
            end = float(row["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{noun.capitalize()} {position} is missing a start or end time.") from exc
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
            raise ValueError(f"{noun.capitalize()} {position} must have a positive audio-relative duration.")

        if grouping == "word":
            timed_words.append(
                {
                    "index": int(snapshot["index"]),
                    "word": str(snapshot["word"]),
                    "start": round(start, 4),
                    "end": round(end, 4),
                    "line_index": int(snapshot["line_index"]),
                    "section_index": int(snapshot["section_index"]),
                    "section_label": str(snapshot["section_label"]),
                }
            )
        else:
            word_indexes = snapshot.get("word_indexes") or []
            count = len(word_indexes)
            if count <= 0:
                continue
            step = (end - start) / count
            for k, word_idx in enumerate(word_indexes):
                w_snap = session.words[int(word_idx)]
                w_start = start + k * step
                w_end = end if k == count - 1 else start + (k + 1) * step
                timed_words.append(
                    {
                        "index": int(w_snap["index"]),
                        "word": str(w_snap["word"]),
                        "start": round(w_start, 4),
                        "end": round(w_end, 4),
                        "line_index": int(w_snap["line_index"]),
                        "section_index": int(w_snap["section_index"]),
                        "section_label": str(w_snap["section_label"]),
                    }
                )
    return timed_words


def _run_audio_match(
    video_path: Path, project_id: str,
) -> tuple[str | None, str | None, dict[str, object] | None]:
    """Run audio matching for a video against either a specific project or 'auto'."""
    if project_id == "auto":
        candidates: list[dict[str, object]] = []
        names_by_id: dict[str, str] = {}
        for proj in PROJECT_STORE.list_projects():
            pid = str(proj["id"])
            audio_path = PROJECT_STORE.get_project_audio_path(pid)
            if audio_path is None:
                continue
            names_by_id[pid] = str(proj.get("name", ""))
            candidates.append(
                {
                    "id": pid,
                    "audio_path": audio_path,
                    "pcm_cache_path": PROJECT_STORE.get_project_pcm_cache_path(pid),
                }
            )
        if not candidates:
            return None, None, None
        best_id, result = audio_match.match_video_to_best_project(video_path, candidates)
        if best_id is None or result is None:
            return None, None, None
        return best_id, names_by_id.get(best_id, ""), asdict(result)

    project = PROJECT_STORE.get_project(project_id)
    audio_path = PROJECT_STORE.get_project_audio_path(project_id)
    if project is None or audio_path is None:
        raise KeyError("Project not found.")
    result = audio_match.match_video_to_song(
        video_path,
        audio_path,
        song_cache_path=PROJECT_STORE.get_project_pcm_cache_path(project_id),
    )
    return project_id, str(project.get("name", "")), asdict(result)


def _serialize_render_job(job: dict[str, object]) -> dict[str, object]:
    """Format a RenderJobManager record for API responses."""
    out = dict(job)
    if out.get("status") == "completed":
        out["status"] = "done"
    raw_output = str(out.get("output_path") or "")
    filename = Path(raw_output).name if raw_output else ""
    out["filename"] = filename
    url_path = filename
    if raw_output:
        try:
            rel = Path(raw_output).resolve().relative_to(PROJECT_STORE.exports_dir.resolve())
            url_path = quote(rel.as_posix())
        except ValueError:
            url_path = quote(filename)
    if out.get("status") == "done" and filename:
        out["download_url"] = f"/api/studio/exports/{url_path}?download=1"
        out["preview_url"] = f"/api/studio/exports/{url_path}"
    return out


def _build_export_output_path(exports_dir: Path, raw_name: str) -> Path:
    """Create a safe, unique MP4 output path inside exports_dir."""
    exports_root = exports_dir.resolve()
    exports_root.mkdir(parents=True, exist_ok=True)
    base = Path(str(raw_name or "")).name.strip()
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip("._")
    if cleaned.lower().endswith(".mp4"):
        cleaned = cleaned[:-4].strip("._")
    if not cleaned:
        cleaned = "lyric_video"
    filename = f"{cleaned}_{uuid.uuid4().hex[:6]}.mp4"
    candidate = (exports_root / filename).resolve()
    if not candidate.is_relative_to(exports_root):
        raise ValueError("Invalid output filename.")
    return candidate


def _guess_media_content_type(path: Path, fallback: str = "application/octet-stream") -> str:
    ext = path.suffix.lower()
    if ext == ".ttf":
        return "font/ttf"
    if ext == ".woff2":
        return "font/woff2"
    if ext == ".otf":
        return "font/otf"
    if ext == ".mp4":
        return "video/mp4"
    if ext == ".mov":
        return "video/quicktime"
    if ext == ".m4v":
        return "video/x-m4v"
    if ext == ".webm":
        return "video/webm"
    if ext == ".wav":
        return "audio/wav"
    return mimetypes.guess_type(path.name)[0] or fallback


class LyricWebHandler(BaseHTTPRequestHandler):
    server_version = "LyricFCPXML/1.0"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        timing_match = re.fullmatch(r"/api/timing-sessions/([a-f0-9]{32})", path)
        audio_session_match = re.fullmatch(r"/api/timing-sessions/([a-f0-9]{32})/audio", path)
        if timing_match:
            try:
                session = MANUAL_TIMING_SESSIONS.get(timing_match.group(1))
            except KeyError:
                self.send_json({"ok": False, "error": "Timing session has closed."}, HTTPStatus.NOT_FOUND)
                return
            self.send_json(
                {
                    "ok": True,
                    "id": session.identifier,
                    "audio_name": session.audio_name,
                    "audio_url": f"/api/timing-sessions/{session.identifier}/audio",
                    "words": session.words,
                    "lyric_lines": session.lyric_lines,
                    "word_to_line": session.word_to_line,
                    "options": session.options,
                }
            )
            return
        if audio_session_match:
            try:
                session = MANUAL_TIMING_SESSIONS.get(audio_session_match.group(1))
            except KeyError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            content_type = _guess_media_content_type(session.audio_path, "audio/*")
            self.serve_media_file(session.audio_path, content_type)
            return

        if path == "/api/projects":
            self.send_json(
                {
                    "ok": True,
                    "projects": PROJECT_STORE.list_projects(),
                    "library_warning": getattr(PROJECT_STORE, "library_warning", ""),
                }
            )
            return

        project_audio_match = re.fullmatch(r"/api/projects/([A-Za-z0-9_-]+)/audio", path)
        if project_audio_match:
            audio_path = PROJECT_STORE.get_project_audio_path(project_audio_match.group(1))
            if audio_path is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            content_type = _guess_media_content_type(audio_path, "audio/*")
            self.serve_media_file(audio_path, content_type)
            return

        project_match = re.fullmatch(r"/api/projects/([A-Za-z0-9_-]+)", path)
        if project_match:
            project = PROJECT_STORE.get_project(project_match.group(1))
            if project is None:
                self.send_json({"ok": False, "error": "Project not found."}, HTTPStatus.NOT_FOUND)
                return
            self.send_json({"ok": True, "project": project})
            return

        video_match = re.fullmatch(r"/api/studio/videos/([A-Za-z0-9_-]+)", path)
        if video_match:
            video_path = PROJECT_STORE.get_video_path(video_match.group(1))
            if video_path is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            content_type = _guess_media_content_type(video_path, "video/mp4")
            self.serve_media_file(video_path, content_type)
            return

        if path == "/api/presets":
            self.send_json({"ok": True, "presets": PROJECT_STORE.list_presets()})
            return

        if path == "/api/studio/jobs":
            jobs = [_serialize_render_job(j) for j in RENDER_JOBS.list_jobs()]
            self.send_json({"ok": True, "jobs": jobs})
            return

        job_match = re.fullmatch(r"/api/studio/jobs/([A-Za-z0-9_-]+)", path)
        if job_match:
            job = RENDER_JOBS.get_job(job_match.group(1))
            if job is None:
                self.send_json({"ok": False, "error": "Render job not found."}, HTTPStatus.NOT_FOUND)
                return
            self.send_json({"ok": True, "job": _serialize_render_job(job)})
            return

        export_file_match = re.fullmatch(r"/api/studio/exports/([^/]+(?:/[^/]+)?)", path)
        if export_file_match:
            filename = export_file_match.group(1)
            parts = filename.split("/")
            if "\\" in filename or any(part in {"", ".", ".."} for part in parts):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            exports_root = PROJECT_STORE.exports_dir.resolve()
            export_path = (exports_root / filename).resolve()
            if not export_path.is_relative_to(exports_root) or not export_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            download_flag = query.get("download", [""])[0]
            download_name = export_path.name if download_flag in {"1", "true", "yes"} else None
            content_type = _guess_media_content_type(export_path, "video/mp4")
            self.serve_media_file(export_path, content_type, download_name=download_name)
            return

        if path in {"", "/"}:
            self.serve_static_file(STATIC_ROOT / "index.html")
            return
        static_path = (STATIC_ROOT / path.lstrip("/")).resolve()
        if not static_path.is_relative_to(STATIC_ROOT) or not static_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self.serve_static_file(static_path)

    def do_POST(self) -> None:
        path = unquote(self.path.split("?", 1)[0])
        if path == "/api/timing-sessions":
            self.handle_manual_timing_create()
            return
        export_match = re.fullmatch(r"/api/timing-sessions/([a-f0-9]{32})/export", path)
        if export_match:
            try:
                session = MANUAL_TIMING_SESSIONS.get(export_match.group(1))
                payload = self.read_json()
                self.send_json(
                    manual_timing_export(
                        session,
                        payload.get("rows"),
                        payload.get("grouping", "word"),
                    )
                )
            except KeyError:
                self.send_json({"ok": False, "error": "Timing session has closed."}, HTTPStatus.NOT_FOUND)
            except ValueError as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if path == "/api/projects":
            self.handle_project_create()
            return
        project_dup = re.fullmatch(r"/api/projects/([A-Za-z0-9_-]+)/duplicate", path)
        if project_dup:
            try:
                payload = self.read_json()
                studio = payload.get("studio")
                if studio is not None and not isinstance(studio, dict):
                    raise ValueError("studio must be an object.")
                project = PROJECT_STORE.duplicate_project(
                    project_dup.group(1), str(payload.get("name") or ""), studio=studio
                )
                self.send_json({"ok": True, "project": project})
            except KeyError:
                self.send_json({"ok": False, "error": "Project not found."}, HTTPStatus.NOT_FOUND)
            except (ValueError, OSError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        project_audio_swap = re.fullmatch(r"/api/projects/([A-Za-z0-9_-]+)/audio", path)
        if project_audio_swap:
            self.handle_project_audio_swap(project_audio_swap.group(1))
            return
        if path == "/api/studio/upload-video":
            self.handle_studio_upload_video()
            return
        if path == "/api/studio/match":
            self.handle_studio_match()
            return
        if path == "/api/presets":
            self.handle_preset_create()
            return
        if path == "/api/studio/render":
            self.handle_studio_render()
            return
        if path == "/api/studio/trial-reels/plan":
            self.handle_studio_trial_reels_plan()
            return
        if path == "/api/studio/trial-reels":
            self.handle_studio_trial_reels()
            return
        if path == "/api/studio/open-exports":
            try:
                PROJECT_STORE.exports_dir.mkdir(parents=True, exist_ok=True)
                subprocess.run(["open", str(PROJECT_STORE.exports_dir)], check=True, timeout=30)
                self.send_json({"ok": True, "path": str(PROJECT_STORE.exports_dir)})
            except (OSError, subprocess.SubprocessError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if path == "/api/content-pack":
            try:
                self.send_json(make_content_pack(self.read_multipart()))
            except (ValueError, OSError, subprocess.CalledProcessError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if path == "/api/content-pack/open":
            try:
                subprocess.run(open_content_pack(self.read_json()), check=True, timeout=30)
                self.send_json({"ok": True})
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        try:
            payload = self.read_json()
            csv_text = str(payload.get("csv_text", ""))
            if self.path == "/api/compose/export":
                name, xml = build_composition_fcpxml(csv_text, payload.get("options", {}), payload.get("composition"))
                self.send_json({"ok": True, "output_name": name, "fcpxml": xml})
                return
            self.send_error(HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def do_PATCH(self) -> None:
        path = unquote(self.path.split("?", 1)[0])
        project_match = re.fullmatch(r"/api/projects/([A-Za-z0-9_-]+)", path)
        if not project_match:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            payload = self.read_json()
            name = payload.get("name") if "name" in payload else None
            words = payload.get("words") if "words" in payload else None
            lyric_lines = payload.get("lyric_lines") if "lyric_lines" in payload else None
            lyrics_text = payload.get("lyrics_text") if "lyrics_text" in payload else None
            brand_kit = payload.get("brand_kit") if "brand_kit" in payload else None
            studio = payload.get("studio") if "studio" in payload else None
            if studio is not None and not isinstance(studio, dict):
                raise ValueError("studio must be an object.")
            if name is not None and not isinstance(name, str):
                raise ValueError("Project name must be a string.")
            if words is not None and not isinstance(words, list):
                raise ValueError("Words must be a list.")
            if lyric_lines is not None and not isinstance(lyric_lines, list):
                raise ValueError("Lyric lines must be a list.")
            if lyrics_text is not None and not isinstance(lyrics_text, str):
                raise ValueError("Lyrics text must be a string.")
            if brand_kit is not None and not isinstance(brand_kit, dict):
                raise ValueError("brand_kit must be an object.")
            updated = PROJECT_STORE.update_project(
                project_match.group(1),
                name=name,
                words=words,
                lyric_lines=lyric_lines,
                lyrics_text=lyrics_text,
                brand_kit=brand_kit,
                studio=studio,
            )
            self.send_json({"ok": True, "project": updated})
        except KeyError:
            self.send_json({"ok": False, "error": "Project not found."}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def do_DELETE(self) -> None:
        path = unquote(self.path.split("?", 1)[0])
        timing_match = re.fullmatch(r"/api/timing-sessions/([a-f0-9]{32})", path)
        if timing_match:
            MANUAL_TIMING_SESSIONS.delete(timing_match.group(1))
            self.send_json({"ok": True})
            return
        project_match = re.fullmatch(r"/api/projects/([A-Za-z0-9_-]+)", path)
        if project_match:
            if not PROJECT_STORE.delete_project(project_match.group(1)):
                self.send_json({"ok": False, "error": "Project not found."}, HTTPStatus.NOT_FOUND)
                return
            self.send_json({"ok": True})
            return
        preset_match = re.fullmatch(r"/api/presets/([A-Za-z0-9_-]+)", path)
        if preset_match:
            preset_id = preset_match.group(1)
            if preset_id in project_store._BUILTIN_PRESET_IDS:
                self.send_json(
                    {"ok": False, "error": "Built-in presets cannot be deleted."},
                    HTTPStatus.BAD_REQUEST,
                )
                return
            if not PROJECT_STORE.delete_preset(preset_id):
                self.send_json({"ok": False, "error": "Preset not found."}, HTTPStatus.NOT_FOUND)
                return
            self.send_json({"ok": True})
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def handle_manual_timing_create(self) -> None:
        try:
            form = self.read_multipart(max_bytes=MAX_VIDEO_BYTES + MAX_CSV_BYTES)
            audio = form.get("audio")
            if audio is None:
                raise ValueError("Choose a vocal stem before timing words manually.")
            lyrics = form.get("lyrics")
            options_item = form.get("options")
            try:
                options = json.loads(options_item.text if options_item else "{}")
            except json.JSONDecodeError as exc:
                raise ValueError("Manual timing export settings are invalid.") from exc
            if not isinstance(options, dict):
                raise ValueError("Manual timing export settings are invalid.")
            project_name_item = form.get("project_name")
            if project_name_item is not None and project_name_item.text.strip():
                options.setdefault("project_name", project_name_item.text.strip())
            session = MANUAL_TIMING_SESSIONS.create(
                audio.filename, audio.content, lyrics.text if lyrics else "", options,
            )
            self.send_json(
                {"ok": True, "id": session.identifier, "url": f"/timing.html?session={session.identifier}"},
                HTTPStatus.CREATED,
            )
        except ValueError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def handle_project_create(self) -> None:
        try:
            payload = self.read_json()
            session_id = str(payload.get("session_id") or "").strip()
            if not session_id:
                raise ValueError("Missing timing session_id.")
            session = MANUAL_TIMING_SESSIONS.get(session_id)
            grouping = str(payload.get("grouping") or "word")
            timed_words = build_project_words_from_session(session, payload.get("rows"), grouping)
            name = str(payload.get("name") or session.options.get("project_name") or "").strip()
            project = PROJECT_STORE.create_project(
                name=name,
                audio_source_path=session.audio_path,
                audio_bytes=None,
                audio_filename=session.audio_name,
                lyrics_text=session.lyrics_text,
                words=timed_words,
                lyric_lines=session.lyric_lines,
            )
            self.send_json({"ok": True, "project": project}, HTTPStatus.CREATED)
        except KeyError:
            self.send_json({"ok": False, "error": "Timing session has closed."}, HTTPStatus.NOT_FOUND)
        except (ValueError, OSError) as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def handle_project_audio_swap(self, project_id: str) -> None:
        """Replace a saved song's audio with a new file; the lyric timing stays."""
        try:
            form = self.read_multipart(max_bytes=MAX_VIDEO_BYTES + MAX_CSV_BYTES)
            audio = form.get("audio")
            if audio is None or not audio.content:
                raise ValueError("Choose an audio file to swap in.")
            if len(audio.content) > MAX_VIDEO_BYTES:
                raise ValueError("That audio file is too large.")
            project = PROJECT_STORE.replace_project_audio(
                project_id, audio.content, audio.filename or "audio.wav",
            )
            self.send_json({"ok": True, "project": project})
        except KeyError:
            self.send_json({"ok": False, "error": "Saved song not found."}, HTTPStatus.NOT_FOUND)
        except (ValueError, OSError) as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def handle_studio_upload_video(self) -> None:
        try:
            form = self.read_multipart(max_bytes=MAX_VIDEO_BYTES + MAX_CSV_BYTES)
            video = form.get("video")
            if video is None or not video.content:
                raise ValueError("Choose a video file to upload.")
            if len(video.content) > MAX_VIDEO_BYTES:
                raise ValueError("Video file is larger than the 1500 MB local upload limit.")
            video_meta = PROJECT_STORE.save_video(
                filename=video.filename or "video.mp4",
                video_bytes=video.content,
            )
            video_path = PROJECT_STORE.get_video_path(video_meta["id"])
            project_id_field = form.get("project_id")
            project_id = project_id_field.text.strip() if project_id_field else ""
            matched_project_id: str | None = None
            matched_project_name: str | None = None
            match_dict: dict[str, object] | None = None
            if project_id and video_path is not None:
                matched_project_id, matched_project_name, match_dict = _run_audio_match(
                    video_path, project_id,
                )
            self.send_json(
                {
                    "ok": True,
                    "video": video_meta,
                    "video_url": f"/api/studio/videos/{video_meta['id']}",
                    "matched_project_id": matched_project_id,
                    "matched_project_name": matched_project_name,
                    "match": match_dict,
                }
            )
        except KeyError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.NOT_FOUND)
        except (ValueError, OSError, RuntimeError) as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def handle_studio_match(self) -> None:
        try:
            payload = self.read_json()
            video_id = str(payload.get("video_id") or "").strip()
            project_id = str(payload.get("project_id") or "auto").strip()
            if not video_id:
                raise ValueError("Missing video_id.")
            video_path = PROJECT_STORE.get_video_path(video_id)
            if video_path is None:
                self.send_json({"ok": False, "error": "Video not found."}, HTTPStatus.NOT_FOUND)
                return
            matched_id, matched_name, match_dict = _run_audio_match(video_path, project_id)
            self.send_json(
                {
                    "ok": True,
                    "project_id": matched_id,
                    "project_name": matched_name,
                    "match": match_dict,
                }
            )
        except KeyError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.NOT_FOUND)
        except (ValueError, OSError, RuntimeError) as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def handle_preset_create(self) -> None:
        try:
            payload = self.read_json()
            name = payload.get("name")
            style = payload.get("style")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Preset name is required.")
            if not isinstance(style, dict):
                raise ValueError("Preset style must be an object.")
            preset = PROJECT_STORE.save_preset(name, style)
            self.send_json({"ok": True, "preset": preset}, HTTPStatus.CREATED)
        except ValueError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def handle_studio_render(self) -> None:
        try:
            payload = self.read_json()
            raw_items = payload.get("items") if "items" in payload else [payload]
            if not isinstance(raw_items, list) or not raw_items:
                raise ValueError("Provide at least one video render item.")

            prepared: list[dict[str, object]] = []
            for idx, item in enumerate(raw_items, start=1):
                if not isinstance(item, dict):
                    raise ValueError(f"Render item {idx} must be an object.")
                video_id = str(item.get("video_id") or "").strip()
                project_id = str(item.get("project_id") or "").strip()
                if not video_id or not project_id:
                    raise ValueError(f"Render item {idx} requires video_id and project_id.")
                video_meta = PROJECT_STORE.get_video(video_id)
                video_path = PROJECT_STORE.get_video_path(video_id)
                if video_meta is None or video_path is None:
                    raise KeyError(f"Video not found: {video_id}")
                project = PROJECT_STORE.get_project(project_id)
                if project is None:
                    raise KeyError(f"Project not found: {project_id}")
                try:
                    offset_seconds = float(item.get("offset_seconds", 0.0))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Render item {idx} has an invalid offset_seconds.") from exc
                if not math.isfinite(offset_seconds):
                    raise ValueError(f"Render item {idx} has an invalid offset_seconds.")
                try:
                    trim_start_seconds = float(item.get("trim_start_seconds", 0.0))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Render item {idx} has an invalid trim_start_seconds.") from exc
                if not math.isfinite(trim_start_seconds) or trim_start_seconds < 0.0:
                    raise ValueError(f"Render item {idx} has an invalid trim_start_seconds.")
                trim_end_seconds: float | None = None
                if item.get("trim_end_seconds") is not None:
                    try:
                        trim_end_seconds = float(item.get("trim_end_seconds"))
                    except (TypeError, ValueError) as exc:
                        raise ValueError(f"Render item {idx} has an invalid trim_end_seconds.") from exc
                    if not math.isfinite(trim_end_seconds) or trim_end_seconds <= trim_start_seconds + 0.49:
                        raise ValueError(f"Render item {idx} trim_end_seconds must be after trim_start_seconds.")
                style = item.get("style")
                if style is not None and not isinstance(style, dict):
                    raise ValueError(f"Render item {idx} style must be an object.")
                output_frame = str(item.get("output_frame") or "original")
                if output_frame not in video_render.OUTPUT_FRAMES:
                    raise ValueError(f"Render item {idx} has an unknown frame size: {output_frame}.")
                quality = str(item.get("quality") or "1080")
                if quality not in video_render.OUTPUT_QUALITIES:
                    raise ValueError(f"Render item {idx} has an unknown quality: {quality}.")
                sound = str(item.get("sound") or "clip")
                if sound not in {"clip", "song"}:
                    raise ValueError(f"Render item {idx} sound must be clip or song.")
                audio_path = None
                if sound == "song":
                    audio_path = PROJECT_STORE.get_project_audio_path(project_id)
                    if audio_path is None:
                        raise ValueError(f"The song audio for render item {idx} is missing.")
                default_name = f"{project.get('name', 'lyrics')}_{Path(video_meta.get('filename', 'clip')).stem}"
                output_path = _build_export_output_path(
                    PROJECT_STORE.song_exports_dir(project_id),
                    str(item.get("output_name") or default_name),
                )
                prepared.append(
                    {
                        "video_id": video_id,
                        "project_id": project_id,
                        "project_name": str(project.get("name", "")),
                        "video_path": video_path,
                        "output_path": output_path,
                        "words": project.get("words") or [],
                        "lyric_lines": project.get("lyric_lines") or [],
                        "offset_seconds": offset_seconds,
                        "trim_start_seconds": trim_start_seconds,
                        "trim_end_seconds": trim_end_seconds,
                        "style": style,
                        "output_frame": output_frame,
                        "quality": quality,
                        "audio_path": audio_path,
                    }
                )

            submitted_jobs: list[dict[str, object]] = []
            for spec in prepared:
                job_id = RENDER_JOBS.submit_job(
                    video_path=spec["video_path"],
                    output_path=spec["output_path"],
                    words=spec["words"],
                    lyric_lines=spec["lyric_lines"],
                    offset_seconds=spec["offset_seconds"],
                    trim_start_seconds=spec["trim_start_seconds"],
                    trim_end_seconds=spec["trim_end_seconds"],
                    style=spec["style"],
                    output_frame=spec["output_frame"],
                    quality=spec["quality"],
                    audio_path=spec["audio_path"],
                    metadata={
                        "video_id": spec["video_id"],
                        "project_id": spec["project_id"],
                        "project_name": spec["project_name"],
                        "output_name": Path(spec["output_path"]).name,
                    },
                )
                job_record = RENDER_JOBS.get_job(job_id)
                if job_record is not None:
                    submitted_jobs.append(_serialize_render_job(job_record))

            self.send_json({"ok": True, "jobs": submitted_jobs}, HTTPStatus.ACCEPTED)
        except KeyError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.NOT_FOUND)
        except (ValueError, OSError) as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def _resolve_video_duration(self, video_id: str) -> tuple[dict[str, object], Path, float | None]:
        video_meta = PROJECT_STORE.get_video(video_id)
        video_path = PROJECT_STORE.get_video_path(video_id)
        if video_meta is None or video_path is None:
            raise KeyError(f"Video not found: {video_id}")
        raw_dur = video_meta.get("duration")
        duration: float | None = None
        if raw_dur is not None:
            try:
                parsed = float(raw_dur)
                if math.isfinite(parsed) and parsed > 0:
                    duration = parsed
            except (TypeError, ValueError):
                duration = None
        if duration is None:
            try:
                duration = float(video_render.probe_video(video_path)["duration"])
            except Exception:
                duration = None
        return video_meta, video_path, duration

    def _resolve_era_presets(self, project: dict | None) -> list[dict]:
        if not isinstance(project, dict):
            return []
        kit = project.get("brand_kit")
        if not isinstance(kit, dict):
            return []
        raw_ids = kit.get("preset_ids") or []
        if not raw_ids:
            return []
        all_presets = {p["id"]: p for p in PROJECT_STORE.list_presets() if isinstance(p, dict) and p.get("id")}
        return [all_presets[pid] for pid in raw_ids if pid in all_presets]

    def handle_studio_trial_reels_plan(self) -> None:
        try:
            payload = self.read_json()
            video_id = str(payload.get("video_id") or "").strip()
            duration: float | None = None
            if video_id:
                _, _, duration = self._resolve_video_duration(video_id)
            project_id = str(payload.get("project_id") or "").strip()
            project = PROJECT_STORE.get_project(project_id) if project_id else None
            offset_seconds = float(payload.get("offset_seconds", 0.0) or 0.0)
            base_trim_start = max(0.0, float(payload.get("trim_start_seconds", 0.0) or 0.0))
            raw_trim_end = payload.get("trim_end_seconds")
            trim_end_seconds = float(raw_trim_end) if raw_trim_end is not None else None
            style = payload.get("style")
            if style is not None and not isinstance(style, dict):
                raise ValueError("style must be an object.")
            options = payload.get("options")
            if options is not None and not isinstance(options, dict):
                raise ValueError("options must be an object.")
            count = int(payload.get("count", 5))
            seed = int(payload.get("seed", 0))
            era_presets = self._resolve_era_presets(project)
            variations = video_render.generate_trial_variations(
                base_style=style,
                count=count,
                video_duration=duration,
                options=options,
                seed=seed,
                lyric_lines=(project.get("lyric_lines") or []) if project else None,
                offset_seconds=offset_seconds,
                era_presets=era_presets,
                base_trim_start=base_trim_start,
                trim_end_seconds=trim_end_seconds,
            )
            self.send_json({"ok": True, "video_duration": duration, "variations": variations})
        except KeyError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.NOT_FOUND)
        except (ValueError, TypeError, OSError) as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def handle_studio_trial_reels(self) -> None:
        try:
            payload = self.read_json()
            video_id = str(payload.get("video_id") or "").strip()
            project_id = str(payload.get("project_id") or "").strip()
            if not video_id or not project_id:
                raise ValueError("video_id and project_id are required.")
            video_meta, video_path, duration = self._resolve_video_duration(video_id)
            project = PROJECT_STORE.get_project(project_id)
            if project is None:
                raise KeyError(f"Project not found: {project_id}")

            try:
                offset_seconds = float(payload.get("offset_seconds", 0.0))
            except (TypeError, ValueError) as exc:
                raise ValueError("Invalid offset_seconds.") from exc
            if not math.isfinite(offset_seconds):
                raise ValueError("Invalid offset_seconds.")

            base_trim_start = max(0.0, float(payload.get("trim_start_seconds", 0.0) or 0.0))
            raw_trim_end = payload.get("trim_end_seconds")
            trim_end_seconds = float(raw_trim_end) if raw_trim_end is not None else None

            style = payload.get("style")
            if style is not None and not isinstance(style, dict):
                raise ValueError("style must be an object.")
            options = payload.get("options")
            if options is not None and not isinstance(options, dict):
                raise ValueError("options must be an object.")

            output_frame = str(payload.get("output_frame") or "original")
            if output_frame not in video_render.OUTPUT_FRAMES:
                raise ValueError(f"Unknown frame size: {output_frame}.")
            quality = str(payload.get("quality") or "1080")
            if quality not in video_render.OUTPUT_QUALITIES:
                raise ValueError(f"Unknown quality: {quality}.")
            sound = str(payload.get("sound") or "clip")
            if sound not in {"clip", "song"}:
                raise ValueError("sound must be clip or song.")
            audio_path = None
            if sound == "song":
                audio_path = PROJECT_STORE.get_project_audio_path(project_id)
                if audio_path is None:
                    raise ValueError("The song audio for this project is missing.")

            count = int(payload.get("count", 5))
            seed = int(payload.get("seed", 0))
            era_presets = self._resolve_era_presets(project)
            variations = video_render.generate_trial_variations(
                base_style=style,
                count=count,
                video_duration=duration,
                options=options,
                seed=seed,
                lyric_lines=project.get("lyric_lines") or [],
                offset_seconds=offset_seconds,
                era_presets=era_presets,
                base_trim_start=base_trim_start,
                trim_end_seconds=trim_end_seconds,
            )

            stem = str(payload.get("output_prefix") or "").strip() or Path(str(video_meta.get("filename", "clip"))).stem
            submitted_jobs: list[dict[str, object]] = []
            for var in variations:
                idx = int(var["index"])
                output_path = _build_export_output_path(
                    PROJECT_STORE.song_exports_dir(project_id),
                    f"{stem}_trial_{idx:02d}.mp4",
                )
                job_id = RENDER_JOBS.submit_job(
                    video_path=video_path,
                    output_path=output_path,
                    words=project.get("words") or [],
                    lyric_lines=project.get("lyric_lines") or [],
                    offset_seconds=offset_seconds,
                    trim_start_seconds=float(var["trim_start_seconds"]),
                    trim_end_seconds=trim_end_seconds,
                    style=var["style"],
                    output_frame=output_frame,
                    quality=quality,
                    audio_path=audio_path,
                    metadata={
                        "video_id": video_id,
                        "project_id": project_id,
                        "project_name": str(project.get("name", "")),
                        "output_name": Path(output_path).name,
                        "trial_index": idx,
                        "trial_summary": var["summary"],
                    },
                )
                job_record = RENDER_JOBS.get_job(job_id)
                if job_record is not None:
                    submitted_jobs.append(_serialize_render_job(job_record))

            self.send_json({"ok": True, "jobs": submitted_jobs, "variations": variations}, HTTPStatus.ACCEPTED)
        except KeyError as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.NOT_FOUND)
        except (ValueError, TypeError, OSError) as exc:
            self.send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def read_multipart(self, max_bytes: int | None = None) -> dict[str, MultipartField]:
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise ValueError("Request must be multipart form data.")
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            raise ValueError("Request body is empty.")
        limit = max_bytes if max_bytes is not None else (MAX_AUDIO_BYTES + MAX_CSV_BYTES)
        if length > limit:
            raise ValueError("Request is too large.")
        raw_body = self.rfile.read(length)
        raw_message = (
            f"Content-Type: {content_type}\r\n"
            "MIME-Version: 1.0\r\n\r\n"
        ).encode("utf-8") + raw_body
        message = BytesParser(policy=policy.default).parsebytes(raw_message)
        fields: dict[str, MultipartField] = {}
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            filename = part.get_filename() or ""
            fields[name] = MultipartField(
                name=name,
                filename=filename,
                content=part.get_payload(decode=True) or b"",
            )
        return fields

    def read_json(self) -> dict[str, object]:
        content_type = self.headers.get("Content-Type", "")
        if "application/json" not in content_type:
            raise ValueError("Request must be JSON.")
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            raise ValueError("Request body is empty.")
        if length > MAX_CSV_BYTES + 4096:
            raise ValueError("Request is too large.")
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError("Request JSON is invalid.") from exc
        if not isinstance(payload, dict):
            raise ValueError("Request JSON must be an object.")
        return payload

    def serve_media_file(
        self, path: Path, content_type: str, download_name: str | None = None,
    ) -> None:
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        file_size = path.stat().st_size
        range_header = self.headers.get("Range")
        start = 0
        end = file_size - 1
        status = HTTPStatus.OK

        if range_header:
            range_match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
            if not range_match or (not range_match.group(1) and not range_match.group(2)):
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return
            start_str, end_str = range_match.group(1), range_match.group(2)
            if start_str == "":
                suffix_len = int(end_str)
                if suffix_len <= 0 or file_size == 0:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.end_headers()
                    return
                start = max(0, file_size - suffix_len)
                end = file_size - 1
            else:
                start = int(start_str)
                end = int(end_str) if end_str else file_size - 1
                if start >= file_size or end < start:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.end_headers()
                    return
                end = min(end, file_size - 1)
            status = HTTPStatus.PARTIAL_CONTENT

        content_length = (end - start + 1) if file_size > 0 else 0
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(content_length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        if download_name:
            safe_dl = SAFE_FILENAME_RE.sub("_", Path(download_name).name)
            self.send_header("Content-Disposition", f'attachment; filename="{safe_dl}"')
        self.end_headers()

        if content_length == 0:
            return
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = content_length
                while remaining > 0:
                    chunk = handle.read(min(MEDIA_CHUNK_BYTES, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            return

    def serve_static_file(self, path: Path) -> None:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        cached = STATIC_FILE_CACHE.get(path)
        if cached is None or cached[0] != stamp:
            content_type = _guess_media_content_type(path, "application/octet-stream")
            etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
            cached = (stamp, content_type, etag, path.read_bytes())
            STATIC_FILE_CACHE[path] = cached
        _, content_type, etag, body = cached
        if path.parent.name in STATIC_IMMUTABLE_DIRS:
            cache_control = "public, max-age=604800"
        else:
            cache_control = "no-cache"
        if etag in {tag.strip() for tag in self.headers.get("If-None-Match", "").split(",")}:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(body)

    def send_json(
        self, payload: dict[str, object], status: HTTPStatus = HTTPStatus.OK
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


def create_server(host: str, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), LyricWebHandler)


def find_available_port(host: str, start_port: int, attempts: int = 20) -> int:
    for port in range(start_port, start_port + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            if sock.connect_ex((host, port)) != 0:
                return port
    raise RuntimeError("No local port is available for the Lyric FCPXML web UI.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the local Lyric FCPXML web UI.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    try:
        server = create_server(args.host, args.port)
    except OSError as exc:
        port_was_explicit = "--port" in sys.argv[1:]
        if exc.errno != errno.EADDRINUSE or port_was_explicit:
            raise
        port = find_available_port(args.host, args.port + 1)
        server = create_server(args.host, port)
        args.port = port
        print(f"Port {DEFAULT_PORT} is already in use; using {args.port} instead.")

    print(f"Lyric FCPXML web UI: http://{args.host}:{args.port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        server.server_close()
        MANUAL_TIMING_SESSIONS.clear()
        RENDER_JOBS.shutdown(wait=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
