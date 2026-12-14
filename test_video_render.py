#!/usr/bin/env python3
"""Tests for video_render.py."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import video_render


SAMPLE_WORDS = [
    {"word": "Hola", "start": 0.10, "end": 0.40, "line_index": 0},
    {"word": "mi", "start": 0.40, "end": 0.65, "line_index": 0},
    {"word": "amor", "start": 0.65, "end": 0.95, "line_index": 0},
    {"word": "esta", "start": 0.95, "end": 1.20, "line_index": 0},
    {"word": "noche", "start": 1.25, "end": 1.55, "line_index": 1},
    {"word": "brilla", "start": 1.55, "end": 1.85, "line_index": 1},
    {"word": "sin", "start": 2.10, "end": 2.35, "line_index": 2},
    {"word": "parar", "start": 2.35, "end": 2.70, "line_index": 2},
]

SAMPLE_LYRIC_LINES = [
    {"index": 0, "text": "Hola mi amor esta", "words": ["Hola", "mi", "amor", "esta"], "word_indexes": [0, 1, 2, 3]},
    {"index": 1, "text": "noche brilla", "words": ["noche", "brilla"], "word_indexes": [4, 5]},
    {"index": 2, "text": "sin parar", "words": ["sin", "parar"], "word_indexes": [6, 7]},
]


def _create_test_video(target: Path, width: int = 360, height: int = 640, duration: float = 2.0) -> Path:
    """Generate a tiny MP4 with video + sine-wave audio using ffmpeg."""
    ffmpeg = video_render._find_binary("ffmpeg")
    cmd = [
        ffmpeg,
        "-y",
        "-f", "lavfi",
        "-i", f"color=c=#1e293b:s={width}x{height}:r=24:d={duration}",
        "-f", "lavfi",
        "-i", f"sine=frequency=440:sample_rate=44100:duration={duration}",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-shortest",
        str(target),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to generate test video: {res.stderr}")
    return target


class VideoRenderTests(unittest.TestCase):

    def test_font_files_exist_and_fallback_works(self):
        for key, filename in video_render.FONT_FILES.items():
            resolved = video_render.resolve_font_path(key)
            self.assertEqual(resolved.name, filename)
            self.assertTrue(resolved.is_file(), f"Missing font file for {key}: {resolved}")
            font = video_render.load_font(key, 48, {})
            self.assertIsNotNone(font)

        fallback = video_render.resolve_font_path("NonExistentFont")
        self.assertEqual(fallback.name, "TikTokSans-Bold.ttf")

    def test_build_display_groups_words_mode_respects_lines_and_chunk_size(self):
        groups_3 = video_render.build_display_groups(
            SAMPLE_WORDS,
            SAMPLE_LYRIC_LINES,
            {"display_mode": "words", "words_per_chunk": 3},
        )
        # Line 0 (4 words) -> [3, 1]; Line 1 (2 words) -> [2]; Line 2 (2 words) -> [2]
        chunk_texts = [[w["word"] for w in g["lines"][0]] for g in groups_3]
        self.assertEqual(
            chunk_texts,
            [
                ["Hola", "mi", "amor"],
                ["esta"],
                ["noche", "brilla"],
                ["sin", "parar"],
            ],
        )
        # Tail extension should never overlap the next group's start.
        for prev_g, next_g in zip(groups_3, groups_3[1:]):
            self.assertLessEqual(prev_g["end"], next_g["start"] + 1e-9)
        # Gap between line 1 (end 1.85) and line 2 (start 2.10) allows full +0.15s extension.
        self.assertAlmostEqual(groups_3[2]["end"], 2.00, places=4)
        # Last group extends by +0.15s.
        self.assertAlmostEqual(groups_3[-1]["end"], 2.85, places=4)

        groups_2 = video_render.build_display_groups(
            SAMPLE_WORDS,
            SAMPLE_LYRIC_LINES,
            {"display_mode": "words", "words_per_chunk": 2},
        )
        self.assertEqual(
            [[w["word"] for w in g["lines"][0]] for g in groups_2],
            [
                ["Hola", "mi"],
                ["amor", "esta"],
                ["noche", "brilla"],
                ["sin", "parar"],
            ],
        )

        # Clamping words_per_chunk to 1..8
        groups_clamped = video_render.build_display_groups(
            SAMPLE_WORDS,
            SAMPLE_LYRIC_LINES,
            {"display_mode": "words", "words_per_chunk": 0},
        )
        self.assertEqual(len(groups_clamped), len(SAMPLE_WORDS))

    def test_build_display_groups_lines_mode_pages_lines(self):
        # Also test inferring line_index from lyric_lines when words omit line_index.
        words_no_line_idx = [{k: v for k, v in w.items() if k != "line_index"} for w in SAMPLE_WORDS]

        groups_2 = video_render.build_display_groups(
            words_no_line_idx,
            SAMPLE_LYRIC_LINES,
            {"display_mode": "lines", "lines_visible": 2},
        )
        self.assertEqual(len(groups_2), 2)
        self.assertEqual(len(groups_2[0]["lines"]), 2)
        self.assertEqual(len(groups_2[1]["lines"]), 1)
        self.assertEqual([w["word"] for w in groups_2[0]["lines"][0]], ["Hola", "mi", "amor", "esta"])
        self.assertEqual([w["word"] for w in groups_2[0]["lines"][1]], ["noche", "brilla"])
        self.assertEqual([w["word"] for w in groups_2[1]["lines"][0]], ["sin", "parar"])

        groups_1 = video_render.build_display_groups(
            words_no_line_idx,
            SAMPLE_LYRIC_LINES,
            {"display_mode": "lines", "lines_visible": 1},
        )
        self.assertEqual(len(groups_1), 3)

        groups_3 = video_render.build_display_groups(
            words_no_line_idx,
            SAMPLE_LYRIC_LINES,
            {"display_mode": "lines", "lines_visible": 3},
        )
        self.assertEqual(len(groups_3), 1)
        self.assertEqual(len(groups_3[0]["lines"]), 3)

    def test_render_overlay_frame_animations_and_styles(self):
        groups = video_render.build_display_groups(
            SAMPLE_WORDS,
            SAMPLE_LYRIC_LINES,
            {"display_mode": "words", "words_per_chunk": 3},
        )
        font_cache: dict = {}

        # Outside any active group -> completely transparent
        empty = video_render.render_overlay_frame(360, 640, 0.0, groups, {"animation": "pop"}, font_cache)
        self.assertEqual(empty.size, (360, 640))
        self.assertEqual(empty.mode, "RGBA")
        self.assertIsNone(empty.getbbox())

        for anim in ("pop", "karaoke", "fade", "slide", "typewriter", "none"):
            style = {
                "font": "Montserrat",
                "font_size": 84,
                "uppercase": True,
                "text_color": "#FFFFFF",
                "highlight_color": "#FFE600",
                "stroke_width": 6,
                "stroke_color": "#000000",
                "shadow": True,
                "glow": True,
                "box_bg": "#111111",
                "box_opacity": 0.6,
                "position_y": 0.55,
                "animation": anim,
            }
            frame = video_render.render_overlay_frame(360, 640, 0.50, groups, style, font_cache)
            self.assertEqual(frame.size, (360, 640))
            self.assertEqual(frame.mode, "RGBA")
            bbox = frame.getbbox()
            self.assertIsNotNone(bbox, f"Expected non-empty overlay for animation={anim}")

    def test_render_video_with_lyrics_preserves_video_and_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src_video = _create_test_video(tmp_dir / "input.mp4", width=360, height=640, duration=2.0)
            out_video = tmp_dir / "output.mp4"

            progress_values: list[int] = []
            style = {
                "font": "TikTokSans",
                "font_size": 76,
                "display_mode": "words",
                "words_per_chunk": 3,
                "uppercase": True,
                "text_color": "#FFFFFF",
                "highlight_color": "#FFE600",
                "stroke_width": 6,
                "stroke_color": "#000000",
                "shadow": True,
                "glow": True,
                "box_bg": "#000000",
                "box_opacity": 0.5,
                "position_y": 0.5,
                "animation": "pop",
                "color_grade": "moody",
                "texture_dim": 25,
                "texture_vignette": 40,
                "texture_grain": 20,
            }

            result = video_render.render_video_with_lyrics(
                video_path=src_video,
                output_path=out_video,
                words=SAMPLE_WORDS,
                lyric_lines=SAMPLE_LYRIC_LINES,
                offset_seconds=0.0,
                style=style,
                progress_callback=progress_values.append,
            )

            self.assertEqual(result, out_video)
            self.assertTrue(out_video.is_file())
            self.assertGreater(out_video.stat().st_size, 0)
            self.assertIn(0, progress_values)
            self.assertEqual(progress_values[-1], 100)

            # Verify output streams with ffprobe
            ffprobe = video_render._find_binary("ffprobe")
            probe_res = subprocess.run(
                [ffprobe, "-v", "error", "-print_format", "json", "-show_streams", str(out_video)],
                capture_output=True,
                text=True,
                check=True,
            )
            streams = json.loads(probe_res.stdout).get("streams", [])
            video_streams = [s for s in streams if s.get("codec_type") == "video"]
            audio_streams = [s for s in streams if s.get("codec_type") == "audio"]

            self.assertEqual(len(video_streams), 1)
            self.assertEqual(int(video_streams[0]["width"]), 360)
            self.assertEqual(int(video_streams[0]["height"]), 640)
            self.assertEqual(len(audio_streams), 1, "Expected original audio stream to be preserved")

    def test_render_job_manager_runs_background_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src_video = _create_test_video(tmp_dir / "in_job.mp4", width=360, height=640, duration=1.0)
            out_video = tmp_dir / "out_job.mp4"

            manager = video_render.RenderJobManager(max_workers=1)
            try:
                job_id = manager.submit_job(
                    video_path=src_video,
                    output_path=out_video,
                    words=SAMPLE_WORDS[:4],
                    lyric_lines=SAMPLE_LYRIC_LINES[:1],
                    offset_seconds=0.0,
                    style={"animation": "karaoke"},
                    metadata={"clip": "test"},
                )
                done = manager.wait_for_job(job_id, timeout=30.0)
                self.assertIsNotNone(done)
                assert done is not None
                self.assertEqual(done["status"], "completed")
                self.assertEqual(done["progress"], 100)
                self.assertIsNone(done["error"])
                self.assertTrue(out_video.is_file())
                self.assertEqual(len(manager.list_jobs()), 1)
            finally:
                manager.shutdown(wait=True)

    def test_generate_trial_variations_respects_count_duration_and_options(self):
        base = {
            "font": "TikTokSans",
            "font_size": 72,
            "position_y": 0.55,
            "text_color": "#FFFFFF",
            "highlight_color": "#FFE600",
        }
        # Clamped to max 10 even if 20 is requested
        vars_long = video_render.generate_trial_variations(base, count=20, video_duration=15.0)
        self.assertEqual(len(vars_long), 10)
        trims = [v["trim_start_seconds"] for v in vars_long]
        self.assertIn(2.0, trims)
        self.assertIn(5.0, trims)
        zooms = [v["style"]["video_zoom"] for v in vars_long]
        self.assertTrue(all(1.0 < z <= 1.25 for z in zooms))
        self.assertGreater(len(set(v["style"]["font"] for v in vars_long)), 1)

        # Short clip scales trims down safely
        vars_short = video_render.generate_trial_variations(base, count=4, video_duration=4.0)
        self.assertEqual(len(vars_short), 4)
        self.assertTrue(all(v["trim_start_seconds"] <= 1.8 for v in vars_short))

        # Disabling options keeps base values unchanged
        vars_locked = video_render.generate_trial_variations(
            base,
            count=3,
            video_duration=15.0,
            options={
                "vary_start": False,
                "vary_zoom": False,
                "vary_position": False,
                "vary_font": False,
                "vary_size": False,
                "vary_color": False,
            },
        )
        for v in vars_locked:
            self.assertEqual(v["trim_start_seconds"], 0.0)
            self.assertEqual(v["style"]["video_zoom"], 1.0)
            self.assertEqual(v["style"]["position_y"], 0.55)
            self.assertEqual(v["style"]["font"], "TikTokSans")
            self.assertEqual(v["style"]["font_size"], 72)
            self.assertEqual(v["style"]["text_color"], "#FFFFFF")

    def test_render_video_with_trim_start_and_zoom(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src_video = _create_test_video(tmp_dir / "in_trim.mp4", width=360, height=640, duration=3.5)
            out_video = tmp_dir / "out_trim.mp4"

            video_render.render_video_with_lyrics(
                video_path=src_video,
                output_path=out_video,
                words=SAMPLE_WORDS,
                lyric_lines=SAMPLE_LYRIC_LINES,
                offset_seconds=0.0,
                style={"font": "Montserrat", "video_zoom": 1.08, "position_y": 0.45},
                trim_start_seconds=2.0,
            )

            self.assertTrue(out_video.is_file())
            meta = video_render.probe_video(out_video)
            self.assertEqual(meta["width"], 360)
            self.assertEqual(meta["height"], 640)
            # 3.5s source trimmed by 2.0s should be roughly 1.5s
            self.assertLess(meta["duration"], 2.1)
            self.assertGreater(meta["duration"], 1.0)

    def test_hook_banner_renders_and_fades_out(self) -> None:
        style = {
            **video_render.DEFAULT_STYLE,
            "hook_text": "wrote this at 3am",
            "hook_duration": 3.0,
        }
        # Even with no active lyric group, the hook banner renders during the first 3s
        img_on = video_render.render_overlay_frame(540, 960, 0.5, [], style, clip_time=1.0)
        self.assertGreater(img_on.getchannel("A").getbbox()[2], 0)
        # After hook_duration + fade, the frame should be completely transparent
        img_off = video_render.render_overlay_frame(540, 960, 0.5, [], style, clip_time=4.0)
        self.assertIsNone(img_off.getchannel("A").getbbox())

    def test_trial_variations_intentional_era_lyrics_and_hooks(self) -> None:
        lyric_lines = [
            {"start": 10.0, "end": 12.0, "text": "first lyric line"},
            {"start": 12.5, "end": 14.5, "text": "second lyric line"},
            {"start": 15.0, "end": 17.0, "text": "third lyric line"},
        ]
        era_presets = [
            {"id": "quiet_line", "name": "Quiet Line", "style": {"font": "PoppinsLight", "text_color": "#FFFFFF"}},
            {"id": "aesthetic_serif", "name": "Aesthetic Serif", "style": {"font": "InstrumentSerif", "text_color": "#F8F5EE"}},
        ]
        base = {**video_render.DEFAULT_STYLE, "color_grade": "warm"}
        variations = video_render.generate_trial_variations(
            base_style=base,
            count=4,
            video_duration=20.0,
            options={
                "vary_start": True,
                "snap_to_lyrics": True,
                "use_era_kit": True,
                "hooks": ["hook one", "hook two"],
                "vary_zoom": True,
                "vary_position": True,
            },
            lyric_lines=lyric_lines,
            offset_seconds=10.0,
            era_presets=era_presets,
        )
        self.assertEqual(len(variations), 4)
        self.assertEqual(variations[0]["summary"]["preset_name"], "Quiet Line")
        self.assertEqual(variations[1]["summary"]["preset_name"], "Aesthetic Serif")
        self.assertEqual(variations[0]["style"]["color_grade"], "warm")
        self.assertEqual(variations[0]["summary"]["hook_text"], "hook one")
        self.assertEqual(variations[1]["summary"]["hook_text"], "hook two")
        # Starts should snap to lyric line entrances rather than arbitrary 2.0/5.0s
        self.assertTrue(all(v["summary"]["start_lyric"] for v in variations))

    def test_scroll_mode_builds_and_renders_three_line_window(self) -> None:
        style = {
            **video_render.DEFAULT_STYLE,
            "display_mode": "scroll",
            "text_align": "left",
            "position_y": 0.48,
        }
        groups = video_render.build_display_groups(SAMPLE_WORDS, SAMPLE_LYRIC_LINES, style)
        self.assertEqual(len(groups), 3)
        self.assertTrue(groups[1]["scroll"])
        self.assertIsNotNone(groups[1]["prev_line"])
        self.assertIsNotNone(groups[1]["next_line"])
        self.assertIsNone(groups[0]["prev_line"])
        self.assertIsNone(groups[2]["next_line"])

        # Middle line frame should draw non-empty pixels across prev, current, and next rows
        frame = video_render.render_overlay_frame(540, 960, 1.40, groups, style)
        bbox = frame.getchannel("A").getbbox()
        self.assertIsNotNone(bbox)
        self.assertGreater(bbox[3] - bbox[1], 90)

    def test_dynamic_position_modes_stay_in_safe_zone_and_move_groups(self) -> None:
        for mode in ("bounce", "alternate", "climb"):
            placements = [
                video_render.resolve_group_placement(i, 0.48, "center", mode)
                for i in range(6)
            ]
            # Every group stays inside vertical safe zone [0.18, 0.74]
            for pos_y, align, right_margin in placements:
                self.assertGreaterEqual(pos_y, 0.18)
                self.assertLessEqual(pos_y, 0.74)
                self.assertIn(align, ("left", "center", "right"))
                self.assertGreaterEqual(right_margin, video_render.ALIGN_MARGIN)
            # Groups actually vary position or alignment
            self.assertGreater(len(set(placements)), 1)

        # Render two consecutive groups in bounce mode and verify bounding boxes differ
        style = {
            **video_render.DEFAULT_STYLE,
            "display_mode": "words",
            "words_per_chunk": 2,
            "position_mode": "bounce",
            "position_y": 0.46,
        }
        groups = video_render.build_display_groups(SAMPLE_WORDS, SAMPLE_LYRIC_LINES, style)
        img0 = video_render.render_overlay_frame(540, 960, 0.25, groups, style)
        img1 = video_render.render_overlay_frame(540, 960, 0.80, groups, style)
        bbox0 = img0.getchannel("A").getbbox()
        bbox1 = img1.getchannel("A").getbbox()
        self.assertIsNotNone(bbox0)
        self.assertIsNotNone(bbox1)
        self.assertNotEqual(bbox0, bbox1)


if __name__ == "__main__":
    unittest.main()
