#!/usr/bin/env python3
"""Launch the Lyric FCPXML web interface from a desktop app."""

from __future__ import annotations

import os

os.environ["PATH"] = f"/opt/homebrew/bin:/usr/local/bin:{os.environ.get('PATH', '')}"

import threading

import webview

import web_app


HOST = "127.0.0.1"
PORT = 7430


class DesktopBridge:
    """Open one native manual-timing window and release its temp session on close."""

    def __init__(self) -> None:
        self.manual_window = None
        self.manual_session_id: str | None = None

    def manual_timing_open(self) -> bool:
        if self.manual_window is None:
            return False
        try:
            self.manual_window.bring_to_front()
        except Exception:
            pass
        return True

    def open_manual_timing(self, url: str, session_id: str) -> bool:
        if self.manual_timing_open():
            return False
        window = webview.create_window(
            "Manual timing",
            url,
            width=900,
            height=760,
            min_size=(560, 560),
        )
        self.manual_window = window
        self.manual_session_id = session_id

        def release_session() -> None:
            if self.manual_session_id:
                web_app.MANUAL_TIMING_SESSIONS.delete(self.manual_session_id)
            self.manual_window = None
            self.manual_session_id = None

        window.events.closed += release_session
        return True


def find_port(start_port: int) -> int:
    return web_app.find_available_port(HOST, start_port)


def main() -> int:
    webview.settings["ALLOW_DOWNLOADS"] = True
    port = find_port(PORT)
    server = web_app.create_server(HOST, port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    url = f"http://{HOST}:{port}/"
    print(f"Lyric Studio app: {url}")

    try:
        bridge = DesktopBridge()
        webview.create_window(
            "Lyric Studio",
            url,
            width=1360,
            height=880,
            min_size=(980, 680),
            js_api=bridge,
        )
        webview.start(gui="cocoa")
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        web_app.MANUAL_TIMING_SESSIONS.clear()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
