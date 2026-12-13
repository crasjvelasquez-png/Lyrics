# Lyric Studio

Local macOS tool for timing lyrics by hand, building lyric videos in Video
Studio, and turning timed lyrics into editable Final Cut Pro title clips.

For a practical walkthrough of the interface and command line, see [GUIDE.md](GUIDE.md).

## Install on an Apple Silicon Mac (M1/M2/M3/M4)

```bash
git clone https://github.com/crasjvelasquez-png/Lyrics.git ~/Lyrics
cd ~/Lyrics
./install_macos.sh
```

That creates a local Python environment inside `~/Lyrics/.venv`, installs the
locked packages (`Pillow`, `pywebview`, `numpy`, and `scipy`), builds
**Lyric Studio.app**, and copies it into `/Applications`. Keep the `~/Lyrics`
folder in place after installing because the app uses `~/Lyrics/.venv` to run.

To update later after new changes are pushed to GitHub:

```bash
cd ~/Lyrics
git pull
./install_macos.sh
```

## Launch the interface

Open **Lyric Studio** from `/Applications`, or run the web interface directly:

```bash
.venv/bin/python web_app.py
```

Then open `http://127.0.0.1:7430/`.

## Manual timing workflow

1. Choose a vocal stem and paste the lyrics.
2. Set the export options (file name, format, FPS, uppercase).
3. Click `Manually align`. The timing editor opens in its own window.
4. Press Play and tap Space as each word starts. Hold Space on the last word
   of each line and release at its end. P plays or pauses.
5. Download the timing CSV and the Final Cut XML, or open `Compose lyrics`.

Playback can be slowed to 0.75x or 0.5x; recorded times stay locked to the
original audio. Choose `Line breaks` grouping to time whole lines instead of
single words.

Mixed-language lyrics can keep section tags on their own lines. They are
removed from the on-screen words and kept as section labels in the CSV:

```text
[es]
Hola amor
[en]
I miss you
```

## Content packs

Turn a timed song into one Final Cut Pro import holding the full song (9:16 and
16:9) plus hook clips, with the audio on every timeline and a lime, white or
footage-ready look:

```bash
python3 content_pack.py --audio song.wav --timing timings.csv --style brat
python3 content_pack.py "Songs/Querida" "Songs/Crush"   # one folder per song
```

For more variety from one song, add several looks (`brat`, `deluxe`, `reel`,
`noir`, `pop`, `poster`), several captions and several hook lengths. Use
`{line}` in a caption to insert the clip's first lyric:

```bash
python3 content_pack.py "Songs/Querida" --looks brat,noir,pop \
  --caption "pov: {line}" --caption "wait for it" --hook-lengths 10,20
```

The interface has the same tool at `/pack.html`. See GUIDE.md, "Content Packs".

## Command line: CSV to FCPXML

Turn an existing timing CSV into Final Cut Pro XML:

```bash
python3 lyric_fcpxml.py \
  --csv word_timings.csv \
  --output lyrics_titles.fcpxml \
  --fps 30 \
  --format vertical \
  --offset 0.0
```

Then import `lyrics_titles.fcpxml` in Final Cut Pro with `File > Import > XML...`.

The timing CSV keeps the words and timing columns first, and may include extra
metadata columns:

```csv
index,word,start,end,match_status,confidence,transcript_word,section_index,section_label
1,Hola,0.120,0.420,manual,,,1,es
2,baby,0.430,0.760,manual,,,2,en
```

## Useful options

- `--offset 0.15`: shift every title later by 150 ms.
- `--min-duration 0.10`: enforce a minimum visible title length.
- `--uppercase`: uppercase title text.
- `--format vertical` or `--format horizontal`: choose 1080x1920 or 1920x1080 sequence dimensions.
- `--fps 30`: choose frame quantization for FCPXML timing.
- `--group line --lyrics lyrics.txt`: one title per lyric line.
- `--style-fcpxml sample.fcpxml`: copy title style from an exported sample.

## Environment

The preferred runtime is the repo's `.venv` (Python 3.12–3.14 on Apple Silicon,
plus `ffmpeg`/`ffprobe`); `./install_macos.sh` sets it up automatically, or
install manually with `.venv/bin/python -m pip install -r requirements.lock`.

After `.venv/bin/python build_macos_app.py --install`, validate the resulting
app independently:

```bash
.venv/bin/python validate_macos_bundle.py "/Applications/Lyric Studio.app"
```

## Your library (songs, clips, exports)

Everything you make lives in one library folder, separate from this code:

```
Lyric Studio/            (default: ~/Movies/Lyric Studio)
  songs/
    <Song Name>__<id>/
      project.json       the song file: lyrics, timing, look, saved Studio edit
      <song audio>
      clips/             clips saved into this song's edit
  inbox/                 clips dropped in but not saved into a song yet
  exports/<Song Name>/   finished MP4s
  presets.json           saved lyric looks
```

In Studio, **Save** (Cmd+S) stores the clips, trims, hooks and looks into the
song. Picking that song again reopens them (**Open edit**). **Save as…**
(Cmd+Shift+S) copies the whole song folder, clips included, under a new name.

### Using more than one laptop

- Code: this repo, through GitHub. Media is ignored by `.gitignore`.
- Library: keep it in a synced folder (iCloud Drive, Google Drive, Dropbox) or
  on an external SSD, and point each laptop at it by creating
  `~/Library/Application Support/Lyric Studio/settings.json`:

  ```json
  { "library_dir": "~/Library/Mobile Documents/com~apple~CloudDocs/Lyric Studio" }
  ```

- Open the app on one laptop at a time, and let the sync finish before
  switching, so two copies of `project.json` never fight.
