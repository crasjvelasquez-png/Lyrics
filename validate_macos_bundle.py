#!/usr/bin/env python3
"""Validate a built Lyric Studio bundle without importing checkout source code."""

from __future__ import annotations

import argparse
import os
import plistlib
import signal
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path, nargs="?", default=Path("dist/Lyric Studio.app"))
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    contents = bundle / "Contents"
    plist_path = contents / "Info.plist"
    if not plist_path.exists():
        raise SystemExit(f"Missing Info.plist in {bundle}")
    with plist_path.open("rb") as source:
        plist = plistlib.load(source)
    exec_name = plist.get("CFBundleExecutable")
    if not exec_name:
        raise SystemExit("Info.plist is missing CFBundleExecutable.")
    executable = contents / "MacOS" / exec_name
    resources = contents / "Resources" / "app"
    required = [
        executable,
        plist_path,
        resources / "lyric_fcpxml.py",
        resources / "content_pack.py",
        resources / "project_store.py",
        resources / "audio_match.py",
        resources / "video_render.py",
        resources / "web_app.py",
        resources / "launch_app.py",
        resources / "requirements.lock",
        resources / "web" / "index.html",
        resources / "web" / "studio.html",
        resources / "web" / "pack.html",
        resources / "web" / "fonts" / "TikTokSans-Bold.ttf",
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise SystemExit("Bundle is incomplete: " + ", ".join(missing))
    if not os.access(executable, os.X_OK):
        raise SystemExit("Bundle launcher is not executable.")

    process = subprocess.Popen(
        [str(executable)],
        cwd="/",
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(40):
            for port in range(7430, 7451):
                try:
                    with urlopen(f"http://127.0.0.1:{port}/", timeout=0.25) as response:
                        if response.status == 200:
                            with urlopen(f"http://127.0.0.1:{port}/studio.html", timeout=0.25) as studio_resp:
                                if studio_resp.status == 200:
                                    print(f"Bundle validation passed on port {port}.")
                                    return 0
                except OSError:
                    pass
            time.sleep(0.25)
        raise SystemExit("Bundle did not serve / and /studio.html within 10 seconds.")
    finally:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=3)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass


if __name__ == "__main__":
    raise SystemExit(main())
