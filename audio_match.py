from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Iterable

import numpy as np
from scipy import signal

DEFAULT_SAMPLE_RATE = 8000
MAX_EXCERPT_SECONDS = 30.0
MATCH_CONFIDENCE_THRESHOLD = 0.40

_FFMPEG_FALLBACKS = ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg")
_FFPROBE_FALLBACKS = ("/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe")


@dataclass
class MatchResult:
    offset_seconds: float
    confidence: float
    video_duration: float
    song_duration: float
    matched: bool


def find_ffmpeg() -> str:
    """Locate the ffmpeg executable."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in _FFMPEG_FALLBACKS:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise FileNotFoundError("ffmpeg executable not found in PATH or standard Homebrew locations")


def find_ffprobe() -> str:
    """Locate the ffprobe executable."""
    found = shutil.which("ffprobe")
    if found:
        return found
    for candidate in _FFPROBE_FALLBACKS:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise FileNotFoundError("ffprobe executable not found in PATH or standard Homebrew locations")


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str or rate_str in ("0/0", "N/A"):
        return 0.0
    if "/" in rate_str:
        num_str, den_str = rate_str.split("/", 1)
        try:
            num = float(num_str)
            den = float(den_str)
            return num / den if den != 0.0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(rate_str)
    except ValueError:
        return 0.0


def _parse_float(value: object, default: float = 0.0) -> float:
    if value is None or value == "N/A":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def probe_media(path: Path) -> dict:
    """Return basic media metadata using ffprobe."""
    media_path = Path(path)
    if not media_path.exists():
        raise FileNotFoundError(f"Media file not found: {media_path}")

    ffprobe = find_ffprobe()
    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(media_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {media_path}: {proc.stderr.strip()}")

    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    video_stream = None
    audio_stream = None
    for stream in streams:
        codec_type = stream.get("codec_type")
        if codec_type == "video" and video_stream is None:
            disposition = stream.get("disposition") or {}
            if not disposition.get("attached_pic"):
                video_stream = stream
        elif codec_type == "audio" and audio_stream is None:
            audio_stream = stream

    has_video = video_stream is not None
    has_audio = audio_stream is not None

    width = int(video_stream.get("width", 0)) if video_stream else 0
    height = int(video_stream.get("height", 0)) if video_stream else 0

    fps = 0.0
    if video_stream:
        fps = _parse_fps(video_stream.get("avg_frame_rate"))
        if fps <= 0.0:
            fps = _parse_fps(video_stream.get("r_frame_rate"))

    duration = _parse_float(fmt.get("duration"), default=0.0)
    if duration <= 0.0 and video_stream:
        duration = _parse_float(video_stream.get("duration"), default=0.0)
    if duration <= 0.0 and audio_stream:
        duration = _parse_float(audio_stream.get("duration"), default=0.0)

    return {
        "duration": float(duration),
        "width": width,
        "height": height,
        "fps": float(fps),
        "has_audio": has_audio,
        "has_video": has_video,
    }


def extract_audio_wav(media_path: Path, output_wav: Path) -> Path:
    """Extract stereo 44.1kHz PCM WAV audio from any video or audio file."""
    src = Path(media_path)
    dst = Path(output_wav)
    if not src.exists():
        raise FileNotFoundError(f"Media file not found: {src}")

    dst.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_ffmpeg()
    cmd = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "2",
        "-ar",
        "44100",
        "-acodec",
        "pcm_s16le",
        str(dst),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg audio extraction failed: {proc.stderr.strip()}")
    return dst


def decode_mono_pcm(media_path: Path, sample_rate: int = DEFAULT_SAMPLE_RATE) -> np.ndarray:
    """Decode audio stream to a 1D float32 numpy array at the requested sample rate."""
    src = Path(media_path)
    if not src.exists():
        raise FileNotFoundError(f"Media file not found: {src}")

    ffmpeg = find_ffmpeg()
    cmd = [
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg PCM decode failed: {err}")

    if not proc.stdout:
        return np.zeros(0, dtype=np.float32)

    usable_bytes = len(proc.stdout) - (len(proc.stdout) % 4)
    return np.frombuffer(proc.stdout[:usable_bytes], dtype=np.float32).copy()


def load_or_cache_pcm(
    audio_path: Path,
    cache_path: Path | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> np.ndarray:
    """Load cached mono PCM .npy if newer than audio_path, else decode and cache."""
    src = Path(audio_path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")

    cache = Path(cache_path) if cache_path is not None else None
    if cache is not None and cache.exists():
        try:
            if cache.stat().st_mtime >= src.stat().st_mtime:
                cached = np.load(cache)
                if isinstance(cached, np.ndarray) and cached.ndim == 1 and cached.dtype == np.float32:
                    return cached
        except (OSError, ValueError):
            pass

    pcm = decode_mono_pcm(src, sample_rate=sample_rate)

    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(cache.parent), prefix=".pcm_", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                np.save(handle, pcm)
            os.replace(tmp_name, cache)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    return pcm


def _select_loudest_excerpt(clip: np.ndarray, max_samples: int) -> tuple[np.ndarray, int]:
    """Select the loudest contiguous window up to max_samples from clip."""
    if len(clip) <= max_samples:
        return clip, 0

    clip_sq = clip.astype(np.float64) ** 2
    cs = np.empty(len(clip) + 1, dtype=np.float64)
    cs[0] = 0.0
    np.cumsum(clip_sq, out=cs[1:])

    win_energies = cs[max_samples:] - cs[:-max_samples]
    start_idx = int(np.argmax(win_energies))
    return clip[start_idx : start_idx + max_samples], start_idx


def _match_pcm_arrays(
    clip: np.ndarray,
    song: np.ndarray,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> MatchResult:
    video_duration = len(clip) / float(sample_rate)
    song_duration = len(song) / float(sample_rate)

    if len(clip) == 0 or len(song) == 0:
        return MatchResult(
            offset_seconds=0.0,
            confidence=0.0,
            video_duration=video_duration,
            song_duration=song_duration,
            matched=False,
        )

    max_excerpt_samples = int(MAX_EXCERPT_SECONDS * sample_rate)
    excerpt, excerpt_start_idx = _select_loudest_excerpt(clip, max_excerpt_samples)

    song_f64 = song.astype(np.float64)
    song_f64 = song_f64 - np.mean(song_f64)

    excerpt_f64 = excerpt.astype(np.float64)
    excerpt_f64 = excerpt_f64 - np.mean(excerpt_f64)

    song_total_energy = float(np.dot(song_f64, song_f64))
    excerpt_energy = float(np.dot(excerpt_f64, excerpt_f64))
    if song_total_energy < 1e-10 or excerpt_energy < 1e-10:
        return MatchResult(
            offset_seconds=0.0,
            confidence=0.0,
            video_duration=video_duration,
            song_duration=song_duration,
            matched=False,
        )

    if len(excerpt_f64) <= len(song_f64):
        corr = signal.correlate(song_f64, excerpt_f64, mode="valid", method="fft")
        win_len = len(excerpt_f64)
        cs = np.empty(len(song_f64) + 1, dtype=np.float64)
        cs[0] = 0.0
        np.cumsum(song_f64 ** 2, out=cs[1:])
        win_energy = np.maximum(cs[win_len:] - cs[:-win_len], 0.0)
        denom = np.sqrt(excerpt_energy * win_energy) + 1e-9
        norm_corr = corr / denom

        best_idx = int(np.argmax(norm_corr))
        matched_pos_samples = best_idx
    else:
        # Excerpt is longer than song: locate song inside excerpt (yields negative offset).
        corr = signal.correlate(excerpt_f64, song_f64, mode="valid", method="fft")
        win_len = len(song_f64)
        cs = np.empty(len(excerpt_f64) + 1, dtype=np.float64)
        cs[0] = 0.0
        np.cumsum(excerpt_f64 ** 2, out=cs[1:])
        win_energy = np.maximum(cs[win_len:] - cs[:-win_len], 0.0)
        denom = np.sqrt(song_total_energy * win_energy) + 1e-9
        norm_corr = corr / denom

        best_idx = int(np.argmax(norm_corr))
        matched_pos_samples = -best_idx

    peak = float(np.clip(norm_corr[best_idx], 0.0, 1.0))
    if len(norm_corr) > 1:
        median_abs = float(np.median(np.abs(norm_corr)))
        ratio = peak / (median_abs + 1e-9)
        distinct_factor = float(np.clip((ratio - 2.0) / 8.0, 0.0, 1.0))
    else:
        distinct_factor = 1.0

    confidence = float(np.clip(peak * distinct_factor, 0.0, 1.0))
    offset_seconds = (matched_pos_samples - excerpt_start_idx) / float(sample_rate)
    matched = confidence >= MATCH_CONFIDENCE_THRESHOLD

    return MatchResult(
        offset_seconds=float(offset_seconds),
        confidence=confidence,
        video_duration=video_duration,
        song_duration=song_duration,
        matched=matched,
    )


def match_video_to_song(
    video_path: Path,
    song_audio_path: Path,
    song_cache_path: Path | None = None,
) -> MatchResult:
    """Find where video_path's audio aligns within song_audio_path."""
    song = load_or_cache_pcm(
        Path(song_audio_path),
        cache_path=Path(song_cache_path) if song_cache_path is not None else None,
        sample_rate=DEFAULT_SAMPLE_RATE,
    )
    clip = decode_mono_pcm(Path(video_path), sample_rate=DEFAULT_SAMPLE_RATE)
    return _match_pcm_arrays(clip, song, sample_rate=DEFAULT_SAMPLE_RATE)


def match_video_to_best_project(
    video_path: Path,
    projects: Iterable[dict],
) -> tuple[str | None, MatchResult | None]:
    """Match a video clip against a list of projects and return the best candidate."""
    project_list = list(projects)
    if not project_list:
        return None, None

    clip = decode_mono_pcm(Path(video_path), sample_rate=DEFAULT_SAMPLE_RATE)

    best_id: str | None = None
    best_result: MatchResult | None = None

    for project in project_list:
        project_id = project.get("id")
        audio_path_val = project.get("audio_path")
        if not project_id or not audio_path_val:
            continue
        audio_path = Path(audio_path_val)
        if not audio_path.exists():
            continue

        cache_val = project.get("pcm_cache_path")
        cache_path = Path(cache_val) if cache_val else None

        song = load_or_cache_pcm(
            audio_path,
            cache_path=cache_path,
            sample_rate=DEFAULT_SAMPLE_RATE,
        )
        result = _match_pcm_arrays(clip, song, sample_rate=DEFAULT_SAMPLE_RATE)

        if best_result is None or result.confidence > best_result.confidence:
            best_id = str(project_id)
            best_result = result

    return best_id, best_result
