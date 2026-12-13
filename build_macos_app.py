#!/usr/bin/env python3
"""Build and optionally install the macOS app bundle for Lyric Studio."""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent
APP_NAME = "Lyric Studio"
APP_DIR = ROOT / "dist" / f"{APP_NAME}.app"
CONTENTS = APP_DIR / "Contents"
MACOS = CONTENTS / "MacOS"
RESOURCES = CONTENTS / "Resources"
APP_RESOURCES = RESOURCES / "app"
ICON_PATH = RESOURCES / "LyricIcon.icns"

BUNDLE_PYTHON_FILES = (
    "lyric_fcpxml.py",
    "content_pack.py",
    "project_store.py",
    "audio_match.py",
    "video_render.py",
    "web_app.py",
    "launch_app.py",
    "requirements.lock",
)


def draw_icon(size: int) -> Image.Image:
    """Draw a clean, generic Lyric Studio macOS app icon."""
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    pad = int(size * 0.06)
    radius = int(size * 0.22)
    box = (pad, pad, size - pad, size - pad)

    # Dark studio squircle base with subtle top border highlight
    draw.rounded_rectangle(box, radius=radius, fill="#15171C")
    draw.rounded_rectangle(
        box,
        radius=radius,
        outline=(255, 255, 255, 28),
        width=max(2, size // 128),
    )

    # Crisp centered play triangle (represents video)
    tri_left = int(size * 0.40)
    tri_right = int(size * 0.67)
    tri_top = int(size * 0.24)
    tri_bottom = int(size * 0.54)
    tri_mid = (tri_top + tri_bottom) // 2
    draw.polygon(
        [(tri_left, tri_top), (tri_right, tri_mid), (tri_left, tri_bottom)],
        fill="#F8F9FA",
    )

    # Active highlighted lyric bar (warm gold)
    bar1_margin = int(size * 0.22)
    bar1_top = int(size * 0.63)
    bar1_h = max(6, int(size * 0.075))
    draw.rounded_rectangle(
        (bar1_margin, bar1_top, size - bar1_margin, bar1_top + bar1_h),
        radius=bar1_h // 2,
        fill="#F2CA46",
    )

    # Secondary lyric bar (soft light gray)
    bar2_margin = int(size * 0.30)
    bar2_top = int(size * 0.75)
    bar2_h = max(5, int(size * 0.06))
    draw.rounded_rectangle(
        (bar2_margin, bar2_top, size - bar2_margin, bar2_top + bar2_h),
        radius=bar2_h // 2,
        fill=(248, 249, 250, 125),
    )

    return image


def default_install_dir() -> Path:
    system_apps = Path("/Applications")
    if system_apps.is_dir() and os.access(system_apps, os.W_OK):
        return system_apps
    user_apps = Path.home() / "Applications"
    user_apps.mkdir(parents=True, exist_ok=True)
    return user_apps


def install_app(app_dir: Path, install_dir: Path | None = None) -> Path:
    target_dir = install_dir or default_install_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / app_dir.name
    staging = target_dir / f".{app_dir.name}.staging"
    if staging.exists():
        shutil.rmtree(staging)
    shutil.copytree(app_dir, staging, symlinks=True)
    if destination.exists():
        shutil.rmtree(destination)
    staging.rename(destination)
    # Refresh timestamp so Finder/Dock updates the icon & bundle metadata
    os.utime(destination, None)
    print(f"Installed {destination}")
    return destination


def build_app() -> Path:
    if APP_DIR.exists():
        shutil.rmtree(APP_DIR)
    MACOS.mkdir(parents=True)
    RESOURCES.mkdir(parents=True)

    draw_icon(1024).save(ICON_PATH, format="ICNS")

    APP_RESOURCES.mkdir()
    for filename in BUNDLE_PYTHON_FILES:
        shutil.copy2(ROOT / filename, APP_RESOURCES / filename)
    shutil.copytree(ROOT / "web", APP_RESOURCES / "web")

    launcher = MACOS / APP_NAME
    venv_python = ROOT / ".venv" / "bin" / "python"
    fallback_venv_python = ROOT.parent / ".venv" / "bin" / "python"
    launcher_source = textwrap.dedent(
        f"""
        #include <errno.h>
        #include <limits.h>
        #include <signal.h>
        #include <stdio.h>
        #include <stdlib.h>
        #include <string.h>
        #include <sys/types.h>
        #include <sys/wait.h>
        #include <time.h>
        #include <unistd.h>

        int main(int argc, char *argv[]) {{
            char executable[PATH_MAX];
            char app_root[PATH_MAX];
            char *slash;
            if (realpath(argv[0], executable) == NULL) {{
                perror("Unable to resolve app launcher");
                return 1;
            }}
            slash = strrchr(executable, '/');
            if (slash == NULL) return 1;
            *slash = '\\0';
            snprintf(app_root, sizeof(app_root), "%s/../Resources/app", executable);
            if (chdir(app_root) != 0) {{
                perror("Unable to enter app resources");
                return 1;
            }}
            setenv("PYTHONDONTWRITEBYTECODE", "1", 1);

            const char *python = access("{venv_python}", X_OK) == 0
                ? "{venv_python}"
                : (access("{fallback_venv_python}", X_OK) == 0
                    ? "{fallback_venv_python}" : "/usr/bin/python3");
            pid_t child = fork();
            if (child < 0) {{
                perror("Unable to launch Lyric Studio");
                return 1;
            }}
            if (child == 0) {{
                setpgid(0, 0);
                execl("/usr/bin/arch", "arch", "-arm64", python,
                      "launch_app.py", (char *)NULL);
                perror("Unable to start Python runtime");
                _exit(127);
            }}
            setpgid(child, child);
            int status = 0;
            while (waitpid(child, &status, 0) < 0 && errno == EINTR) {{}}

            /* Framework Python can leave a GUI child in this process group.
               Keep the bundle executable alive until that window exits. */
            struct timespec pause = {{.tv_sec = 0, .tv_nsec = 100000000}};
            while (kill(-child, 0) == 0 || errno == EPERM) nanosleep(&pause, NULL);
            return WIFEXITED(status) ? WEXITSTATUS(status) : 0;
        }}
        """
    ).strip()
    subprocess.run(
        ["cc", "-arch", "arm64", "-x", "c", "-", "-o", str(launcher)],
        input=launcher_source,
        text=True,
        check=True,
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    (CONTENTS / "Info.plist").write_text(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>{APP_NAME}</string>
  <key>CFBundleIconFile</key>
  <string>LyricIcon</string>
  <key>CFBundleIdentifier</key>
  <string>local.lyric-studio.app</string>
  <key>CFBundleName</key>
  <string>{APP_NAME}</string>
  <key>CFBundleDisplayName</key>
  <string>{APP_NAME}</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>2.0</string>
  <key>CFBundleVersion</key>
  <string>2</string>
  <key>LSMinimumSystemVersion</key>
  <string>11.0</string>
</dict>
</plist>
""",
        encoding="utf-8",
    )

    subprocess.run(["codesign", "--force", "--sign", "-", str(APP_DIR)], check=False)
    print(f"Built {APP_DIR}")
    return APP_DIR


def main() -> int:
    if sys.platform != "darwin":
        raise SystemExit("This builder creates a macOS .app bundle and must run on macOS.")
    parser = argparse.ArgumentParser(description="Build and install Lyric Studio.app")
    parser.add_argument(
        "--install",
        action="store_true",
        default=True,
        help="Install the built app into /Applications (default: enabled).",
    )
    parser.add_argument(
        "--no-install",
        dest="install",
        action="store_false",
        help="Only build into dist/ without installing to /Applications.",
    )
    parser.add_argument(
        "--install-dir",
        type=Path,
        default=None,
        help="Override the installation directory.",
    )
    args = parser.parse_args()
    app_dir = build_app()
    if args.install:
        install_app(app_dir, args.install_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
