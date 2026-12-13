import csv
import io
import http.client
import json
import socket
import threading
import unittest
import xml.etree.ElementTree as ElementTree
from fractions import Fraction

import web_app


CSV_TEXT = "index,word,start,end\n1,Hola,0.0,0.2\n2,baby,0.2,0.5\n"


def manual_title_ranges(fcpxml: str) -> list[tuple[Fraction, Fraction]]:
    """Return Final Cut title start/end times without depending on XML layout."""
    def fcpx_time(value: str) -> Fraction:
        return Fraction(value.removesuffix("s"))

    return [
        (fcpx_time(title.attrib["offset"]),
         fcpx_time(title.attrib["offset"]) + fcpx_time(title.attrib["duration"]))
        for title in ElementTree.fromstring(fcpxml).findall(".//title")
    ]


class WebAppTests(unittest.TestCase):

    def test_composed_export_keeps_per_word_styles_positions_lanes_and_group_end(self):
        csv_text = (
            "index,word,start,end,match_status\n"
            "1,canción,0.011,0.401,matched\n"
            "2,the,0.401,0.801,matched\n"
            "3,light,0.801,2.001,matched\n"
        )
        for fmt, width, height, first_position in (
            ("vertical", 1080, 1920, "-12.5 23.9583"),
            ("horizontal", 1920, 1080, "-61.1111 3.7037"),
        ):
            with self.subTest(format=fmt):
                composition = {
                    "version": 1,
                    "videoFormat": fmt,
                    "width": width,
                    "height": height,
                    "shape": {"type": "rectangle", "cx": 50, "cy": 50, "w": 80, "h": 80},
                    "font": "Helvetica Neue",
                    "groups": [{
                        "wordRefs": [1, 2, 3],
                        "placements": {
                            "1": {"x": 300, "y": 500, "size": 112},
                            "2": {"x": 540, "y": 640, "size": 64},
                            "3": {"x": 720, "y": 800, "size": 48},
                        },
                    }],
                }
                _, xml = web_app.build_composition_fcpxml(
                    csv_text, {"format": fmt, "fps": "30"}, composition,
                )
                titles = ElementTree.fromstring(xml).findall(".//title")
                self.assertEqual([t.find(".//text-style").text for t in titles], ["canción", "the", "light"])
                self.assertEqual(
                    [t.find(".//text-style-def/text-style").get("fontSize") for t in titles],
                    ["112", "64", "48"],
                )
                self.assertEqual(titles[0].find("adjust-transform").get("position"), first_position)
                self.assertEqual([t.get("lane") for t in titles], ["1", "2", "3"])
                self.assertEqual([end for _, end in manual_title_ranges(xml)], [Fraction(2)] * 3)

    def test_composed_export_rejects_unreviewed_or_nonadjacent_groups(self):
        composition = {
            "version": 1,
            "videoFormat": "vertical",
            "width": 1080,
            "height": 1920,
            "shape": {"type": "ellipse", "cx": 50, "cy": 50, "w": 80, "h": 80},
            "groups": [
                {"wordRefs": [1], "needsReview": True, "placements": {"1": {"x": 540, "y": 960, "size": 72}}},
                {"wordRefs": [2], "placements": {"2": {"x": 540, "y": 960, "size": 72}}},
            ],
        }
        with self.assertRaisesRegex(ValueError, "needs layout review"):
            web_app.build_composition_fcpxml(CSV_TEXT, {"format": "vertical"}, composition)
        composition["groups"][0].pop("needsReview")
        composition["groups"][0]["wordRefs"] = [1, 2]
        composition["groups"][0]["placements"]["2"] = {"x": 700, "y": 960, "size": 52}
        composition["groups"].pop()
        with self.assertRaisesRegex(ValueError, "adjacent lyric words"):
            web_app.build_composition_fcpxml(
                "index,word,start,end\n1,one,0,0.2\n2,two,0.2,0.4\n3,three,0.4,0.6\n",
                {"format": "vertical"},
                {**composition, "groups": [{**composition["groups"][0], "wordRefs": [1, 3], "placements": {"1": {"x": 540, "y": 960, "size": 72}, "3": {"x": 600, "y": 960, "size": 52}}}, {"wordRefs": [2], "placements": {"2": {"x": 500, "y": 960, "size": 48}}}]},
            )

    def test_composed_export_validates_refs_bounds_and_colors(self):
        csv_text = "index,word,start,end\n1,one,0,0.2\n2,two,0.2,0.4\n"
        base_comp = {
            "version": 1,
            "videoFormat": "vertical",
            "width": 1080,
            "height": 1920,
            "shape": {"type": "rectangle", "cx": 50, "cy": 50, "w": 80, "h": 80},
            "font": "Helvetica Neue",
            "color": "black",
            "groups": [{
                "wordRefs": [1, 2],
                "placements": {
                    "1": {"x": 540, "y": 960, "size": 40},
                    "2": {"x": 540, "y": 1020, "size": 40},
                },
            }],
        }
        # Non-integer ref
        bad_ref_comp = {**base_comp, "groups": [{**base_comp["groups"][0], "wordRefs": ["not_a_number", 2]}]}
        with self.assertRaisesRegex(ValueError, "word references are invalid"):
            web_app.build_composition_fcpxml(csv_text, {"format": "vertical"}, bad_ref_comp)

        # Ref not in timing CSV
        unknown_ref_comp = {**base_comp, "groups": [{**base_comp["groups"][0], "wordRefs": [999, 2]}]}
        with self.assertRaisesRegex(ValueError, "do not match the timing CSV"):
            web_app.build_composition_fcpxml(csv_text, {"format": "vertical"}, unknown_ref_comp)

        # Placement outside boundary
        out_of_bounds_comp = {
            **base_comp,
            "groups": [{
                "wordRefs": [1, 2],
                "placements": {
                    "1": {"x": 10, "y": 10, "size": 40},
                    "2": {"x": 540, "y": 1020, "size": 40},
                },
            }],
        }
        with self.assertRaisesRegex(ValueError, "outside the selected composition boundary"):
            web_app.build_composition_fcpxml(csv_text, {"format": "vertical"}, out_of_bounds_comp)

        # Valid black color exports black fontColor
        _, xml = web_app.build_composition_fcpxml(csv_text, {"format": "vertical"}, base_comp)
        self.assertIn('fontColor="0 0 0 1"', xml)

    def test_manual_timing_session_uses_lyric_parser_and_cleans_audio(self):
        sessions = web_app.ManualTimingSessions()
        session = sessions.create(
            "vocals.wav", b"RIFF-fake", "[es]\nHola amor\n[en]\nI miss you",
            {"fps": "30", "format": "vertical"},
        )
        try:
            self.assertTrue(session.audio_path.exists())
            self.assertEqual(
                [word["word"] for word in session.words],
                ["Hola", "amor", "I", "miss", "you"],
            )
            self.assertNotIn("[es]", [word["word"] for word in session.words])
            self.assertEqual(session.words[0]["section_label"], "es")
            self.assertEqual(session.words[2]["section_label"], "en")
            self.assertEqual(
                [line["text"] for line in session.lyric_lines],
                ["Hola amor", "I miss you"],
            )
            self.assertEqual([line["break_before"] for line in session.lyric_lines], [0, 0])
            self.assertEqual(session.word_to_line, [1, 1, 2, 2, 2])
            self.assertEqual([word["line_index"] for word in session.words], [1, 1, 2, 2, 2])
        finally:
            directory = session.directory
            sessions.delete(session.identifier)
        self.assertFalse(directory.exists())

    def test_manual_timing_session_requires_audio_and_lyrics(self):
        sessions = web_app.ManualTimingSessions()
        with self.assertRaisesRegex(ValueError, "Choose a vocal stem"):
            sessions.create("vocals.wav", b"", "one", {})
        with self.assertRaisesRegex(ValueError, "Paste lyrics"):
            sessions.create("vocals.wav", b"RIFF-fake", "", {})

    def test_manual_timing_export_keeps_words_and_rounds_only_to_frames(self):
        sessions = web_app.ManualTimingSessions()
        session = sessions.create(
            "vocals.wav", b"RIFF-fake", "short pause",
            {"fps": "30", "format": "horizontal", "output_name": "manual"},
        )
        try:
            payload = web_app.manual_timing_export(
                session,
                [
                    {"word": "short", "start": 0.001, "end": 0.010},
                    {"word": "pause", "start": 0.810, "end": 0.860},
                ],
            )
        finally:
            sessions.delete(session.identifier)
        self.assertIn("short,0.001,0.010", payload["csv_text"])
        self.assertIn("pause,0.810,0.860", payload["csv_text"])
        self.assertEqual(payload["output_name"], "manual.fcpxml")
        self.assertIn('offset="0s"', payload["fcpxml"])
        self.assertIn('duration="1/30s"', payload["fcpxml"])
        self.assertIn('offset="4/5s"', payload["fcpxml"])
        self.assertNotIn("<asset ", payload["fcpxml"])

    def test_manual_word_export_joins_only_short_gaps_across_sections(self):
        sessions = web_app.ManualTimingSessions()
        session = sessions.create(
            "vocals.wav", b"RIFF-fake", "[en]\none\n[es]\ntwo\n[pt]\nthree\n[fr]\nfour",
            {"fps": "30", "format": "horizontal"},
        )
        rows = [
            {"word": "one", "start": 0.010, "end": 0.200},
            {"word": "two", "start": 0.999, "end": 1.010},  # 799 ms
            {"word": "three", "start": 1.810, "end": 1.900},  # 800 ms
            {"word": "four", "start": 2.701, "end": 2.800},  # 801 ms
        ]
        try:
            payload = web_app.manual_timing_export(session, rows)
        finally:
            sessions.delete(session.identifier)

        self.assertEqual(
            [(row["start"], row["end"])
             for row in csv.DictReader(io.StringIO(payload["csv_text"]))],
            [("0.010", "0.200"), ("0.999", "1.010"),
             ("1.810", "1.900"), ("2.701", "2.800")],
        )
        clips = manual_title_ranges(payload["fcpxml"])
        self.assertEqual(clips[0][1], clips[1][0])  # 799 ms joins at one frame boundary.
        self.assertLess(clips[1][1], clips[2][0])  # Exactly 800 ms remains a pause.
        self.assertLess(clips[2][1], clips[3][0])  # 801 ms remains a pause.
        self.assertEqual(clips[-1][1], Fraction(14, 5))  # Final end is not extended.

    def test_manual_timing_export_requires_every_snapshot_word(self):
        sessions = web_app.ManualTimingSessions()
        session = sessions.create("vocals.wav", b"RIFF-fake", "one two", {})
        try:
            with self.assertRaisesRegex(ValueError, "Every lyric word"):
                web_app.manual_timing_export(
                    session, [{"word": "one", "start": 0, "end": 0.2}],
                )
        finally:
            sessions.delete(session.identifier)

    def test_manual_line_export_uses_complete_lines_and_one_title_per_line(self):
        sessions = web_app.ManualTimingSessions()
        session = sessions.create(
            "vocals.wav", b"RIFF-fake", "[es]\n¡Hola, amor!\nOtra vez\n\n[en]\nI miss you.",
            {"fps": "30", "format": "horizontal", "output_name": "manual"},
        )
        try:
            payload = web_app.manual_timing_export(
                session,
                [
                    {"index": 1, "word": "¡Hola, amor!", "start": 0.001, "end": 0.210},
                    {"index": 2, "word": "Otra vez", "start": 0.311, "end": 0.510},
                    {"index": 3, "word": "I miss you.", "start": 0.811, "end": 1.110},
                ],
                grouping="line",
            )
        finally:
            sessions.delete(session.identifier)
        self.assertEqual(payload["csv_name"], "manual_line_timings.csv")
        rows = list(csv.DictReader(io.StringIO(payload["csv_text"])))
        self.assertEqual([row["word"] for row in rows], ["¡Hola, amor!", "Otra vez", "I miss you."])
        self.assertEqual(
            [(row["start"], row["end"]) for row in rows],
            [("0.001", "0.210"), ("0.311", "0.510"), ("0.811", "1.110")],
        )
        self.assertEqual(payload["fcpxml"].count("<title "), 3)
        self.assertIn("¡Hola, amor!", payload["fcpxml"])
        self.assertIn("I miss you.", payload["fcpxml"])

    def test_manual_line_export_joins_short_gap_at_fractional_frame_rate(self):
        sessions = web_app.ManualTimingSessions()
        session = sessions.create(
            "vocals.wav", b"RIFF-fake", "[es]\nPrimera línea\n[en]\nSecond line",
            {"fps": "30000/1001", "format": "horizontal"},
        )
        try:
            payload = web_app.manual_timing_export(
                session,
                [
                    {"index": 1, "word": "Primera línea", "start": 0.020, "end": 0.200},
                    {"index": 2, "word": "Second line", "start": 0.999, "end": 1.120},
                ],
                grouping="line",
            )
        finally:
            sessions.delete(session.identifier)

        clips = manual_title_ranges(payload["fcpxml"])
        self.assertEqual(clips[0][1], clips[1][0])
        self.assertEqual(clips[1][1], Fraction(17017, 15000))

    def test_manual_line_export_validates_the_server_line_snapshot(self):
        sessions = web_app.ManualTimingSessions()
        session = sessions.create("vocals.wav", b"RIFF-fake", "one line\ntwo line", {})
        try:
            with self.assertRaisesRegex(ValueError, "Line 1 no longer matches"):
                web_app.manual_timing_export(
                    session,
                    [
                        {"index": 1, "word": "changed", "start": 0, "end": 0.2},
                        {"index": 2, "word": "two line", "start": 0.2, "end": 0.4},
                    ],
                    grouping="line",
                )
        finally:
            sessions.delete(session.identifier)




    @classmethod
    def setUpClass(cls):
        cls.server = web_app.create_server("127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join(timeout=2)
        cls.server.server_close()

    def post_json(self, path, payload):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = json.dumps(payload)
        conn.request(
            "POST",
            path,
            body=body,
            headers={"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data





    def test_vendored_waveform_assets_are_served_locally(self):
        for path, marker in [
            ("/vendor/wavesurfer.esm.js", b"export{"),
            ("/vendor/regions.esm.js", b"region-updated"),
        ]:
            with self.subTest(path=path):
                response, body = self.get(path)
                self.assertEqual(response.status, 200)
                self.assertIn(marker, body)

    def test_manual_timing_window_assets_are_served_locally(self):
        response, html = self.get("/timing.html")
        self.assertEqual(response.status, 200)
        self.assertIn(b'id="manual-recording"', html)
        self.assertIn(b"timing.js", html)
        response, javascript = self.get("/timing.js")
        self.assertEqual(response.status, 200)
        self.assertIn(b'name="manual-speed"', html)
        self.assertIn(b'value="0.75"', html)
        self.assertIn(b'value="0.5"', html)
        self.assertIn(b"audio.playbackRate = playbackRate", javascript)
        self.assertIn(b"currentTime remains on the source-audio timeline", javascript)
        self.assertIn(b"event.repeat", javascript)
        self.assertIn(b"cancelHold", javascript)
        self.assertIn(b"is-recording", javascript)
        self.assertIn(b"state.holding?.grouping === state.grouping", javascript)
        self.assertIn(b"WaveSurfer", javascript)
        self.assertIn(b"grouping", javascript)
        self.assertIn(b"prefers-reduced-motion", javascript)
        self.assertIn(b"beforeunload", javascript)


    def test_compose_export_rejects_invalid_duration_and_overlap(self):
        invalid_csvs = [
            "index,word,start,end\n1,bad,0.1,0.1\n",
            "index,word,start,end\n1,one,0,0.2\n2,two,0.1,0.3\n",
        ]
        for csv_text in invalid_csvs:
            with self.subTest(csv_text=csv_text):
                response, data = self.post_json(
                    "/api/compose/export", {"csv_text": csv_text, "options": {}}
                )
                self.assertEqual(response.status, 400)
                self.assertFalse(json.loads(data)["ok"])




    def test_parse_csv_text_reports_missing_columns(self):
        with self.assertRaisesRegex(ValueError, "missing CSV columns"):
            web_app.parse_csv_text("word,start\nHola,0.0\n")

    def test_parse_csv_text_reports_invalid_numeric_values(self):
        with self.assertRaisesRegex(ValueError, "invalid numeric values"):
            web_app.parse_csv_text("index,word,start,end\nbad,Hola,0.0,0.2\n")

    def test_find_available_port_skips_bound_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            bound_port = sock.getsockname()[1]

            available_port = web_app.find_available_port("127.0.0.1", bound_port)

        self.assertNotEqual(available_port, bound_port)
        self.assertGreater(available_port, bound_port)


if __name__ == "__main__":
    unittest.main()
