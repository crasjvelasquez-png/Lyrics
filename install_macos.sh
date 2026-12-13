#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"

export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Error: Lyric Studio's desktop installer is for macOS only."
  exit 1
fi

if [[ "$(uname -m)" != "arm64" ]]; then
  echo "Warning: This Mac is not Apple Silicon ($(uname -m)). The .app launcher targets arm64."
fi

if ! command -v cc >/dev/null 2>&1; then
  echo "Apple Command Line Tools are needed to build the app."
  echo "Run: xcode-select --install"
  echo "Finish the popup, then run ./install_macos.sh again."
  exit 1
fi

find_python() {
  local candidate
  for candidate in \
    /opt/homebrew/bin/python3.13 \
    /opt/homebrew/bin/python3.12 \
    /opt/homebrew/bin/python3.14 \
    /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
    /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 \
    /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 \
    /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
    /opt/homebrew/bin/python3 \
    "$(command -v python3 2>/dev/null || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then
      if "$candidate" -c 'import sys; raise SystemExit(0 if (3, 12) <= sys.version_info[:2] <= (3, 14) else 1)' 2>/dev/null; then
        echo "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo "Installing ffmpeg with Homebrew..."
    brew install ffmpeg
  else
    echo "ffmpeg is required for video and audio features."
    echo "Install Homebrew first (https://brew.sh), then run: brew install ffmpeg python@3.13"
    exit 1
  fi
fi

PYTHON_BIN="$(find_python || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  if command -v brew >/dev/null 2>&1; then
    echo "Installing Python 3.13 with Homebrew..."
    brew install python@3.13
    PYTHON_BIN="$(find_python || true)"
  fi
fi

if [[ -z "$PYTHON_BIN" ]]; then
  echo "Python 3.12, 3.13, or 3.14 is required."
  echo "Install Homebrew (https://brew.sh) and run: brew install python@3.13"
  exit 1
fi

echo "Using Python: $PYTHON_BIN ($("$PYTHON_BIN" --version))"

if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  if ! "$ROOT_DIR/.venv/bin/python" -c 'import sys; raise SystemExit(0 if (3, 12) <= sys.version_info[:2] <= (3, 14) else 1)' 2>/dev/null; then
    echo "Replacing older .venv with $PYTHON_BIN..."
    rm -rf "$ROOT_DIR/.venv"
  fi
fi

if [[ ! -x "$ROOT_DIR/.venv/bin/python" ]]; then
  echo "Creating local Python environment in $ROOT_DIR/.venv..."
  "$PYTHON_BIN" -m venv "$ROOT_DIR/.venv"
fi

echo "Installing Lyric Studio dependencies..."
"$ROOT_DIR/.venv/bin/python" -m pip install --upgrade pip >/dev/null
"$ROOT_DIR/.venv/bin/python" -m pip install -r "$ROOT_DIR/requirements.lock"
"$ROOT_DIR/.venv/bin/python" -c "import launch_app"

echo "Building and installing Lyric Studio.app into /Applications..."
"$ROOT_DIR/.venv/bin/python" "$ROOT_DIR/build_macos_app.py" --install

echo ""
echo "Done! Open Lyric Studio from your Applications folder (or Spotlight)."
echo "Keep this folder ($ROOT_DIR) where it is so the app can keep using its Python environment."
