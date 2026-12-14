from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid

import audio_match

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

BUILTIN_PRESETS: list[dict] = [
    {
        "id": "one_word",
        "name": "One Word",
        "builtin": True,
        "style": {
            "font": "TikTokSans",
            "display_mode": "words",
            "words_per_chunk": 1,
            "lines_visible": 1,
            "animation": "pop",
            "text_color": "#FFFFFF",
            "highlight_color": "#FFFFFF",
            "stroke_width": 0,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.65,
            "position_y": 0.50,
            "font_size": 128,
            "uppercase": False,
            "lowercase": True,
            "text_align": "center",
        },
    },
    {
        "id": "quiet_line",
        "name": "Quiet Line",
        "builtin": True,
        "style": {
            "font": "PoppinsLight",
            "display_mode": "lines",
            "words_per_chunk": 4,
            "lines_visible": 1,
            "animation": "fade",
            "text_color": "#FFFFFF",
            "highlight_color": "#FFFFFF",
            "stroke_width": 0,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.65,
            "position_y": 0.74,
            "font_size": 60,
            "uppercase": False,
            "lowercase": True,
            "text_align": "left",
        },
    },
    {
        "id": "stacked_words",
        "name": "Stacked Words",
        "builtin": True,
        "style": {
            "font": "TikTokSans",
            "display_mode": "stack",
            "words_per_chunk": 3,
            "lines_visible": 2,
            "animation": "none",
            "text_color": "#FFFFFF",
            "highlight_color": "#FFFFFF",
            "stroke_width": 0,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.65,
            "position_y": 0.40,
            "font_size": 116,
            "uppercase": False,
            "lowercase": True,
            "text_align": "center",
        },
    },
    {
        "id": "tiktok_classic",
        "name": "TikTok Classic",
        "builtin": True,
        "style": {
            "font": "TikTokSans",
            "display_mode": "words",
            "words_per_chunk": 3,
            "lines_visible": 2,
            "animation": "pop",
            "text_color": "#FFFFFF",
            "highlight_color": "#FFE600",
            "stroke_width": 6,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.65,
            "position_y": 0.55,
            "font_size": 72,
            "uppercase": False,
        },
    },
    {
        "id": "bold_hook",
        "name": "Bold Hook",
        "builtin": True,
        "style": {
            "font": "Anton",
            "display_mode": "words",
            "words_per_chunk": 2,
            "lines_visible": 2,
            "animation": "pop",
            "text_color": "#FFFFFF",
            "highlight_color": "#8ACE00",
            "stroke_width": 8,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.6,
            "position_y": 0.50,
            "font_size": 88,
            "uppercase": True,
        },
    },
    {
        "id": "aesthetic_serif",
        "name": "Aesthetic Serif",
        "builtin": True,
        "style": {
            "font": "InstrumentSerif",
            "display_mode": "lines",
            "words_per_chunk": 4,
            "lines_visible": 2,
            "animation": "fade",
            "text_color": "#F8F5EE",
            "highlight_color": "#FFFFFF",
            "stroke_width": 0,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.5,
            "position_y": 0.62,
            "font_size": 76,
            "uppercase": False,
        },
    },
    {
        "id": "typewriter",
        "name": "Typewriter",
        "builtin": True,
        "style": {
            "font": "CourierPrime",
            "display_mode": "lines",
            "words_per_chunk": 4,
            "lines_visible": 2,
            "animation": "typewriter",
            "text_color": "#FFFFFF",
            "highlight_color": "#FFD166",
            "stroke_width": 0,
            "stroke_color": "#000000",
            "shadow": False,
            "glow": False,
            "box_bg": "#000000",
            "box_opacity": 0.65,
            "position_y": 0.60,
            "font_size": 56,
            "uppercase": False,
        },
    },
    {
        "id": "neon_glow",
        "name": "Neon Glow",
        "builtin": True,
        "style": {
            "font": "Montserrat",
            "display_mode": "words",
            "words_per_chunk": 3,
            "lines_visible": 2,
            "animation": "karaoke",
            "text_color": "#FFFFFF",
            "highlight_color": "#FF2E93",
            "stroke_width": 3,
            "stroke_color": "#180824",
            "shadow": False,
            "glow": True,
            "box_bg": "none",
            "box_opacity": 0.5,
            "position_y": 0.52,
            "font_size": 74,
            "uppercase": True,
        },
    },
    {
        "id": "boxed_caption",
        "name": "Boxed Caption",
        "builtin": True,
        "style": {
            "font": "TikTokSans",
            "display_mode": "lines",
            "words_per_chunk": 4,
            "lines_visible": 1,
            "animation": "slide",
            "text_color": "#111111",
            "highlight_color": "#000000",
            "stroke_width": 0,
            "stroke_color": "#000000",
            "shadow": False,
            "glow": False,
            "box_bg": "#FFFFFF",
            "box_opacity": 0.92,
            "position_y": 0.68,
            "font_size": 58,
            "uppercase": False,
        },
    },
    {
        "id": "lyric_scroll",
        "name": "Lyric Scroll",
        "builtin": True,
        "style": {
            "font": "TikTokSans",
            "display_mode": "scroll",
            "words_per_chunk": 4,
            "lines_visible": 1,
            "animation": "slide",
            "text_color": "#FFFFFF",
            "highlight_color": "#FFFFFF",
            "stroke_width": 0,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.65,
            "position_y": 0.48,
            "position_mode": "fixed",
            "font_size": 64,
            "uppercase": False,
            "lowercase": False,
            "text_align": "left",
        },
    },
    {
        "id": "beat_hop",
        "name": "Beat Hop",
        "builtin": True,
        "style": {
            "font": "Anton",
            "display_mode": "words",
            "words_per_chunk": 2,
            "lines_visible": 1,
            "animation": "pop",
            "text_color": "#FFFFFF",
            "highlight_color": "#FFE600",
            "stroke_width": 6,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.65,
            "position_y": 0.46,
            "position_mode": "bounce",
            "font_size": 92,
            "uppercase": True,
            "lowercase": False,
            "text_align": "center",
        },
    },
    {
        "id": "ping_pong",
        "name": "Ping Pong",
        "builtin": True,
        "style": {
            "font": "Montserrat",
            "display_mode": "words",
            "words_per_chunk": 3,
            "lines_visible": 1,
            "animation": "slide",
            "text_color": "#FFF6D6",
            "highlight_color": "#FFE600",
            "stroke_width": 3,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.65,
            "position_y": 0.46,
            "position_mode": "alternate",
            "font_size": 68,
            "uppercase": False,
            "lowercase": True,
            "text_align": "left",
        },
    },
    {
        "id": "cinema_sub",
        "name": "Cinema Sub",
        "builtin": True,
        "style": {
            "font": "InstrumentSerif",
            "display_mode": "lines",
            "words_per_chunk": 4,
            "lines_visible": 1,
            "animation": "fade",
            "text_color": "#F5E08A",
            "highlight_color": "#FFF6D6",
            "stroke_width": 2,
            "stroke_color": "#111111",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.65,
            "position_y": 0.72,
            "position_mode": "fixed",
            "font_size": 64,
            "uppercase": False,
            "lowercase": False,
            "text_align": "center",
        },
    },
    {
        "id": "pov_top",
        "name": "Top Thought",
        "builtin": True,
        "style": {
            "font": "TikTokSans",
            "display_mode": "lines",
            "words_per_chunk": 4,
            "lines_visible": 2,
            "animation": "fade",
            "text_color": "#FFFFFF",
            "highlight_color": "#FFE600",
            "stroke_width": 0,
            "stroke_color": "#000000",
            "shadow": False,
            "glow": False,
            "box_bg": "#000000",
            "box_opacity": 0.58,
            "position_y": 0.24,
            "position_mode": "fixed",
            "font_size": 54,
            "uppercase": False,
            "lowercase": True,
            "text_align": "center",
        },
    },
    {
        "id": "editorial_drift",
        "name": "Editorial Drift",
        "builtin": True,
        "style": {
            "font": "InstrumentSerif",
            "display_mode": "words",
            "words_per_chunk": 3,
            "lines_visible": 1,
            "animation": "fade",
            "text_color": "#FAF5EB",
            "highlight_color": "#FFFFFF",
            "stroke_width": 0,
            "stroke_color": "#000000",
            "shadow": True,
            "glow": False,
            "box_bg": "none",
            "box_opacity": 0.65,
            "position_y": 0.48,
            "position_mode": "climb",
            "font_size": 74,
            "uppercase": False,
            "lowercase": True,
            "text_align": "center",
        },
    },
]

_BUILTIN_PRESET_IDS = frozenset(preset["id"] for preset in BUILTIN_PRESETS)


SETTINGS_PATH = Path.home() / "Library" / "Application Support" / "Lyric Studio" / "settings.json"

LIBRARY_README = """Lyric Studio Library
====================

Everything the app makes lives in this one folder. Copy or sync this folder
and you take every song, clip and export with you.

  songs/        One folder per song, named after the song.
    <Song Name>__<id>/
      project.json   The song file: lyrics, timing, look, and the saved
                     Studio edit (clip order, trims, hooks, styles).
      <audio file>   The song audio.
      clips/         Video clips saved into this song's edit.
  inbox/        Clips you dropped in but have not saved into a song yet.
  exports/      Finished MP4s, one subfolder per song.
  presets.json  Your saved lyric looks.

Safe to sync with iCloud Drive, Google Drive, Dropbox or an external drive.
Files named audio_8k.npy are speed-up caches; the app rebuilds them if missing.
Do not put this folder inside a GitHub repo: video files are too large.
"""


def _settings_library_dir() -> Path | None:
    data = _read_json(SETTINGS_PATH)
    if isinstance(data, dict):
        raw = data.get("library_dir")
        if isinstance(raw, str) and raw.strip():
            return Path(raw).expanduser()
    return None


def _default_storage_root() -> Path:
    env_dir = os.environ.get("LYRIC_STUDIO_DIR")
    if env_dir:
        return Path(env_dir)
    configured = _settings_library_dir()
    # An unplugged drive or unsynced folder falls back to the local library.
    if configured is not None and (configured.exists() or configured.parent.exists()):
        return configured
    return Path.home() / "Movies" / "Lyric Studio"


def _folder_label(name: str) -> str:
    label = re.sub(r"[^A-Za-z0-9 _-]+", "", name or "").strip()
    label = re.sub(r"\s+", " ", label)[:48].strip()
    return label or "Untitled Song"


def _normalize_brand_kit(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {"preset_ids": [], "color_grade": None}
    raw_ids = raw.get("preset_ids")
    preset_ids: list[str] = []
    if isinstance(raw_ids, list):
        for item in raw_ids:
            pid = str(item or "").strip()
            if pid and _validate_id(pid) and pid not in preset_ids:
                preset_ids.append(pid)
                if len(preset_ids) >= 6:
                    break
    raw_grade = raw.get("color_grade")
    color_grade = str(raw_grade).strip().lower() if isinstance(raw_grade, str) and raw_grade.strip() else None
    return {"preset_ids": preset_ids, "color_grade": color_grade}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_filename(filename: str, fallback: str = "media.bin") -> str:
    base = Path(filename).name.strip() if filename else ""
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        return fallback
    return cleaned


def _validate_id(item_id: str) -> bool:
    return bool(item_id and _SAFE_ID_RE.match(item_id))


def _write_json_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".json_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _read_json(path: Path) -> object | None:
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None


def _write_media_file(dest: Path, data_bytes: bytes | None, source_path: Path | None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if data_bytes is not None:
        dest.write_bytes(data_bytes)
    elif source_path is not None:
        src = Path(source_path)
        if not src.exists():
            raise FileNotFoundError(f"Source file not found: {src}")
        shutil.copy2(src, dest)
    else:
        raise ValueError("Either bytes or source_path must be provided")


class ProjectStore:
    """File-backed store for lyric projects, uploaded videos, exports, and style presets."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else _default_storage_root()
        self.library_warning = ""
        if root is None and not os.environ.get("LYRIC_STUDIO_DIR"):
            configured = _settings_library_dir()
            if configured is not None and configured != self.root:
                self.library_warning = (
                    f"Your library drive is not connected ({configured}). "
                    "Saving to this laptop instead. Plug in the drive and reopen the app."
                )
        # Older libraries used "projects/" and "videos/"; keep reading them.
        legacy_projects = self.root / "projects"
        legacy_videos = self.root / "videos"
        self.projects_dir = legacy_projects if legacy_projects.is_dir() and any(legacy_projects.iterdir()) else self.root / "songs"
        self.videos_dir = legacy_videos if legacy_videos.is_dir() and any(legacy_videos.iterdir()) else self.root / "inbox"
        self.exports_dir = self.root / "exports"
        self.presets_path = self.root / "presets.json"

        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.videos_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        readme = self.root / "README.txt"
        if not readme.exists():
            try:
                readme.write_text(LIBRARY_README, encoding="utf-8")
            except OSError:
                pass

    def song_exports_dir(self, project_id: str) -> Path:
        project = self.get_project(project_id) if project_id else None
        if not project:
            return self.exports_dir
        dest = self.exports_dir / _folder_label(str(project.get("name", "")))
        dest.mkdir(parents=True, exist_ok=True)
        return dest

    # ------------------------------------------------------------------
    # Projects
    # ------------------------------------------------------------------

    def _project_dir(self, project_id: str) -> Path:
        plain = self.projects_dir / project_id
        if plain.is_dir():
            return plain
        for entry in self.projects_dir.glob(f"*__{project_id}"):
            if entry.is_dir():
                return entry
        return plain

    def _new_project_dir(self, project_id: str, name: str) -> Path:
        return self.projects_dir / f"{_folder_label(name)}__{project_id}"

    def _project_meta_path(self, project_id: str) -> Path:
        return self._project_dir(project_id) / "project.json"

    def create_project(
        self,
        name: str,
        audio_source_path: Path | None,
        audio_bytes: bytes | None,
        audio_filename: str,
        lyrics_text: str,
        words: list[dict],
        lyric_lines: list[dict],
    ) -> dict:
        project_id = uuid.uuid4().hex[:12]
        safe_audio_name = _safe_filename(audio_filename, fallback="audio.wav")
        project_dir = self._new_project_dir(project_id, name.strip() or Path(safe_audio_name).stem)
        project_dir.mkdir(parents=True, exist_ok=True)

        audio_dest = project_dir / safe_audio_name
        _write_media_file(audio_dest, audio_bytes, audio_source_path)

        audio_duration = 0.0
        try:
            probe = audio_match.probe_media(audio_dest)
            audio_duration = float(probe.get("duration", 0.0))
        except Exception:
            audio_duration = 0.0

        now = _now_iso()
        project = {
            "id": project_id,
            "name": name.strip() or Path(safe_audio_name).stem,
            "created_at": now,
            "updated_at": now,
            "audio_filename": safe_audio_name,
            "audio_duration": audio_duration,
            "lyrics_text": lyrics_text,
            "words": list(words),
            "lyric_lines": list(lyric_lines),
            "word_count": len(words),
            "line_count": len(lyric_lines),
            "brand_kit": {"preset_ids": [], "color_grade": None},
        }
        _write_json_atomic(self._project_meta_path(project_id), project)
        return project

    def list_projects(self) -> list[dict]:
        items: list[dict] = []
        if not self.projects_dir.exists():
            return items

        for entry in self.projects_dir.iterdir():
            if not entry.is_dir():
                continue
            data = _read_json(entry / "project.json")
            if not isinstance(data, dict):
                continue
            words = data.get("words") or []
            lyric_lines = data.get("lyric_lines") or []
            items.append(
                {
                    "id": data.get("id", entry.name),
                    "name": data.get("name", ""),
                    "created_at": data.get("created_at", ""),
                    "updated_at": data.get("updated_at", ""),
                    "audio_filename": data.get("audio_filename", ""),
                    "audio_duration": float(data.get("audio_duration", 0.0)),
                    "word_count": int(data.get("word_count", len(words))),
                    "line_count": int(data.get("line_count", len(lyric_lines))),
                }
            )

        items.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
        return items

    def get_project(self, project_id: str) -> dict | None:
        if not _validate_id(project_id):
            return None
        data = _read_json(self._project_meta_path(project_id))
        if not isinstance(data, dict):
            return None
        if "brand_kit" not in data:
            data["brand_kit"] = {"preset_ids": [], "color_grade": None}
        else:
            data["brand_kit"] = _normalize_brand_kit(data["brand_kit"])
        return data

    def get_project_audio_path(self, project_id: str) -> Path | None:
        project = self.get_project(project_id)
        if not project:
            return None
        audio_filename = project.get("audio_filename")
        if not audio_filename:
            return None
        path = self._project_dir(project_id) / audio_filename
        return path if path.exists() else None

    def get_project_pcm_cache_path(self, project_id: str) -> Path | None:
        if not _validate_id(project_id):
            return None
        project_dir = self._project_dir(project_id)
        if not project_dir.exists():
            return None
        return project_dir / "audio_8k.npy"

    def update_project(
        self,
        project_id: str,
        name: str | None = None,
        words: list[dict] | None = None,
        lyric_lines: list[dict] | None = None,
        lyrics_text: str | None = None,
        brand_kit: dict | None = None,
        studio: dict | None = None,
    ) -> dict:
        project = self.get_project(project_id)
        if project is None:
            raise KeyError(f"Project not found: {project_id}")
        if studio is not None:
            project["studio"] = self._file_studio_clips(project_id, studio)

        if name is not None:
            project["name"] = name.strip()
        if words is not None:
            project["words"] = list(words)
            project["word_count"] = len(project["words"])
        if lyric_lines is not None:
            project["lyric_lines"] = list(lyric_lines)
            project["line_count"] = len(project["lyric_lines"])
        if lyrics_text is not None:
            project["lyrics_text"] = lyrics_text
        if brand_kit is not None:
            project["brand_kit"] = _normalize_brand_kit(brand_kit)

        project["updated_at"] = _now_iso()
        _write_json_atomic(self._project_meta_path(project_id), project)
        return project

    def replace_project_audio(
        self,
        project_id: str,
        audio_bytes: bytes,
        audio_filename: str,
    ) -> dict:
        """Swap a saved song's audio file (e.g. a new mix) and keep its timing."""
        project = self.get_project(project_id)
        if project is None:
            raise KeyError(f"Project not found: {project_id}")
        if not audio_bytes:
            raise ValueError("Choose an audio file to swap in.")
        project_dir = self._project_dir(project_id)
        safe_audio_name = _safe_filename(audio_filename, fallback="audio.wav")
        # Write beside the old file first, so a failed write keeps the old audio.
        staging = project_dir / f".incoming-{uuid.uuid4().hex[:8]}{Path(safe_audio_name).suffix}"
        _write_media_file(staging, audio_bytes, None)
        try:
            probe = audio_match.probe_media(staging)
        except Exception as exc:
            staging.unlink(missing_ok=True)
            raise ValueError("That file could not be read as audio.") from exc
        if not probe.get("has_audio", True):
            staging.unlink(missing_ok=True)
            raise ValueError("That file has no sound in it.")

        old_name = str(project.get("audio_filename") or "")
        if old_name and old_name != safe_audio_name:
            (project_dir / old_name).unlink(missing_ok=True)
        staging.replace(project_dir / safe_audio_name)
        # The matching fingerprint belongs to the old audio; rebuild it on next match.
        cache = self.get_project_pcm_cache_path(project_id)
        if cache is not None:
            cache.unlink(missing_ok=True)

        project["audio_filename"] = safe_audio_name
        project["audio_duration"] = float(probe.get("duration", 0.0) or 0.0)
        project["audio_replaced_at"] = _now_iso()
        project["updated_at"] = project["audio_replaced_at"]
        _write_json_atomic(self._project_meta_path(project_id), project)
        return project

    # ------------------------------------------------------------------
    # Saved Studio edit (clips that belong to a song)
    # ------------------------------------------------------------------

    _STUDIO_CLIP_DROP = {"job", "jobs", "thumbUrl", "videoUrl"}

    def _file_studio_clips(self, project_id: str, studio: dict) -> dict:
        """Clean the saved edit and move its clip files into the song folder."""
        raw_clips = studio.get("clips") if isinstance(studio, dict) else None
        if not isinstance(raw_clips, list):
            raise ValueError("studio.clips must be a list.")
        clips_root = self._project_dir(project_id) / "clips"
        clean: list[dict] = []
        for raw in raw_clips[:200]:
            if not isinstance(raw, dict):
                continue
            video_id = str(raw.get("videoId") or raw.get("id") or "")
            if not _validate_id(video_id):
                continue
            current = self._video_dir(video_id)
            if not (current / "meta.json").exists():
                continue
            target = clips_root / video_id
            # Only unsorted clips move; a clip already filed in another song stays there.
            if current.parent.resolve() == self.videos_dir.resolve() and not target.exists():
                clips_root.mkdir(parents=True, exist_ok=True)
                shutil.move(str(current), str(target))
            clean.append({k: v for k, v in raw.items() if k not in self._STUDIO_CLIP_DROP})
        return {"clips": clean, "saved_at": _now_iso()}

    def duplicate_project(self, project_id: str, new_name: str, studio: dict | None = None) -> dict:
        """Save As: copy the whole song folder (audio, clips, edit) under a new name."""
        project = self.get_project(project_id)
        if project is None:
            raise KeyError(f"Project not found: {project_id}")
        name = (new_name or "").strip() or f"{project.get('name', 'Song')} copy"
        new_id = uuid.uuid4().hex[:12]
        src = self._project_dir(project_id)
        dest = self._new_project_dir(new_id, name)
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns("audio_8k.npy", ".incoming-*"))
        # Copied clips need fresh ids so each song owns its own files.
        id_map: dict[str, str] = {}
        clips_dir = dest / "clips"
        if clips_dir.is_dir():
            for entry in list(clips_dir.iterdir()):
                meta = _read_json(entry / "meta.json")
                if not entry.is_dir() or not isinstance(meta, dict):
                    continue
                fresh = uuid.uuid4().hex[:12]
                meta["id"] = fresh
                _write_json_atomic(entry / "meta.json", meta)
                entry.rename(clips_dir / fresh)
                id_map[entry.name] = fresh
        now = _now_iso()
        copy_meta = copy.deepcopy(project)
        copy_meta.update({"id": new_id, "name": name, "created_at": now, "updated_at": now})
        if studio is not None:
            if not isinstance(studio.get("clips") if isinstance(studio, dict) else None, list):
                raise ValueError("studio.clips must be a list.")
            copy_meta["studio"] = copy.deepcopy(studio)
        studio = copy_meta.get("studio")
        if isinstance(studio, dict) and isinstance(studio.get("clips"), list):
            for clip in studio["clips"]:
                if isinstance(clip, dict):
                    old = str(clip.get("videoId") or clip.get("id") or "")
                    if old in id_map:
                        clip["videoId"] = id_map[old]
                        old_clip_id = str(clip.get("id") or old)
                        clip["id"] = id_map[old] + old_clip_id[len(old):] if old_clip_id.startswith(old) else id_map[old]
                    clip["projectId"] = new_id
                    clip["projectName"] = name
        _write_json_atomic(dest / "project.json", copy_meta)
        if isinstance(studio, dict) and isinstance(studio.get("clips"), list):
            return self.update_project(new_id, studio=studio)
        return copy_meta

    def delete_project(self, project_id: str) -> bool:
        if not _validate_id(project_id):
            return False
        project_dir = self._project_dir(project_id)
        if not project_dir.exists():
            return False
        shutil.rmtree(project_dir)
        return True

    # ------------------------------------------------------------------
    # Videos
    # ------------------------------------------------------------------

    def _video_dir(self, video_id: str) -> Path:
        inbox = self.videos_dir / video_id
        if inbox.is_dir():
            return inbox
        for entry in self.projects_dir.glob(f"*/clips/{video_id}"):
            if entry.is_dir():
                return entry
        return inbox

    def _video_meta_path(self, video_id: str) -> Path:
        return self._video_dir(video_id) / "meta.json"

    def save_video(
        self,
        filename: str,
        video_bytes: bytes | None = None,
        source_path: Path | None = None,
    ) -> dict:
        video_id = uuid.uuid4().hex[:12]
        video_dir = self.videos_dir / video_id
        video_dir.mkdir(parents=True, exist_ok=True)

        safe_name = _safe_filename(filename, fallback="video.mp4")
        dest_path = video_dir / safe_name
        _write_media_file(dest_path, video_bytes, source_path)

        probe = audio_match.probe_media(dest_path)
        meta = {
            "id": video_id,
            "filename": safe_name,
            "created_at": _now_iso(),
            "duration": float(probe.get("duration", 0.0)),
            "width": int(probe.get("width", 0)),
            "height": int(probe.get("height", 0)),
            "fps": float(probe.get("fps", 0.0)),
            "has_audio": bool(probe.get("has_audio", False)),
            "has_video": bool(probe.get("has_video", False)),
        }
        _write_json_atomic(self._video_meta_path(video_id), meta)
        return meta

    def get_video(self, video_id: str) -> dict | None:
        if not _validate_id(video_id):
            return None
        data = _read_json(self._video_meta_path(video_id))
        return data if isinstance(data, dict) else None

    def get_video_path(self, video_id: str) -> Path | None:
        meta = self.get_video(video_id)
        if not meta:
            return None
        filename = meta.get("filename")
        if not filename:
            return None
        path = self._video_dir(video_id) / filename
        return path if path.exists() else None

    # ------------------------------------------------------------------
    # Presets
    # ------------------------------------------------------------------

    def _load_custom_presets(self) -> list[dict]:
        data = _read_json(self.presets_path)
        if not isinstance(data, list):
            return []
        result = []
        for item in data:
            if isinstance(item, dict) and item.get("id") not in _BUILTIN_PRESET_IDS:
                preset = copy.deepcopy(item)
                preset["builtin"] = False
                result.append(preset)
        return result

    def list_presets(self) -> list[dict]:
        return copy.deepcopy(BUILTIN_PRESETS) + self._load_custom_presets()

    def save_preset(self, name: str, style: dict) -> dict:
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValueError("Preset name must not be empty")

        custom = self._load_custom_presets()
        preset = {
            "id": f"custom_{uuid.uuid4().hex[:10]}",
            "name": cleaned_name,
            "builtin": False,
            "style": copy.deepcopy(style),
        }
        custom.append(preset)
        _write_json_atomic(self.presets_path, custom)
        return copy.deepcopy(preset)

    def delete_preset(self, preset_id: str) -> bool:
        if not preset_id or preset_id in _BUILTIN_PRESET_IDS:
            return False

        custom = self._load_custom_presets()
        remaining = [preset for preset in custom if preset.get("id") != preset_id]
        if len(remaining) == len(custom):
            return False

        _write_json_atomic(self.presets_path, remaining)
        return True
