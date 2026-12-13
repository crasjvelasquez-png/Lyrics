import http.client
import json
import subprocess
import tempfile
import threading
import time
import unittest
import unittest.mock
import uuid
import wave
from pathlib import Path

import numpy as np

import audio_match
import project_store
import video_render
import web_app


def _encode_multipart(
    fields: list[tuple[str, str]],
    files: list[tuple[str, str, bytes, str]],
) -> tuple[bytes, str]:
    boundary = f"----LyricStudioTest{uuid.uuid4().hex}"
    parts: list[bytes] = []
    for name, value in fields:
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    for name, filename, content, content_type in files:
        header = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        parts.append(header + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _write_distinctive_wav(path: Path, duration_sec: float = 6.0, sample_rate: int = 16000) -> None:
    """Create a deterministic, non-periodic WAV so cross-correlation has a sharp peak."""
    rng = np.random.default_rng(42)
    n_samples = int(duration_sec * sample_rate)
    t = np.arange(n_samples, dtype=np.float64) / sample_rate
    # Combine band-limited noise bursts and frequency-modulated tones for unique autocorrelation
    noise = rng.standard_normal(n_samples)
    kernel = np.hanning(31)
    kernel /= kernel.sum()
    smooth_noise = np.convolve(noise, kernel, mode="same")
    envelope = 0.5 + 0.5 * np.sin(2 * np.pi * 0.9 * t + np.cos(2 * np.pi * 0.37 * t))
    chirp = 0.35 * np.sin(2 * np.pi * (220.0 * t + 65.0 * (t ** 2) / duration_sec))
    audio = np.clip((0.55 * smooth_noise * envelope + chirp), -0.95, 0.95)
    pcm16 = (audio * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())


def _create_clip_mp4(song_wav: Path, output_mp4: Path, start_sec: float, duration_sec: float) -> None:
    ffmpeg = audio_match.find_ffmpeg()
    cmd = [
        ffmpeg,
        "-y",
        "-v", "error",
        "-f", "lavfi",
        "-i", f"color=c=0x1e293b:s=360x640:d={duration_sec}:r=24",
        "-ss", str(start_sec),
        "-t", str(duration_sec),
        "-i", str(song_wav),
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-shortest",
        str(output_mp4),
    ]
    subprocess.run(cmd, check=True)


class StudioAPIIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.TemporaryDirectory(prefix="lyric-studio-api-test-")
        cls.tmp_path = Path(cls.tmp_dir.name)

        cls.orig_store = web_app.PROJECT_STORE
        cls.orig_render_jobs = web_app.RENDER_JOBS
        web_app.PROJECT_STORE = project_store.ProjectStore(cls.tmp_path / "store")
        web_app.RENDER_JOBS = video_render.RenderJobManager(max_workers=2)

        cls.song_wav = cls.tmp_path / "song.wav"
        _write_distinctive_wav(cls.song_wav, duration_sec=6.0)

        cls.clip_offset = 1.5
        cls.clip_duration = 1.8
        cls.clip_mp4 = cls.tmp_path / "clip.mp4"
        _create_clip_mp4(cls.song_wav, cls.clip_mp4, start_sec=cls.clip_offset, duration_sec=cls.clip_duration)

        cls.server = web_app.create_server("127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.thread.join(timeout=3)
        cls.server.server_close()
        web_app.MANUAL_TIMING_SESSIONS.clear()
        web_app.RENDER_JOBS.shutdown(wait=True)
        web_app.PROJECT_STORE = cls.orig_store
        web_app.RENDER_JOBS = cls.orig_render_jobs
        cls.tmp_dir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        status = resp.status
        conn.close()
        return status, resp_headers, data

    def _json_request(
        self, method: str, path: str, payload: dict | None = None,
    ) -> tuple[int, dict]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        status, _, data = self._request(method, path, body=body, headers=headers)
        return status, json.loads(data.decode("utf-8"))

    def test_content_pack_from_saved_song_needs_no_uploads(self) -> None:
        project = web_app.PROJECT_STORE.create_project(
            name="Pack Song",
            audio_source_path=self.song_wav,
            audio_bytes=None,
            audio_filename="song.wav",
            lyrics_text="uno dos tres\ncuatro cinco seis\n",
            words=[
                {"index": i + 1, "word": w, "start": 0.5 + i * 0.8, "end": 1.1 + i * 0.8}
                for i, w in enumerate(["uno", "dos", "tres", "cuatro", "cinco", "seis"])
            ],
            lyric_lines=[],
        )
        options = json.dumps({"project_id": project["id"], "looks": ["brat"], "hooks": 0, "modes": ["build"]})
        body, content_type = _encode_multipart([("options", options)], [])
        with tempfile.TemporaryDirectory() as packs, unittest.mock.patch.object(web_app, "PACKS_ROOT", Path(packs)):
            status, _, data = self._request(
                "POST", "/api/content-pack", body=body, headers={"Content-Type": content_type},
            )
            payload = json.loads(data.decode("utf-8"))
            self.assertEqual(status, 200, payload)
            self.assertTrue(payload["ok"])
            self.assertTrue(Path(payload["fcpxml"]).resolve().is_relative_to(Path(packs).resolve()))
            self.assertTrue(payload["projects"][0]["name"].startswith("Pack Song"))

    def test_font_mime_type_and_video_timing_session_extraction(self) -> None:
        font_path = web_app.STATIC_ROOT / "fonts" / "TikTokSans-Bold.ttf"
        if font_path.is_file():
            status, headers, body = self._request("GET", "/fonts/TikTokSans-Bold.ttf")
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("content-type"), "font/ttf")
            self.assertGreater(len(body), 1000)

        # Upload a video file to /api/timing-sessions -> should extract WAV audio
        body, content_type = _encode_multipart(
            fields=[
                ("lyrics", "Hello world\nSecond line"),
                ("options", json.dumps({"fps": "30", "format": "vertical"})),
                ("project_name", "Video Extracted Song"),
            ],
            files=[("audio", "vocal_video.mp4", self.clip_mp4.read_bytes(), "video/mp4")],
        )
        status, _, data = self._request(
            "POST", "/api/timing-sessions", body=body, headers={"Content-Type": content_type},
        )
        self.assertEqual(status, 201)
        created = json.loads(data.decode("utf-8"))
        session_id = created["id"]

        try:
            session = web_app.MANUAL_TIMING_SESSIONS.get(session_id)
            self.assertEqual(session.audio_path.name, "extracted.wav")
            self.assertEqual(session.lyrics_text, "Hello world\nSecond line")
            self.assertEqual(session.options.get("project_name"), "Video Extracted Song")

            # Verify HTTP Range streaming on session audio
            r_status, r_headers, r_body = self._request(
                "GET",
                f"/api/timing-sessions/{session_id}/audio",
                headers={"Range": "bytes=0-127"},
            )
            self.assertEqual(r_status, 206)
            self.assertEqual(r_headers.get("accept-ranges"), "bytes")
            self.assertTrue(r_headers.get("content-range", "").startswith("bytes 0-127/"))
            self.assertEqual(len(r_body), 128)
            self.assertTrue(r_body.startswith(b"RIFF"))
        finally:
            web_app.MANUAL_TIMING_SESSIONS.delete(session_id)

    def test_line_grouping_project_creation_distributes_words(self) -> None:
        lyrics = "[en]\nOne two three\nFour five"
        body, content_type = _encode_multipart(
            fields=[("lyrics", lyrics), ("options", "{}")],
            files=[("audio", "line_test.wav", self.song_wav.read_bytes(), "audio/wav")],
        )
        status, _, data = self._request(
            "POST", "/api/timing-sessions", body=body, headers={"Content-Type": content_type},
        )
        self.assertEqual(status, 201)
        session_id = json.loads(data.decode("utf-8"))["id"]

        try:
            p_status, p_data = self._json_request(
                "POST",
                "/api/projects",
                {
                    "session_id": session_id,
                    "name": "Line Grouped Song",
                    "grouping": "line",
                    "rows": [
                        {"index": 1, "word": "One two three", "start": 0.0, "end": 3.0},
                        {"index": 2, "word": "Four five", "start": 3.0, "end": 5.0},
                    ],
                },
            )
            self.assertEqual(p_status, 201)
            project = p_data["project"]
            self.assertEqual(len(project["words"]), 5)
            self.assertEqual([w["word"] for w in project["words"]], ["One", "two", "three", "Four", "five"])
            self.assertEqual([w["line_index"] for w in project["words"]], [1, 1, 1, 2, 2])
            self.assertEqual(project["words"][0]["start"], 0.0)
            self.assertEqual(project["words"][0]["end"], 1.0)
            self.assertEqual(project["words"][2]["end"], 3.0)
            self.assertEqual(project["words"][3]["start"], 3.0)
            self.assertEqual(project["words"][4]["end"], 5.0)
            self.assertEqual(project["lyrics_text"], lyrics)

            # Clean up created project
            d_status, d_data = self._json_request("DELETE", f"/api/projects/{project['id']}")
            self.assertEqual(d_status, 200)
            self.assertTrue(d_data["ok"])
        finally:
            web_app.MANUAL_TIMING_SESSIONS.delete(session_id)

    def test_full_studio_end_to_end_flow(self) -> None:
        # 1. Create timing session with song WAV
        lyrics = "[en]\nNight lights\nKeep shining"
        body, content_type = _encode_multipart(
            fields=[
                ("lyrics", lyrics),
                ("options", json.dumps({"fps": "30", "format": "vertical"})),
            ],
            files=[("audio", "night_lights.wav", self.song_wav.read_bytes(), "audio/wav")],
        )
        status, _, data = self._request(
            "POST", "/api/timing-sessions", body=body, headers={"Content-Type": content_type},
        )
        self.assertEqual(status, 201)
        session_id = json.loads(data.decode("utf-8"))["id"]

        # 2. Save as Song Project
        rows = [
            {"index": 1, "word": "Night", "start": 1.6, "end": 2.0},
            {"index": 2, "word": "lights", "start": 2.0, "end": 2.4},
            {"index": 3, "word": "Keep", "start": 2.5, "end": 2.9},
            {"index": 4, "word": "shining", "start": 2.9, "end": 3.4},
        ]
        status, resp = self._json_request(
            "POST",
            "/api/projects",
            {"session_id": session_id, "name": "Night Lights", "rows": rows, "grouping": "word"},
        )
        self.assertEqual(status, 201)
        self.assertTrue(resp["ok"])
        project = resp["project"]
        project_id = project["id"]
        self.assertEqual(project["name"], "Night Lights")
        self.assertEqual(project["lyrics_text"], lyrics)
        self.assertEqual(project["words"][0]["line_index"], 1)
        self.assertEqual(project["words"][2]["line_index"], 2)
        self.assertEqual(project["words"][0]["section_label"], "en")

        # 3. List, Get, Patch, and stream audio for project
        status, list_resp = self._json_request("GET", "/api/projects")
        self.assertEqual(status, 200)
        self.assertTrue(any(p["id"] == project_id for p in list_resp["projects"]))

        status, get_resp = self._json_request("GET", f"/api/projects/{project_id}")
        self.assertEqual(status, 200)
        self.assertEqual(get_resp["project"]["id"], project_id)

        status, patch_resp = self._json_request(
            "PATCH", f"/api/projects/{project_id}", {"name": "Night Lights (Final)"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(patch_resp["project"]["name"], "Night Lights (Final)")

        a_status, a_headers, a_body = self._request(
            "GET", f"/api/projects/{project_id}/audio", headers={"Range": "bytes=0-63"},
        )
        self.assertEqual(a_status, 206)
        self.assertEqual(len(a_body), 64)
        self.assertEqual(a_headers.get("accept-ranges"), "bytes")

        # 4. Upload test MP4 clip with auto-match
        v_body, v_ct = _encode_multipart(
            fields=[("project_id", "auto")],
            files=[("video", "dance_clip.mp4", self.clip_mp4.read_bytes(), "video/mp4")],
        )
        v_status, _, v_raw = self._request(
            "POST", "/api/studio/upload-video", body=v_body, headers={"Content-Type": v_ct},
        )
        self.assertEqual(v_status, 200)
        v_resp = json.loads(v_raw.decode("utf-8"))
        self.assertTrue(v_resp["ok"])
        video_id = v_resp["video"]["id"]
        self.assertEqual(v_resp["video_url"], f"/api/studio/videos/{video_id}")
        self.assertEqual(v_resp["matched_project_id"], project_id)
        self.assertEqual(v_resp["matched_project_name"], "Night Lights (Final)")
        self.assertIsNotNone(v_resp["match"])
        self.assertTrue(v_resp["match"]["matched"])
        self.assertAlmostEqual(v_resp["match"]["offset_seconds"], self.clip_offset, delta=0.15)

        # Stream uploaded video with Range
        vs_status, vs_headers, vs_body = self._request(
            "GET", f"/api/studio/videos/{video_id}", headers={"Range": "bytes=0-255"},
        )
        self.assertEqual(vs_status, 206)
        self.assertEqual(len(vs_body), 256)
        self.assertEqual(vs_headers.get("accept-ranges"), "bytes")

        # 5. Explicit /api/studio/match
        m_status, m_resp = self._json_request(
            "POST", "/api/studio/match", {"video_id": video_id, "project_id": project_id},
        )
        self.assertEqual(m_status, 200)
        self.assertEqual(m_resp["project_id"], project_id)
        self.assertTrue(m_resp["match"]["matched"])

        # 6. Presets CRUD
        p_status, presets_resp = self._json_request("GET", "/api/presets")
        self.assertEqual(p_status, 200)
        self.assertGreaterEqual(len(presets_resp["presets"]), 6)

        c_status, created_preset = self._json_request(
            "POST",
            "/api/presets",
            {"name": "My Test Style", "style": {"font": "Anton", "font_size": 80}},
        )
        self.assertEqual(c_status, 201)
        custom_preset_id = created_preset["preset"]["id"]

        # Deleting a builtin preset must fail with 400
        b_status, b_resp = self._json_request("DELETE", "/api/presets/tiktok_classic")
        self.assertEqual(b_status, 400)
        self.assertFalse(b_resp["ok"])

        # Deleting the custom preset succeeds
        dc_status, dc_resp = self._json_request("DELETE", f"/api/presets/{custom_preset_id}")
        self.assertEqual(dc_status, 200)
        self.assertTrue(dc_resp["ok"])

        # 7. Submit MP4 render job and poll until done
        r_status, render_resp = self._json_request(
            "POST",
            "/api/studio/render",
            {
                "items": [
                    {
                        "video_id": video_id,
                        "project_id": project_id,
                        "offset_seconds": v_resp["match"]["offset_seconds"],
                        "style": {
                            "font": "TikTokSans",
                            "display_mode": "words",
                            "animation": "pop",
                            "font_size": 48,
                        },
                        "output_name": "night_lights_clip",
                    }
                ]
            },
        )
        self.assertEqual(r_status, 202)
        self.assertTrue(render_resp["ok"])
        self.assertEqual(len(render_resp["jobs"]), 1)
        job_id = render_resp["jobs"][0]["id"]

        # Poll /api/studio/jobs/<job_id>
        deadline = time.time() + 30.0
        job = None
        while time.time() < deadline:
            j_status, j_resp = self._json_request("GET", f"/api/studio/jobs/{job_id}")
            self.assertEqual(j_status, 200)
            job = j_resp["job"]
            if job["status"] in {"done", "failed"}:
                break
            time.sleep(0.1)

        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "done", msg=f"Render job failed: {job}")
        self.assertIn("download_url", job)
        self.assertIn("preview_url", job)

        # List jobs endpoint includes our job
        jl_status, jl_resp = self._json_request("GET", "/api/studio/jobs")
        self.assertEqual(jl_status, 200)
        self.assertTrue(any(j["id"] == job_id for j in jl_resp["jobs"]))

        # 8. Download rendered MP4 and verify non-empty + Content-Disposition
        dl_status, dl_headers, dl_body = self._request("GET", job["download_url"])
        self.assertEqual(dl_status, 200)
        self.assertGreater(len(dl_body), 1000)
        self.assertIn("attachment", dl_headers.get("content-disposition", ""))
        self.assertEqual(dl_headers.get("content-type"), "video/mp4")

        # Verify path traversal on exports returns 404
        t_status, _, _ = self._request("GET", "/api/studio/exports/..%2Fproject.json")
        self.assertEqual(t_status, 404)

        # 9. Trial Reels plan & batch render
        plan_status, plan_resp = self._json_request(
            "POST",
            "/api/studio/trial-reels/plan",
            {
                "video_id": video_id,
                "count": 3,
                "style": {"font": "TikTokSans", "font_size": 48, "position_y": 0.55},
            },
        )
        self.assertEqual(plan_status, 200)
        self.assertTrue(plan_resp["ok"])
        self.assertEqual(len(plan_resp["variations"]), 3)

        tr_status, tr_resp = self._json_request(
            "POST",
            "/api/studio/trial-reels",
            {
                "video_id": video_id,
                "project_id": project_id,
                "offset_seconds": self.clip_offset,
                "count": 3,
                "style": {"font": "TikTokSans", "font_size": 48, "position_y": 0.55},
                "output_prefix": "night_lights_reel",
            },
        )
        self.assertEqual(tr_status, 202)
        self.assertTrue(tr_resp["ok"])
        self.assertEqual(len(tr_resp["jobs"]), 3)

        for job_item in tr_resp["jobs"]:
            jid = job_item["id"]
            deadline = time.time() + 30.0
            final_job = None
            while time.time() < deadline:
                js, jr = self._json_request("GET", f"/api/studio/jobs/{jid}")
                self.assertEqual(js, 200)
                final_job = jr["job"]
                if final_job["status"] in {"done", "failed"}:
                    break
                time.sleep(0.1)
            self.assertIsNotNone(final_job)
            self.assertEqual(final_job["status"], "done", msg=f"Trial reel job failed: {final_job}")
            self.assertIn("_trial_", final_job.get("filename", ""))


if __name__ == "__main__":
    unittest.main()
