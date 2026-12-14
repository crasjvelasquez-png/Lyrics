from __future__ import annotations

from pathlib import Path
import subprocess
import time

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import chirp

import audio_match
from project_store import BUILTIN_PRESETS, ProjectStore


def _generate_song_signal(duration_s: float = 12.0, sample_rate: int = 44100, seed: int = 42) -> np.ndarray:
    """Create a rich, non-periodic 12s multi-tone + chirp waveform."""
    rng = np.random.default_rng(seed)
    n = int(duration_s * sample_rate)
    t = np.linspace(0.0, duration_s, n, endpoint=False)

    # Sweeping chirps + frequency-modulated tones + shaped noise bursts
    c1 = 0.30 * chirp(t, f0=180.0, f1=1450.0, t1=duration_s, method="quadratic")
    c2 = 0.25 * chirp(t, f0=920.0, f1=260.0, t1=duration_s, method="linear")
    fm = 0.22 * np.sin(2.0 * np.pi * (310.0 * t + 35.0 * np.sin(2.0 * np.pi * 0.45 * t)))
    # Smooth random envelope to vary energy over time
    beats = 0.15 * np.sin(2.0 * np.pi * (550.0 + 180.0 * np.sin(2.0 * np.pi * 0.27 * t)) * t)
    noise = 0.08 * rng.standard_normal(n)

    wave = c1 + c2 + fm + beats + noise
    peak = np.max(np.abs(wave))
    if peak > 0:
        wave = 0.85 * wave / peak
    return wave.astype(np.float32)


def _write_wav(path: Path, samples: np.ndarray, sample_rate: int = 44100) -> Path:
    pcm16 = np.clip(samples, -1.0, 1.0)
    pcm16 = (pcm16 * 32767.0).astype(np.int16)
    wavfile.write(str(path), sample_rate, pcm16)
    return path


def _mux_wav_into_mp4(wav_path: Path, mp4_path: Path, duration_s: float) -> Path:
    ffmpeg = audio_match.find_ffmpeg()
    cmd = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=black:s=160x160:r=24:d={duration_s:.3f}",
        "-i",
        str(wav_path),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-shortest",
        str(mp4_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"ffmpeg mux failed: {proc.stderr}"
    return mp4_path


def test_project_store_crud(tmp_path: Path) -> None:
    store = ProjectStore(root=tmp_path)
    assert (tmp_path / "songs").is_dir()
    assert (tmp_path / "inbox").is_dir()
    assert (tmp_path / "exports").is_dir()

    sr = 44100
    wav1 = _write_wav(tmp_path / "song1.wav", _generate_song_signal(3.0, sr, seed=1), sr)
    wav2 = _write_wav(tmp_path / "song2.wav", _generate_song_signal(2.5, sr, seed=2), sr)

    p1 = store.create_project(
        name="First Song",
        audio_source_path=wav1,
        audio_bytes=None,
        audio_filename="first song.wav",
        lyrics_text="Hello world\nSecond line",
        words=[
            {"word": "Hello", "start": 0.1, "end": 0.5},
            {"word": "world", "start": 0.5, "end": 1.0},
        ],
        lyric_lines=[{"text": "Hello world", "start": 0.1, "end": 1.0}],
    )
    assert p1["name"] == "First Song"
    assert p1["word_count"] == 2
    assert p1["line_count"] == 1
    assert p1["audio_duration"] == pytest.approx(3.0, abs=0.1)

    audio_path = store.get_project_audio_path(p1["id"])
    assert audio_path is not None and audio_path.exists()

    time.sleep(0.01)
    p2 = store.create_project(
        name="Second Song",
        audio_source_path=None,
        audio_bytes=wav2.read_bytes(),
        audio_filename="second.wav",
        lyrics_text="Another lyric",
        words=[{"word": "Another", "start": 0.0, "end": 0.4}],
        lyric_lines=[{"text": "Another lyric", "start": 0.0, "end": 0.8}],
    )

    listed = store.list_projects()
    assert [p["id"] for p in listed] == [p2["id"], p1["id"]]
    assert listed[0]["word_count"] == 1
    assert listed[1]["line_count"] == 1

    time.sleep(0.01)
    updated = store.update_project(
        p1["id"],
        name="First Song (Edited)",
        words=[
            {"word": "Hello", "start": 0.1, "end": 0.5},
            {"word": "world", "start": 0.5, "end": 1.0},
            {"word": "again", "start": 1.0, "end": 1.4},
        ],
        lyrics_text="Hello world again",
    )
    assert updated["name"] == "First Song (Edited)"
    assert updated["word_count"] == 3
    assert updated["lyrics_text"] == "Hello world again"

    # After updating p1, p1 should now be first in list_projects
    listed_after = store.list_projects()
    assert [p["id"] for p in listed_after] == [p1["id"], p2["id"]]

    fetched = store.get_project(p1["id"])
    assert fetched is not None
    assert len(fetched["words"]) == 3

    assert store.delete_project(p1["id"]) is True
    assert store.delete_project(p1["id"]) is False
    assert store.get_project(p1["id"]) is None
    assert [p["id"] for p in store.list_projects()] == [p2["id"]]


def test_project_store_presets_crud(tmp_path: Path) -> None:
    store = ProjectStore(root=tmp_path)

    presets = store.list_presets()
    assert len(presets) == len(BUILTIN_PRESETS) == 15
    builtin_ids = {p["id"] for p in presets}
    assert builtin_ids == {
        "one_word",
        "quiet_line",
        "stacked_words",
        "tiktok_classic",
        "bold_hook",
        "aesthetic_serif",
        "typewriter",
        "neon_glow",
        "boxed_caption",
        "lyric_scroll",
        "beat_hop",
        "ping_pong",
        "cinema_sub",
        "pov_top",
        "editorial_drift",
    }

    # Builtin presets cannot be deleted
    assert store.delete_preset("tiktok_classic") is False
    assert len(store.list_presets()) == 15

    custom = store.save_preset(
        name="My Custom Vibe",
        style={"font": "Anton", "font_size": 80, "text_color": "#FFFFFF"},
    )
    assert custom["builtin"] is False
    assert custom["name"] == "My Custom Vibe"
    assert custom["style"]["font_size"] == 80

    all_presets = store.list_presets()
    assert len(all_presets) == 16
    assert any(p["id"] == custom["id"] for p in all_presets)

    assert store.delete_preset(custom["id"]) is True
    assert store.delete_preset(custom["id"]) is False
    assert len(store.list_presets()) == 15


def test_save_video_and_probe_media(tmp_path: Path) -> None:
    store = ProjectStore(root=tmp_path)
    sr = 44100
    wav = _write_wav(tmp_path / "clip.wav", _generate_song_signal(2.0, sr, seed=7), sr)
    mp4 = _mux_wav_into_mp4(wav, tmp_path / "clip.mp4", duration_s=2.0)

    meta = store.save_video("my clip.mp4", source_path=mp4)
    assert meta["has_video"] is True
    assert meta["has_audio"] is True
    assert meta["width"] == 160
    assert meta["height"] == 160
    assert meta["fps"] == pytest.approx(24.0, abs=0.5)
    assert meta["duration"] == pytest.approx(2.0, abs=0.15)

    fetched = store.get_video(meta["id"])
    assert fetched == meta
    video_path = store.get_video_path(meta["id"])
    assert video_path is not None and video_path.exists()

    extracted = audio_match.extract_audio_wav(video_path, tmp_path / "extracted.wav")
    assert extracted.exists()
    extracted_probe = audio_match.probe_media(extracted)
    assert extracted_probe["has_audio"] is True
    assert extracted_probe["has_video"] is False
    assert extracted_probe["duration"] == pytest.approx(2.0, abs=0.15)


def test_match_video_to_song_accuracy_and_unrelated(tmp_path: Path) -> None:
    sr = 44100
    song_samples = _generate_song_signal(duration_s=12.0, sample_rate=sr, seed=101)
    song_wav = _write_wav(tmp_path / "song.wav", song_samples, sr)

    # Crop 4s segment starting at 5.25s, scale to 0.6x volume + slight noise
    true_offset = 5.25
    clip_duration = 4.0
    start_idx = int(true_offset * sr)
    end_idx = start_idx + int(clip_duration * sr)
    rng = np.random.default_rng(999)
    cropped = 0.6 * song_samples[start_idx:end_idx] + 0.02 * rng.standard_normal(end_idx - start_idx).astype(np.float32)

    clip_wav = _write_wav(tmp_path / "cropped.wav", cropped, sr)
    clip_mp4 = _mux_wav_into_mp4(clip_wav, tmp_path / "cropped.mp4", duration_s=clip_duration)

    cache_path = tmp_path / "song_8k.npy"
    result = audio_match.match_video_to_song(clip_mp4, song_wav, song_cache_path=cache_path)
    assert cache_path.exists()
    assert result.matched is True
    assert result.confidence >= 0.70
    assert abs(result.offset_seconds - true_offset) <= 0.05
    assert result.song_duration == pytest.approx(12.0, abs=0.1)
    assert result.video_duration == pytest.approx(clip_duration, abs=0.15)

    # Second call should reuse cache and produce identical result
    result_cached = audio_match.match_video_to_song(clip_mp4, song_wav, song_cache_path=cache_path)
    assert result_cached.offset_seconds == pytest.approx(result.offset_seconds, abs=1e-6)
    assert result_cached.confidence == pytest.approx(result.confidence, abs=1e-6)

    # Unrelated audio clip should not match
    unrelated_samples = _generate_song_signal(duration_s=4.0, sample_rate=sr, seed=2025)
    # Shift frequencies completely so it's unrelated
    t = np.linspace(0.0, 4.0, len(unrelated_samples), endpoint=False)
    unrelated_samples = (0.4 * np.sin(2.0 * np.pi * (1700.0 * t + 120.0 * np.cos(2.0 * np.pi * 1.9 * t))) + 0.25 * rng.standard_normal(len(t))).astype(np.float32)
    unrelated_wav = _write_wav(tmp_path / "unrelated.wav", unrelated_samples, sr)
    unrelated_mp4 = _mux_wav_into_mp4(unrelated_wav, tmp_path / "unrelated.mp4", duration_s=4.0)

    unrelated_result = audio_match.match_video_to_song(unrelated_mp4, song_wav, song_cache_path=cache_path)
    assert unrelated_result.matched is False
    assert unrelated_result.confidence < 0.35

    # match_video_to_best_project picks the right project
    other_song_wav = _write_wav(tmp_path / "other_song.wav", _generate_song_signal(8.0, sr, seed=777), sr)
    best_id, best_res = audio_match.match_video_to_best_project(
        clip_mp4,
        [
            {"id": "proj_other", "audio_path": other_song_wav},
            {"id": "proj_true", "audio_path": song_wav, "pcm_cache_path": cache_path},
        ],
    )
    assert best_id == "proj_true"
    assert best_res is not None
    assert best_res.matched is True
    assert abs(best_res.offset_seconds - true_offset) <= 0.05


def test_match_video_longer_than_song_negative_offset(tmp_path: Path) -> None:
    sr = 44100
    song_samples = _generate_song_signal(duration_s=4.0, sample_rate=sr, seed=303)
    song_wav = _write_wav(tmp_path / "short_song.wav", song_samples, sr)

    # Video clip starts 1.5s before the song with low-level room noise, then contains the song
    lead_s = 1.5
    rng = np.random.default_rng(304)
    lead = (0.02 * rng.standard_normal(int(lead_s * sr))).astype(np.float32)
    tail = (0.02 * rng.standard_normal(int(1.0 * sr))).astype(np.float32)
    clip_samples = np.concatenate([lead, 0.7 * song_samples, tail])
    clip_wav = _write_wav(tmp_path / "long_clip.wav", clip_samples, sr)

    result = audio_match.match_video_to_song(clip_wav, song_wav)
    assert result.matched is True
    assert result.confidence >= 0.70
    assert abs(result.offset_seconds - (-lead_s)) <= 0.05


def test_project_brand_kit_persists(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path / "store")
    wav_path = _write_wav(tmp_path / "song.wav", _generate_song_signal(2.0, seed=7))
    proj = store.create_project(
        name="Querida",
        audio_source_path=wav_path,
        audio_bytes=None,
        audio_filename="song.wav",
        lyrics_text="hola amor",
        words=[],
        lyric_lines=[],
    )
    assert proj["brand_kit"] == {"preset_ids": [], "color_grade": None}

    updated = store.update_project(
        proj["id"],
        brand_kit={"preset_ids": ["quiet_line", "aesthetic_serif", "quiet_line"], "color_grade": "warm"},
    )
    assert updated["brand_kit"] == {"preset_ids": ["quiet_line", "aesthetic_serif"], "color_grade": "warm"}
    reloaded = store.get_project(proj["id"])
    assert reloaded is not None
    assert reloaded["brand_kit"] == {"preset_ids": ["quiet_line", "aesthetic_serif"], "color_grade": "warm"}

