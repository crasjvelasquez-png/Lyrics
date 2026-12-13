import io
import json
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import wave
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import content_pack
import lyric_fcpxml
import web_app
from lyric_fcpxml import WordTiming


FCPXML_DTD = Path(
    "/Applications/Work/Final Cut Pro.app/Contents/Frameworks/"
    "Interchange.framework/Versions/A/Resources/FCPXMLv1_10.dtd"
)


def make_silent_wav_bytes(seconds: float = 30.0, rate: int = 48000) -> bytes:
    """Create an in-memory silent 16-bit mono PCM WAV."""
    frames = int(round(seconds * rate))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


def sample_four_line_timings() -> list[WordTiming]:
    """Return 12 words across 4 lines spaced inside a 30-second song."""
    raw_lines = [
        (["son", "cosas", "mias"], 1.0),
        (["baila", "sin", "parar"], 8.0),
        (["luces", "de", "neón"], 15.0),
        (["noche", "sin", "final"], 22.0),
    ]
    timings: list[WordTiming] = []
    index = 1
    for words, line_start in raw_lines:
        cursor = line_start
        for word in words:
            timings.append(WordTiming(index, word, cursor, cursor + 0.6))
            cursor += 0.8
            index += 1
    return timings


class TimingLoadersTests(unittest.TestCase):

    def test_lines_from_aligner_json_groups_segments_and_continues_indexes(self):
        data = {
            "result": {
                "segments": [
                    {
                        "words": [
                            {"word": "a", "start": 1.0, "end": 1.2},
                            {"word": "b", "start": 1.3, "end": 1.5},
                        ]
                    },
                    {
                        "words": [
                            {"word": "c", "start": 2.0, "end": 2.3},
                            {"word": "d", "start": 2.4, "end": 2.8},
                        ]
                    },
                ]
            }
        }
        lines = content_pack.lines_from_aligner_json(data)
        self.assertEqual(len(lines), 2)
        self.assertEqual([[w.word for w in line] for line in lines], [["a", "b"], ["c", "d"]])
        self.assertEqual([[w.index for w in line] for line in lines], [[1, 2], [3, 4]])

    def test_lines_from_aligner_json_accepts_flat_word_list(self):
        flat = [
            {"word": "hola", "start": 0.5, "end": 0.9},
            {"word": "mundo", "start": 1.0, "end": 1.4},
        ]
        lines = content_pack.lines_from_aligner_json(flat)
        self.assertEqual(len(lines), 1)
        self.assertEqual([w.word for w in lines[0]], ["hola", "mundo"])
        self.assertEqual([w.index for w in lines[0]], [1, 2])

    def test_lines_from_aligner_json_rejects_missing_start(self):
        bad = {"result": {"segments": [{"words": [{"word": "oops", "end": 1.2}]}]}}
        with self.assertRaises(ValueError):
            content_pack.lines_from_aligner_json(bad)

    def test_parse_lrc_and_lines_from_lrc_spread_words_with_estimated_note(self):
        lrc_text = "[00:03.54]son cosas\n[00:07.00]de la vida\n"
        entries = content_pack.parse_lrc(lrc_text)
        self.assertEqual(len(entries), 2)
        self.assertAlmostEqual(entries[0][0], 3.54, places=3)
        self.assertEqual(entries[0][1], "son cosas")

        lines = content_pack.lines_from_lrc(lrc_text)
        self.assertEqual(len(lines), 2)
        first_line = lines[0]
        self.assertEqual([w.word for w in first_line], ["son", "cosas"])
        self.assertAlmostEqual(first_line[0].start, 3.54, places=3)
        self.assertLess(first_line[0].start, first_line[0].end)
        self.assertLessEqual(first_line[0].end, first_line[1].start)
        self.assertLess(first_line[1].start, first_line[1].end)
        self.assertLessEqual(first_line[-1].end, 7.0)

        with tempfile.TemporaryDirectory() as tmp:
            lrc_path = Path(tmp) / "song.lrc"
            lrc_path.write_text(lrc_text, encoding="utf-8")
            loaded_lines, notes = content_pack.load_lines(lrc_path)
        self.assertEqual(len(loaded_lines), 2)
        self.assertTrue(any("estimated" in note.lower() for note in notes))

    def test_read_text_maybe_rtf_and_load_lines_from_rtf(self):
        if not shutil.which("textutil"):
            self.skipTest("textutil not available")
        payload = {
            "result": {
                "segments": [
                    {
                        "words": [
                            {"word": "noche", "start": 0.5, "end": 0.9},
                            {"word": "clara", "start": 1.0, "end": 1.5},
                        ]
                    }
                ]
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            txt_path = tmp_dir / "timing.txt"
            rtf_path = tmp_dir / "timing.rtf"
            txt_path.write_text(json.dumps(payload), encoding="utf-8")
            subprocess.run(
                ["textutil", "-convert", "rtf", "-output", str(rtf_path), str(txt_path)],
                check=True,
                capture_output=True,
            )
            extracted = content_pack.read_text_maybe_rtf(rtf_path)
            self.assertEqual(json.loads(extracted), payload)
            lines, _notes = content_pack.load_lines(rtf_path)
        self.assertEqual([[w.word for w in line] for line in lines], [["noche", "clara"]])

    def test_lines_from_flat_words_follows_lyrics_or_splits_on_gaps(self):
        words = [
            WordTiming(1, "uno", 0.0, 0.3),
            WordTiming(2, "dos", 0.4, 0.7),
            WordTiming(3, "tres", 1.5, 1.8),  # gap 0.8s > 0.6s
            WordTiming(4, "cuatro", 1.9, 2.2),
            WordTiming(5, "cinco", 2.3, 2.6),
        ]
        by_lyrics = content_pack.lines_from_flat_words(words, "uno dos tres\ncuatro cinco")
        self.assertEqual(
            [[w.word for w in line] for line in by_lyrics],
            [["uno", "dos", "tres"], ["cuatro", "cinco"]],
        )

        by_gaps = content_pack.lines_from_flat_words(words)
        self.assertEqual(
            [[w.word for w in line] for line in by_gaps],
            [["uno", "dos"], ["tres", "cuatro", "cinco"]],
        )

    def test_check_timing_warns_for_short_lyrics_on_long_audio_and_is_quiet_for_normal(self):
        short_lines = [[WordTiming(1, "solo", 1.0, 2.0), WordTiming(2, "esto", 2.2, 15.0)]]
        warnings = content_pack.check_timing(short_lines, audio_seconds=180.0)
        self.assertTrue(warnings)

        normal_lines = [
            [WordTiming(1, "inicio", 2.0, 3.0)],
            [WordTiming(2, "medio", 50.0, 52.0)],
            [WordTiming(3, "final", 105.0, 112.0)],
        ]
        self.assertEqual(content_pack.check_timing(normal_lines, audio_seconds=120.0), [])


class HooksFontAndLayoutTests(unittest.TestCase):

    def _make_song_lines(self, texts_and_starts: list[tuple[str, float]]) -> list[content_pack.Line]:
        lines: list[content_pack.Line] = []
        index = 1
        for text, start in texts_and_starts:
            words = text.split()
            line: content_pack.Line = []
            cursor = start
            for word in words:
                line.append(WordTiming(index, word, cursor, cursor + 0.6))
                cursor += 0.8
                index += 1
            lines.append(line)
        return lines

    def test_pick_hooks_prefers_repeated_lines_avoids_overlap_and_respects_count(self):
        # One line ("this is the hook") repeats 3 times across distinct blocks.
        lines = self._make_song_lines([
            ("this is the hook", 1.0),
            ("unique line alpha", 6.0),
            ("unique line beta", 11.0),
            ("unique line gamma", 16.0),
            ("this is the hook", 35.0),
            ("unique line delta", 40.0),
            ("unique line epsilon", 45.0),
            ("unique line zeta", 50.0),
            ("this is the hook", 70.0),
            ("unique line eta", 75.0),
            ("unique line theta", 80.0),
            ("unique line iota", 85.0),
        ])

        self.assertEqual(content_pack.pick_hooks(lines, count=0), [])

        hooks = content_pack.pick_hooks(lines, count=3)
        self.assertEqual(len(hooks), 3)
        self.assertEqual([h.label for h in hooks], ["hook 1", "hook 2", "hook 3"])
        self.assertEqual(content_pack.normalize_line(lines[hooks[0].first_line]), "this is the hook")
        self.assertAlmostEqual(hooks[0].start, 0.7, places=2)
        for prev, curr in zip(hooks, hooks[1:]):
            self.assertLessEqual(prev.end, curr.start)

        # Even when unique verse lines open the song, count=1 picks the repeated line.
        verse_first = self._make_song_lines([
            ("opening verse line one", 1.0),
            ("opening verse line two", 6.0),
            ("opening verse line three", 11.0),
            ("opening verse line four", 16.0),
            ("this is the hook", 35.0),
            ("unique line delta", 40.0),
            ("unique line epsilon", 45.0),
            ("unique line zeta", 50.0),
            ("this is the hook", 70.0),
            ("unique line eta", 75.0),
            ("unique line theta", 80.0),
            ("unique line iota", 85.0),
            ("this is the hook", 105.0),
            ("unique line kappa", 110.0),
            ("unique line lambda", 115.0),
            ("unique line mu", 120.0),
        ])
        top = content_pack.pick_hooks(verse_first, count=1)
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0].label, "hook 1")
        self.assertEqual(content_pack.normalize_line(verse_first[top[0].first_line]), "this is the hook")
        self.assertAlmostEqual(top[0].start, 34.7, places=2)

    def test_font_metrics_arial_narrow(self):
        font_path = content_pack.find_font_file("Arial Narrow")
        if font_path is None:
            self.skipTest("Arial Narrow font not found")
        metrics = content_pack.FontMetrics(font_path)
        width_a = metrics.width("a", 100)
        width_ab = metrics.width("ab", 100)
        self.assertGreater(width_a, 0)
        self.assertGreater(width_ab, width_a)

    def test_font_metrics_fallback_without_font_file(self):
        metrics = content_pack.FontMetrics(None)
        self.assertAlmostEqual(metrics.width("abcd", 100), 4 * 0.45 * 100)
        self.assertAlmostEqual(metrics.width("a", 80), 0.45 * 80)

    def test_layout_place_modes_build_word_line(self):
        style = content_pack.PRESETS["brat"]
        canvas = content_pack.CANVASES["vertical"]
        layout = content_pack.Layout(style, canvas, Fraction(30))
        three_word_line = [
            [
                WordTiming(1, "uno", 1.0, 1.4),
                WordTiming(2, "dos", 1.5, 1.9),
                WordTiming(3, "tres", 2.0, 2.5),
            ]
        ]

        for mode in ("build", "word", "line"):
            with self.subTest(mode=mode):
                placed = layout.place(three_word_line, mode)
                self.assertTrue(placed)
                for item in placed:
                    self.assertGreater(item.end, item.start)

        build_items = layout.place(three_word_line, "build")
        last_word_items = [p for p in build_items if p.text == "tres"]
        self.assertTrue(last_word_items)
        last_start = last_word_items[0].start
        active_at_last = [p for p in build_items if p.start <= last_start < p.end]
        self.assertIn("tres", [p.text for p in active_at_last])
        for item in build_items:
            self.assertLessEqual(abs(item.x), canvas.text_width / 2 + 1)

        word_items = layout.place(three_word_line, "word")
        self.assertEqual([p.text for p in word_items], ["uno", "dos", "tres"])
        for item in word_items:
            self.assertEqual(item.x, 0)


class BuildPackAndStyleTests(unittest.TestCase):

    def _build_temp_pack(self, tmp_dir: Path, style_name: str = "brat") -> content_pack.PackResult:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        wav_path = tmp_dir / "demo.wav"
        wav_path.write_bytes(make_silent_wav_bytes(30.0))
        csv_path = tmp_dir / "timings.csv"
        csv_path.write_text(
            lyric_fcpxml.serialize_timings_csv(sample_four_line_timings()),
            encoding="utf-8",
        )
        song = content_pack.Song("Demo Song", wav_path, csv_path)
        options = content_pack.PackOptions(
            style=content_pack.PRESETS[style_name],
            modes=("build", "word"),
            hooks=1,
            horizontal=True,
            fps=Fraction(30),
        )
        return content_pack.build_pack(song, options, tmp_dir / "out")

    def test_build_pack_end_to_end_brat_and_reel_styles(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            brat_result = self._build_temp_pack(tmp_dir / "brat_run", style_name="brat")

            self.assertTrue(brat_result.fcpxml.is_file())
            root = ET.parse(brat_result.fcpxml).getroot()

            projects = root.findall(".//project")
            self.assertEqual(len(projects), len(brat_result.projects))
            self.assertGreater(len(projects), 0)

            ids = [el.get("id") for el in root.iter() if "id" in el.attrib]
            self.assertTrue(ids)
            self.assertEqual(len(ids), len(set(ids)))

            titles = root.findall(".//title")
            self.assertTrue(titles)
            for title in titles:
                transform = title.find("adjust-transform")
                self.assertIsNotNone(transform)
                px_str, py_str = transform.get("position").split()
                self.assertGreaterEqual(float(px_str), -60.0)
                self.assertLessEqual(float(px_str), 60.0)
                self.assertGreaterEqual(float(py_str), -60.0)
                self.assertLessEqual(float(py_str), 60.0)

            audio_clips = root.findall(".//asset-clip[@lane='-1']")
            self.assertEqual(len(audio_clips), len(projects))

            bg_png = brat_result.folder / "media" / "background 1080x1920.png"
            self.assertTrue(bg_png.is_file())
            self.assertTrue(bg_png.read_bytes().startswith(b"\x89PNG"))

            self.assertTrue(brat_result.notes_path.is_file())
            self.assertEqual(brat_result.notes_path.name, "posting notes.md")
            srt_path = brat_result.folder / "Demo Song lyrics.srt"
            self.assertTrue(srt_path.is_file())

            # "reel" style has no solid background: spine uses <gap> instead of <video>.
            reel_result = self._build_temp_pack(tmp_dir / "reel_run", style_name="reel")
            reel_root = ET.parse(reel_result.fcpxml).getroot()
            self.assertEqual(len(reel_root.findall(".//spine/gap")), len(reel_result.projects))
            self.assertEqual(reel_root.findall(".//spine/video"), [])

    def test_build_pack_fcpxml_validates_against_dtd(self):
        if not shutil.which("xmllint"):
            self.skipTest("xmllint not available")
        if not FCPXML_DTD.is_file():
            self.skipTest(f"FCPXML DTD not found at {FCPXML_DTD}")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dtd_copy = tmp_dir / "FCPXMLv1_10.dtd"
            shutil.copy2(FCPXML_DTD, dtd_copy)
            result = self._build_temp_pack(tmp_dir / "pack", style_name="brat")
            proc = subprocess.run(
                ["xmllint", "--noout", "--dtdvalid", str(dtd_copy), str(result.fcpxml)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_style_from_sample_extracts_style_and_rejects_missing_title(self):
        sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.10">
  <resources>
    <effect id="r9" uid=".../Custom Title.moti" name="Custom"/>
    <effect id="r8" uid=".../Gaussian.moef" name="Gaussian"/>
  </resources>
  <library>
    <event name="Sample">
      <project name="Sample">
        <sequence duration="5s">
          <spine>
            <gap offset="0s" duration="5s">
              <title ref="r9" lane="1" offset="0s" name="Sample" duration="2s" start="0s">
                <text><text-style ref="ts1">hello</text-style></text>
                <text-style-def id="ts1">
                  <text-style font="Futura" fontSize="200" fontColor="1 0 0 1"/>
                </text-style-def>
                <adjust-transform scale="1.2 1"/>
                <filter-video ref="r8"><param name="Amount" key="1" value="5"/></filter-video>
              </title>
            </gap>
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""
        no_title_xml = """<?xml version="1.0" encoding="UTF-8"?>
<fcpxml version="1.10"><resources/><library/></fcpxml>
"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sample_path = tmp_dir / "sample.fcpxml"
            sample_path.write_text(sample_xml, encoding="utf-8")
            style = content_pack.style_from_sample(content_pack.PRESETS["brat"], sample_path)
            self.assertEqual(style.font, "Futura")
            self.assertEqual(style.size, 200)
            self.assertEqual(style.text_color, "#FF0000")
            self.assertAlmostEqual(style.stretch, 1.2)
            self.assertEqual(style.title_uid, ".../Custom Title.moti")
            self.assertEqual(len(style.filters), 1)
            self.assertIn('ref="{REF}"', style.filters[0][2])

            # One look: the sample colour wins. Several looks: each keeps its own colour.
            single = content_pack.styles_from_sample((content_pack.PRESETS["noir"],), sample_path)
            self.assertEqual(single[0].text_color, "#FF0000")
            looks = (content_pack.PRESETS["brat"], content_pack.PRESETS["noir"])
            several = content_pack.styles_from_sample(looks, sample_path)
            self.assertEqual([s.text_color for s in several], ["#000000", "#FFFFFF"])
            self.assertTrue(all(s.font == "Futura" for s in several))
            args = content_pack.parse_args(["--looks", "brat,noir", "--style-sample", str(sample_path)])
            cli_looks = content_pack.options_from_args(args).looks
            self.assertEqual([s.text_color for s in cli_looks], ["#000000", "#FFFFFF"])

            empty_path = tmp_dir / "empty.fcpxml"
            empty_path.write_text(no_title_xml, encoding="utf-8")
            with self.assertRaises(ValueError):
                content_pack.style_from_sample(content_pack.PRESETS["brat"], empty_path)


class VariantPackTests(unittest.TestCase):

    def _setup(self, tmp_dir: Path, timings=None, seconds: float = 30.0):
        tmp_dir.mkdir(parents=True, exist_ok=True)
        wav_path = tmp_dir / "demo.wav"
        wav_path.write_bytes(make_silent_wav_bytes(seconds))
        csv_path = tmp_dir / "timings.csv"
        csv_path.write_text(
            lyric_fcpxml.serialize_timings_csv(timings or sample_four_line_timings()), encoding="utf-8"
        )
        return content_pack.Song("Demo Song", wav_path, csv_path)

    def _plan(self, song, options):
        lines, _ = content_pack.load_lines(song.timing)
        audio = content_pack.probe_audio(song.audio)
        return content_pack.plan_projects(song, lines, audio, options)

    def _variant_options(self, **extra):
        presets = content_pack.PRESETS
        values = dict(
            style=presets["brat"], modes=("build", "word"), hooks=2, hook_length=10.0,
            looks=(presets["noir"], presets["pop"]),
            captions=("pov: {line}", "second caption"), hook_lengths=(8.0, 12.0),
        )
        values.update(extra)
        return content_pack.PackOptions(**values)

    def test_new_presets_exist_and_old_ones_unchanged(self):
        presets = content_pack.PRESETS
        self.assertEqual(presets["noir"].background, "#000000")
        self.assertEqual(presets["noir"].text_color, "#FFFFFF")
        self.assertEqual(presets["pop"].background, "#FF5CA8")
        self.assertEqual(presets["poster"].case, "upper")
        for name in ("noir", "pop", "poster"):
            self.assertEqual(presets[name].font, "Arial Narrow")
        self.assertEqual(presets["brat"].background, "#8ACE00")
        self.assertEqual(presets["deluxe"].background, "#FFFFFF")
        self.assertIsNone(presets["reel"].background)

    def test_default_plan_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            song = self._setup(Path(tmp))
            options = content_pack.PackOptions(content_pack.PRESETS["brat"], hooks=1)
            specs = self._plan(song, options)
            self.assertEqual(
                [s.name for s in specs],
                [
                    "Demo Song - full song - vertical",
                    "Demo Song - full song - horizontal",
                    "Demo Song - hook 1 - words build up",
                    "Demo Song - hook 1 - one word",
                ],
            )
            self.assertTrue(all(s.caption is None for s in specs))

    def test_multi_look_caption_length_plan_has_unique_names_and_variety(self):
        with tempfile.TemporaryDirectory() as tmp:
            song = self._setup(Path(tmp))
            specs = self._plan(song, self._variant_options())
            names = [s.name for s in specs]
            self.assertEqual(len(names), len(set(names)))
            for name in names:
                self.assertTrue(name.isascii())
                self.assertFalse(set(name) & set("/:\\"))
            hooks = [s for s in specs if s.label.startswith("hook")]
            self.assertEqual({s.style.name for s in hooks}, {"noir", "pop"})
            self.assertTrue(all(s.label.endswith("s") for s in hooks))
            self.assertTrue(any(n.endswith(" - noir") for n in names))
            self.assertEqual(specs[0].style.name, "noir")
            self.assertEqual(specs[0].caption, "pov: son cosas mias")
            hook_captions = {s.caption for s in hooks}
            self.assertIn("second caption", hook_captions)
            self.assertTrue(any(c.startswith("pov: ") for c in hook_captions))
            # order: hook, then look, then mode
            first_hook = [s for s in hooks if s.label == hooks[0].label]
            self.assertEqual(
                [(s.style.name, s.mode) for s in first_hook],
                [("noir", "build"), ("noir", "word"), ("pop", "build"), ("pop", "word")],
            )

    def test_captions_do_not_stick_to_one_mode_or_look(self):
        with tempfile.TemporaryDirectory() as tmp:
            song = self._setup(Path(tmp))
            options = self._variant_options(captions=("A", "B"), hook_lengths=())
            hooks = [s for s in self._plan(song, options) if s.label.startswith("hook")]
            for mode in ("build", "word"):
                self.assertEqual({s.caption for s in hooks if s.mode == mode}, {"A", "B"})
            for look in ("noir", "pop"):
                self.assertEqual({s.caption for s in hooks if s.style.name == look}, {"A", "B"})

    def test_cli_rejects_colour_overrides_with_several_looks(self):
        for flag in (["--background", "#FFFFFF"], ["--text-color", "#000000"]):
            args = content_pack.parse_args(["--looks", "brat,noir", *flag])
            with self.assertRaises(ValueError):
                content_pack.options_from_args(args)
        args = content_pack.parse_args(["--looks", "noir", "--background", "#111111"])
        self.assertEqual(content_pack.options_from_args(args).looks[0].background, "#111111")

    def test_multi_look_pack_assets_and_dtd(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            song = self._setup(tmp_dir)
            options = self._variant_options(looks=(
                content_pack.PRESETS["brat"], content_pack.PRESETS["noir"], content_pack.PRESETS["pop"],
            ))
            result = content_pack.build_pack(song, options, tmp_dir / "out")
            media = result.folder / "media"
            self.assertTrue((media / "background 1080x1920.png").is_file())
            self.assertTrue((media / "background 1080x1920 000000.png").is_file())
            self.assertTrue((media / "background 1080x1920 FF5CA8.png").is_file())
            root = ET.parse(result.fcpxml).getroot()
            backgrounds = [a for a in root.iter("asset") if a.get("name", "").startswith("background 1080x1920")]
            self.assertEqual(len(backgrounds), 3)
            self.assertEqual(len({a.get("id") for a in backgrounds}), 3)
            titles = [t.get("name") for t in root.iter("title")]
            self.assertTrue(any(t.startswith("caption: pov: ") for t in titles))
            self.assertTrue(any(t == "caption: second caption" for t in titles))
            names = [p.get("name") for p in root.iter("project")]
            self.assertEqual(len(names), len(set(names)))
            notes = result.notes_path.read_text(encoding="utf-8")
            self.assertIn("| Look | Caption |", notes)
            self.assertIn("Test one change at a time", notes)
            self.assertIn("noir", notes)

            if not shutil.which("xmllint"):
                self.skipTest("xmllint not available")
            if not FCPXML_DTD.is_file():
                self.skipTest(f"FCPXML DTD not found at {FCPXML_DTD}")
            dtd_copy = tmp_dir / "FCPXMLv1_10.dtd"
            shutil.copy2(FCPXML_DTD, dtd_copy)
            proc = subprocess.run(
                ["xmllint", "--noout", "--dtdvalid", str(dtd_copy), str(result.fcpxml)],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_mixed_footage_and_solid_looks_show_both_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            song = self._setup(tmp_dir)
            options = self._variant_options(
                looks=(content_pack.PRESETS["reel"], content_pack.PRESETS["noir"]), captions=(),
            )
            result = content_pack.build_pack(song, options, tmp_dir / "out")
            notes = result.notes_path.read_text(encoding="utf-8")
            self.assertIn("Drop footage here", notes)
            self.assertIn("To add blur or glow", notes)
            root = ET.parse(result.fcpxml).getroot()
            self.assertTrue(root.findall(".//spine/gap"))
            self.assertTrue(root.findall(".//spine/video"))

    def test_caption_line_placeholder_braces_and_clamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            song = self._setup(tmp_dir)
            long_caption = "{line} " + "word " * 100 + "{oops} {0} {"
            options = content_pack.PackOptions(
                content_pack.PRESETS["brat"], hooks=1, captions=(long_caption, "a {b} c"),
            )
            specs = self._plan(song, options)
            for spec in specs:
                if spec.caption:
                    self.assertLessEqual(len(spec.caption), 200)
            self.assertTrue(specs[0].caption.startswith("son cosas mias word"))
            self.assertEqual(specs[-1].caption, "a {b} c")
            result = content_pack.build_pack(song, options, tmp_dir / "out")
            root = ET.parse(result.fcpxml).getroot()
            for title in root.iter("title"):
                px, py = title.find("adjust-transform").get("position").split()
                self.assertLessEqual(abs(float(px)), 60.0)
                self.assertLessEqual(abs(float(py)), 60.0)

    def test_duplicate_windows_across_lengths_are_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            song = self._setup(Path(tmp))
            lines, _ = content_pack.load_lines(song.timing)
            audio = content_pack.probe_audio(song.audio)
            options = content_pack.PackOptions(
                content_pack.PRESETS["brat"], hooks=1, hook_lengths=(20.0, 20.0, 12.0),
            )
            windows = content_pack.hook_windows(lines, audio, options)
            keys = [(w.first_line, w.last_line) for w in windows]
            self.assertEqual(len(keys), len(set(keys)))
            self.assertEqual(len([w for w in windows if "20s" in w.label]), 1)
            options = content_pack.PackOptions(content_pack.PRESETS["brat"], hooks=1, hook_lengths=(20.0, 20.0))
            self.assertEqual(len(content_pack.hook_windows(lines, audio, options)), 1)

    def test_max_projects_raises_plain_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            song = self._setup(tmp_dir)
            with self.assertRaises(ValueError) as ctx:
                content_pack.build_pack(song, self._variant_options(max_projects=3), tmp_dir / "out")
            self.assertIn("limit is 3", str(ctx.exception))
            self.assertIn("Pick fewer looks, hooks or lengths.", str(ctx.exception))

    def test_song_from_folder_reads_every_caption_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Song"
            folder.mkdir()
            (folder / "a.wav").write_bytes(make_silent_wav_bytes(1.0))
            (folder / "a.csv").write_text("x", encoding="utf-8")
            (folder / "caption.txt").write_text("\none\n\n  two {line}  \n", encoding="utf-8")
            song = content_pack.song_from_folder(folder)
            self.assertEqual(song.captions, ("one", "two {line}"))
            self.assertEqual(song.caption, "one")

    def test_cli_parses_looks_captions_and_hook_lengths(self):
        with tempfile.TemporaryDirectory() as tmp:
            caption_file = Path(tmp) / "captions.txt"
            caption_file.write_text("from file\n\nsecond\n", encoding="utf-8")
            args = content_pack.parse_args([
                "Song", "--looks", "noir,pop", "--caption", "one", "--caption", "two",
                "--captions-file", str(caption_file), "--hook-lengths", "7,15,30", "--case", "upper",
            ])
            options = content_pack.options_from_args(args)
            self.assertEqual([s.name for s in options.looks], ["noir", "pop"])
            self.assertEqual(options.style.name, "noir")
            self.assertTrue(all(s.case == "upper" for s in options.looks))
            self.assertEqual(options.captions, ("one", "two", "from file", "second"))
            self.assertEqual(options.hook_lengths, (7.0, 15.0, 30.0))
            single = content_pack.options_from_args(content_pack.parse_args(["Song", "--caption", "solo"]))
            self.assertEqual(single.captions, ("solo",))
            self.assertEqual(single.looks, ())
            self.assertEqual(single.hook_lengths, ())
            with self.assertRaises(ValueError):
                content_pack.parse_looks("noir,bogus")
            with self.assertRaises(ValueError):
                content_pack.parse_hook_lengths("7,abc")


class WebAppContentPackHelpersTests(unittest.TestCase):

    def test_make_content_pack_builds_pack_and_validates_inputs(self):
        wav_bytes = make_silent_wav_bytes(30.0)
        csv_bytes = lyric_fcpxml.serialize_timings_csv(sample_four_line_timings()).encode("utf-8")
        options_bytes = json.dumps({"style": "brat", "hooks": 1, "modes": ["build"]}).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            packs_root = Path(tmp)
            form = {
                "audio": web_app.MultipartField("audio", "demo.wav", wav_bytes),
                "timing": web_app.MultipartField("timing", "timings.csv", csv_bytes),
                "options": web_app.MultipartField("options", "", options_bytes),
            }
            result = web_app.make_content_pack(form, packs_root=packs_root)
            self.assertTrue(result["ok"])
            fcpxml_path = Path(str(result["fcpxml"])).resolve()
            self.assertTrue(fcpxml_path.is_file())
            self.assertTrue(fcpxml_path.is_relative_to(packs_root.resolve()))

            bad_ext_form = {
                **form,
                "timing": web_app.MultipartField("timing", "timings.txt", csv_bytes),
            }
            with self.assertRaises(ValueError):
                web_app.make_content_pack(bad_ext_form, packs_root=packs_root)

            bad_style_form = {
                **form,
                "options": web_app.MultipartField(
                    "options", "", json.dumps({"style": "nonexistent"}).encode("utf-8")
                ),
            }
            with self.assertRaises(ValueError):
                web_app.make_content_pack(bad_style_form, packs_root=packs_root)

    def _pack_form(self, options: dict):
        return {
            "audio": web_app.MultipartField("audio", "demo.wav", make_silent_wav_bytes(30.0)),
            "timing": web_app.MultipartField(
                "timing", "timings.csv",
                lyric_fcpxml.serialize_timings_csv(sample_four_line_timings()).encode("utf-8"),
            ),
            "options": web_app.MultipartField("options", "", json.dumps(options).encode("utf-8")),
        }

    def test_make_content_pack_accepts_new_fields_and_old_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = web_app.make_content_pack(self._pack_form({
                "looks": ["noir", "pop"], "captions": ["a {line}", "b"], "hook_lengths": [8, 12],
                "hooks": 1, "modes": ["build"],
            }), packs_root=root)
            names = [p["name"] for p in result["projects"]]
            self.assertEqual(len(names), len(set(names)))
            self.assertTrue(any(n.endswith(" - pop") for n in names))
            self.assertTrue(any("8s" in n for n in names))
            old = web_app.make_content_pack(self._pack_form({
                "style": "deluxe", "caption": "pov", "hook_length": 20, "hooks": 1, "modes": ["build"],
            }), packs_root=root)
            self.assertTrue(old["ok"])
            self.assertFalse(any(" - deluxe" in p["name"] for p in old["projects"]))

    def test_make_content_pack_uses_a_saved_song_without_uploads(self):
        import project_store
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = project_store.ProjectStore(root / "store")
            timings = sample_four_line_timings()
            project = store.create_project(
                name="Saved Song",
                audio_source_path=None,
                audio_bytes=make_silent_wav_bytes(30.0),
                audio_filename="saved.wav",
                # Two lyric lines of six words each, unlike the pause-based split (four lines of three).
                lyrics_text="[es]\nson cosas mias baila sin parar\nluces de neón noche sin final\n",
                words=[{"index": t.index, "word": t.word, "start": t.start, "end": t.end} for t in timings],
                lyric_lines=[],
            )
            form = {"options": web_app.MultipartField("options", "", json.dumps({
                "project_id": project["id"], "looks": ["brat"], "hooks": 1, "modes": ["build"],
            }).encode("utf-8"))}
            seen_lines = []
            real_build = content_pack.build_pack

            def spy(song, options, out_root, *args, **kwargs):
                lines, _ = content_pack.load_lines(song.timing, song.lyrics_text)
                seen_lines.extend([" ".join(w.word for w in line) for line in lines])
                return real_build(song, options, out_root, *args, **kwargs)

            with mock.patch.object(content_pack, "build_pack", side_effect=spy):
                result = web_app.make_content_pack(form, packs_root=root / "packs", store=store)
            self.assertTrue(result["ok"])
            self.assertEqual(seen_lines, ["son cosas mias baila sin parar", "luces de neón noche sin final"])
            self.assertTrue(Path(str(result["fcpxml"])).is_file())
            self.assertTrue(all(p["name"].startswith("Saved Song") for p in result["projects"]))
            missing = {"options": web_app.MultipartField("options", "", json.dumps({
                "project_id": "nope",
            }).encode("utf-8"))}
            with self.assertRaises(ValueError):
                web_app.make_content_pack(missing, packs_root=root / "packs", store=store)

    def test_make_content_pack_rejects_bad_variant_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_payloads = [
                {"looks": ["noir", "bogus"]},
                {"looks": []},
                {"captions": [f"caption {n}" for n in range(21)]},
                {"hook_lengths": [5, 10, 15, 20, 25]},
                {"hook_lengths": ["abc"]},
            ]
            for payload in bad_payloads:
                with self.assertRaises(ValueError, msg=str(payload)):
                    web_app.make_content_pack(self._pack_form(payload), packs_root=root)

    def test_make_content_pack_clamps_and_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = web_app.make_content_pack(self._pack_form({
                "looks": ["brat"], "captions": ["x" * 500], "hook_lengths": [1], "hooks": 1, "modes": ["build"],
            }), packs_root=root)
            self.assertTrue(result["ok"])
            self.assertEqual(web_app.PACK_MAX_PROJECTS, 60)
            with mock.patch.object(web_app, "PACK_MAX_PROJECTS", 3):
                with self.assertRaises(ValueError) as ctx:
                    web_app.make_content_pack(self._pack_form({
                        "looks": ["brat", "deluxe", "reel"], "hooks": 2, "modes": ["build", "word"],
                    }), packs_root=root)
            self.assertIn("limit is 3", str(ctx.exception))

    def test_open_content_pack_commands_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
            packs_root = Path(tmp)
            valid_pack = packs_root / "Demo Song" / "Demo Song content.fcpxml"
            valid_pack.parent.mkdir(parents=True, exist_ok=True)
            valid_pack.write_text("<fcpxml/>", encoding="utf-8")
            resolved_valid = str(valid_pack.resolve())

            outside_pack = Path(outside_tmp) / "outside.fcpxml"
            outside_pack.write_text("<fcpxml/>", encoding="utf-8")

            with self.assertRaises(ValueError):
                web_app.open_content_pack(
                    {"path": str(outside_pack), "action": "finder"}, packs_root=packs_root
                )

            self.assertEqual(
                web_app.open_content_pack(
                    {"path": str(valid_pack), "action": "finder"}, packs_root=packs_root
                ),
                ["open", "-R", resolved_valid],
            )
            self.assertEqual(
                web_app.open_content_pack(
                    {"path": str(valid_pack), "action": "fcp"}, packs_root=packs_root
                ),
                ["open", resolved_valid],
            )
            with self.assertRaises(ValueError):
                web_app.open_content_pack(
                    {"path": str(valid_pack), "action": "invalid"}, packs_root=packs_root
                )


if __name__ == "__main__":
    unittest.main()
