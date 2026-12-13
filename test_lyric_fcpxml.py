import csv
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import lyric_fcpxml


class LyricFcpXmlTests(unittest.TestCase):


    def test_lyric_lines_preserve_exact_text_language_and_sections(self):
        lines = lyric_fcpxml.lyric_lines_from_text(
            "[es]\n¡Hola, amor!\nOtra vez\n\n[en]\nI miss you."
        )

        self.assertEqual([line.text for line in lines], ["¡Hola, amor!", "Otra vez", "I miss you."])
        self.assertEqual([line.language for line in lines], ["es", "es", "en"])
        self.assertEqual(lines[0].words, ["¡Hola,", "amor!"])
        self.assertEqual(lines[2].section_index, 2)
        self.assertEqual([line.break_before for line in lines], [0, 0, 1])





    def test_legacy_csv_remains_compatible(self):
        reader = csv.DictReader(io.StringIO("index,word,start,end\n1,Hola,0,0.2\n"))
        timings = lyric_fcpxml.read_timings_rows(reader, "legacy CSV")
        self.assertEqual(timings[0].word, "Hola")
        self.assertIsNone(timings[0].reviewed)

    def test_review_metadata_round_trips_in_memory(self):
        timings = [
            lyric_fcpxml.WordTiming(
                1, "Hola", 0.0, 0.2, "matched", 0.98, "hola", 1, "Verse", True
            )
        ]
        csv_text = lyric_fcpxml.serialize_timings_csv(timings)
        loaded = lyric_fcpxml.read_timings_rows(csv.DictReader(io.StringIO(csv_text)), "CSV")
        self.assertTrue(loaded[0].reviewed)
        self.assertEqual(loaded[0].section_label, "Verse")

    def test_canonical_validation_rejects_rounded_zero_duration_and_overlap(self):
        with self.assertRaisesRegex(ValueError, "positive duration"):
            lyric_fcpxml.canonicalize_and_validate_timings(
                [lyric_fcpxml.WordTiming(1, "tiny", 0.0001, 0.0004)]
            )
        with self.assertRaisesRegex(ValueError, "overlaps"):
            lyric_fcpxml.canonicalize_and_validate_timings(
                [
                    lyric_fcpxml.WordTiming(1, "one", 0.0, 0.2),
                    lyric_fcpxml.WordTiming(2, "two", 0.199, 0.4),
                ]
            )

    def test_csv_to_fcpxml_contains_one_title_per_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_path = tmp_path / "word_timings.csv"
            xml_path = tmp_path / "lyrics_titles.fcpxml"
            with csv_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=["index", "word", "start", "end"])
                writer.writeheader()
                writer.writerow({"index": 1, "word": "Hola", "start": "0.0", "end": "0.2"})
                writer.writerow({"index": 2, "word": "baby", "start": "0.2", "end": "0.5"})

            timings = lyric_fcpxml.read_timings_csv(csv_path)
            normalized = lyric_fcpxml.normalize_timings(timings, offset=0.1, min_duration=0.1)
            lyric_fcpxml.write_fcpxml(
                xml_path,
                normalized,
                lyric_fcpxml.Fraction(30, 1),
                "vertical",
                uppercase=True,
            )

            xml = xml_path.read_text(encoding="utf-8")
            self.assertEqual(xml.count("<title "), 2)
            self.assertIn(">HOLA<", xml)
            self.assertIn(">BABY<", xml)
            self.assertIn('width="1080" height="1920"', xml)
            self.assertIn('<gap name="Lyric Timing Bed"', xml)
            self.assertLess(xml.index("<gap "), xml.index("<title "))

    def test_build_fcpxml_text_matches_file_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / "lyrics_titles.fcpxml"
            timings = [lyric_fcpxml.WordTiming(1, "Hola", 0.0, 0.2)]

            xml = lyric_fcpxml.build_fcpxml_text(
                timings,
                lyric_fcpxml.Fraction(30, 1),
                "vertical",
                uppercase=False,
            )
            lyric_fcpxml.write_fcpxml(
                xml_path,
                timings,
                lyric_fcpxml.Fraction(30, 1),
                "vertical",
                uppercase=False,
            )

            self.assertEqual(xml, xml_path.read_text(encoding="utf-8"))
            self.assertIn(">Hola<", xml)

    def test_group_timings_by_word_count_keeps_word_mode_as_default(self):
        timings = [
            lyric_fcpxml.WordTiming(1, "one", 0.0, 0.2),
            lyric_fcpxml.WordTiming(2, "two", 0.2, 0.5),
        ]

        self.assertEqual(lyric_fcpxml.group_timings_by_word_count(timings), timings)

    def test_group_timings_by_word_count_combines_consecutive_words(self):
        timings = [
            lyric_fcpxml.WordTiming(1, "one", 0.0, 0.2),
            lyric_fcpxml.WordTiming(2, "two", 0.2, 0.5),
            lyric_fcpxml.WordTiming(3, "three", 0.5, 0.9),
        ]

        grouped = lyric_fcpxml.group_timings_by_word_count(timings, 2)

        self.assertEqual([timing.word for timing in grouped], ["one two", "three"])
        self.assertEqual([(timing.start, timing.end) for timing in grouped], [(0.0, 0.5), (0.5, 0.9)])

    def test_write_fcpxml_handles_thousands_of_timing_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / "lyrics_titles.fcpxml"
            row_count = 3000
            timings = [
                lyric_fcpxml.WordTiming(
                    index=index,
                    word=f"word{index}",
                    start=(index - 1) * 0.2,
                    end=(index - 1) * 0.2 + 0.12,
                )
                for index in range(1, row_count + 1)
            ]

            lyric_fcpxml.write_fcpxml(
                xml_path,
                timings,
                lyric_fcpxml.Fraction(30, 1),
                "vertical",
                uppercase=False,
            )

            xml = xml_path.read_text(encoding="utf-8")
            self.assertEqual(xml.count("<title "), row_count)
            self.assertIn(">word1<", xml)
            self.assertIn(f">word{row_count}<", xml)



    def test_normalize_timings_tightens_gaps_without_overlap(self):
        timings = [
            lyric_fcpxml.WordTiming(1, "Hola", 0.0, 0.2),
            lyric_fcpxml.WordTiming(2, "baby", 0.5, 0.7),
        ]

        normalized = lyric_fcpxml.normalize_timings(timings, offset=0.0, min_duration=0.1)

        self.assertLess(normalized[1].start - normalized[0].end, 0.02)
        self.assertLessEqual(normalized[0].end, normalized[1].start)

    def test_normalize_timings_prevents_overlapping_title_clips(self):
        timings = [
            lyric_fcpxml.WordTiming(1, "Hola", 0.0, 0.02),
            lyric_fcpxml.WordTiming(2, "baby", 0.03, 0.05),
            lyric_fcpxml.WordTiming(3, "vamos", 0.04, 0.06),
        ]

        normalized = lyric_fcpxml.normalize_timings(timings, offset=0.0, min_duration=0.1)

        for previous, current in zip(normalized, normalized[1:]):
            self.assertLessEqual(previous.end, current.start)



    def test_new_metadata_csv_round_trips_without_breaking_fcpxml(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_path = tmp_path / "word_timings.csv"
            xml_path = tmp_path / "lyrics_titles.fcpxml"
            timings = [
                lyric_fcpxml.WordTiming(
                    1,
                    "Hola",
                    0.0,
                    0.2,
                    "matched",
                    1.0,
                    "hola",
                    1,
                    "es",
                ),
                lyric_fcpxml.WordTiming(
                    2,
                    "mi",
                    0.3,
                    0.5,
                    "interpolated",
                    0.35,
                    "",
                    1,
                    "es",
                ),
            ]

            lyric_fcpxml.write_timings_csv(csv_path, timings)
            loaded = lyric_fcpxml.read_timings_csv(csv_path)
            lyric_fcpxml.write_fcpxml(
                xml_path,
                loaded,
                lyric_fcpxml.Fraction(30, 1),
                "vertical",
                False,
            )

            csv_text = csv_path.read_text(encoding="utf-8")
            xml = xml_path.read_text(encoding="utf-8")
            self.assertIn("match_status", csv_text)
            self.assertEqual(loaded[1].match_status, "interpolated")
            self.assertEqual(xml.count("<title "), 2)


    def test_language_tags_define_section_labels(self):
        sections = lyric_fcpxml.lyric_sections_from_text("[es]\nHola amor\n[en]\nI miss you")

        self.assertEqual([section.label for section in sections], ["es", "en"])
        self.assertEqual(sections[0].words, ["Hola", "amor"])

    def test_lyrics_words_from_text_ignores_language_section_tags(self):
        lyrics = "[es]\nHola amor\n[en]\nI miss you\n[fr]\nmon coeur"

        words = lyric_fcpxml.lyrics_words_from_text(lyrics)

        self.assertEqual(words, ["Hola", "amor", "I", "miss", "you", "mon", "coeur"])

    def test_lyrics_words_from_text_keeps_plain_lyrics_unchanged(self):
        lyrics = "Hola baby\nI miss you"

        words = lyric_fcpxml.lyrics_words_from_text(lyrics)

        self.assertEqual(words, ["Hola", "baby", "I", "miss", "you"])

    def test_lyrics_words_from_text_rejects_malformed_section_tags(self):
        lyrics = "[]\n[english words]\n[en] Hola"

        with self.assertRaisesRegex(ValueError, "Invalid language section tag"):
            lyric_fcpxml.lyrics_words_from_text(lyrics)

















    def test_normalize_timings_honors_custom_clip_gap(self):
        timings = [
            lyric_fcpxml.WordTiming(1, "Hola", 0.0, 0.2),
            lyric_fcpxml.WordTiming(2, "baby", 0.5, 0.7),
        ]
        wide = lyric_fcpxml.normalize_timings(timings, 0.0, 0.1, clip_gap=0.2)
        tight = lyric_fcpxml.normalize_timings(timings, 0.0, 0.1, clip_gap=0.01)

        self.assertGreaterEqual(wide[1].start - wide[0].end, 0.19)
        self.assertLess(tight[1].start - tight[0].end, 0.02)


if __name__ == "__main__":
    unittest.main()
