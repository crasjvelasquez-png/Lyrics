# Step-by-Step Guide

This tool lets you time lyrics by hand against a vocal stem, then turns that
timing into an editable Final Cut Pro XML file. Each timed word becomes its own
title clip in Final Cut Pro.

## Fastest Path: Use the Interface

Build and open the macOS app:

```bash
cd ~/Lyrics
./install_macos.sh
open "/Applications/Lyric Studio.app"
```

You can also run the interface directly:

```bash
cd ~/Lyrics
.venv/bin/python web_app.py
```

Then open:

```text
http://127.0.0.1:7430/
```

In the interface:

1. Choose a vocal stem.
2. Paste the lyrics.
3. Open `Export settings` and check the file name, format, FPS and uppercase.
4. Click `Manually align`. The timing window opens.
5. Press Play, then tap Space as each word starts.
6. Hold Space on the last word of each lyric line, release at its end.
7. Download the timing CSV and `Export Final Cut XML`.
8. Import the downloaded `.fcpxml` into Final Cut Pro.

## Video Studio: Lyrics On Your Own Clips

After timing, `Save Song & Open Video Studio` takes you here.

1. Drop in one or many video clips. Each is matched to the song by its sound.
2. Click a clip, then pick a look. The look belongs to that clip only.
3. With two or more clips, `Give each clip a different look` spreads the
   presets across them; `Use this look on all clips` makes them match.
   Each clip shows its look name, so you can see the mix at a glance.
4. `Export All` renders every clip as an MP4, each in its own look.

## Content Packs: Many Videos From One Timing

Once a song is timed, one click turns it into a ready-made batch of videos in
Final Cut Pro:

- the full song, vertical (9:16)
- the full song, horizontal (16:9, for YouTube)
- up to 5 short hook clips (about 20 s each, or several lengths), each in more than one text style and, if you like, in several looks

Everything lands in one `.fcpxml` file, with the song already on every timeline.

### In the app

1. Open `Final Cut Pack` in the top bar, or click `Final Cut pack` on a saved
   song. A song you already timed is picked for you: no files to upload.
   (You can still choose `Upload audio and a timing file…` for a `.csv`,
   aligner `.json`/`.rtf` or `.lrc` made elsewhere.)
2. Under `Clips`, pick how many hooks, their lengths (such as `10, 20, 30`)
   and the text styles. A length that would repeat the exact same lyrics is
   skipped, but hooks of different lengths can still start on the same chorus.
3. Tick the looks you want. Every hook clip is made once in each look:
   - `Lime, black text`: lime `#8ACE00` background, lowercase Arial Narrow.
   - `White, black text`: the same on white.
   - `White text over your footage`: no background, so you drop in your own clips.
   - `Black, white text`: white on black.
   - `Pink, black text`: black on hot pink.
   - `Yellow, black capitals`: black capital letters on yellow.
   The first look you tick is used for the full-song videos.
4. Optional: top captions, one per line. The idea buttons add prompts fans
   can answer, such as `finish the lyric: {line}...` or `which line hit you
   hardest?`. Clips take turns using them. `{line}` becomes the clip's first lyric.
5. The line above the button shows how many clips you will get, before you
   make anything.
6. Click `Make content pack`, then `Open in Final Cut Pro`.

More looks, captions and lengths means more clips. A pack is limited to 60
clips; if you go over, the app tells you to pick fewer.

On the command line, the same things are `--looks brat,noir,pop`, `--caption`
(repeat it for several), `--captions-file` and `--hook-lengths 7,15,30`.

Packs are saved in `~/Movies/Lyric Content Packs/<song>/`, together with a copy
of the audio, a `.srt` subtitle file and `posting notes.md` (a checklist, the
project list and caption ideas).

### Text styles

- `Words build up`: words pop on one at a time and spread across the line,
  like a justified paragraph filling in.
- `One word at a time`: one big word in the middle.
- `Full lines`: the whole line at once (used for the 16:9 video).

### In Final Cut Pro

1. Import the `.fcpxml` (double-click it, or `File > Import > XML...`).
2. Each clip is its own project in the new event.
3. For the footage look: drag footage onto the `Drop footage here` gap and
   choose `Replace`. The words stay on top.
4. Select all vertical projects and use `File > Share` to export them together.

### Blur, glow or your own title look

Final Cut cannot take blur settings from this tool directly yet. Instead:

1. Style one title in Final Cut the way you want it (font, colour, Gaussian blur...).
2. Select that project and choose `File > Export XML...`.
3. In `More settings`, choose that file as the `Style sample`.

Every title in the next pack copies that look. If you picked several looks,
each one keeps its own text colour so the words stay readable.

### Command line (many songs at once)

Put each song in its own folder with its audio and timing file (plus an
optional `lyrics.txt` and `caption.txt`), then:

```bash
python3 content_pack.py "Songs/Querida" "Songs/Crush" --style brat
```

Useful flags: `--style reel`, `--hooks 5`, `--hook-length 15`,
`--modes build,word,line`, `--caption "pov: ..."`, `--style-sample look.fcpxml`,
`--background "#FFFFFF"`, `--text-color "#000000"`, `--no-horizontal`.

`--background` and `--text-color` only work with a single look.

Hook clips are a best guess: the tool favours the most repeated lyrics
(usually the chorus). Swap them if another part is stronger.

## 1. Timing Window Controls

- `Space`: tap as each word starts. Each tap ends the previous word.
- Hold `Space`: for the last word of a line; release when it ends.
- `P`: play or pause.
- `Undo last word`: step back one word.
- Playback speed `0.75×` or `0.50×`: more time to react. Times stay locked to
  the original audio.
- `Line breaks` grouping: time whole lines instead of single words.
- `Compose lyrics`: arrange timed words inside a shape (word grouping only).

## 2. Mixed-Language Lyrics

For songs that switch languages, mark each language section on its own line:

```text
[es]
Hola amor
[en]
I miss you
[fr]
mon coeur
```

The tags are removed before timing, and kept as section labels in the CSV:

```csv
index,word,start,end,match_status,confidence,transcript_word,section_index,section_label
```

Valid tags look like `[en]`, `[es]`, or `[pt-BR]`. Put them on their own line.
Mistyped standalone bracket tags are rejected so they do not accidentally become
lyric words. Inline tags such as `[en] Hola` are treated as lyric text; put the
tag on the line above.

## 3. Prepare or Edit a Word Timing CSV

You can also write or edit a timing CSV by hand.

Create or edit a file named `word_timings.csv` with this structure:

```csv
index,word,start,end
1,Hola,0.120,0.420
2,baby,0.430,0.760
3,vamos,0.800,1.100
```

Column meanings:

- `index`: word order, starting at `1`.
- `word`: the lyric word to show on screen.
- `start`: when the word appears, in seconds.
- `end`: when the word disappears, in seconds.

There is an example file at:

```bash
examples/word_timings.csv
```

## 4. Generate the FCPXML File From a CSV

Open Terminal in this folder:

```bash
cd ~/Lyrics
```

Run:

```bash
python3 lyric_fcpxml.py \
  --csv word_timings.csv \
  --output lyrics_titles.fcpxml \
  --fps 30 \
  --format vertical
```

If it works, Terminal will print:

```text
Wrote lyrics_titles.fcpxml
```

## 5. Import into Final Cut Pro

In Final Cut Pro:

1. Open the library or project where you want the lyric titles.
2. Choose `File > Import > XML...`.
3. Select `lyrics_titles.fcpxml`.
4. Import it.

Final Cut Pro will create a project with one editable title clip per word.

## 6. Check the Timing

Play the imported project against your song or vocal reference.

If the lyrics are early or late, regenerate with an offset:

```bash
python3 lyric_fcpxml.py \
  --csv word_timings.csv \
  --output lyrics_titles.fcpxml \
  --fps 30 \
  --format vertical \
  --offset 0.15
```

`--offset 0.15` shifts every title 150 ms later.

Use a negative value to shift earlier:

```bash
--offset -0.10
```

## 7. Adjust the Format

For vertical video, use:

```bash
--format vertical
```

This creates a `1080x1920` sequence.

For horizontal video, use:

```bash
--format horizontal
```

This creates a `1920x1080` sequence.

## 8. Optional Styling Flags

Uppercase every lyric word:

```bash
--uppercase
```

Force very short words to stay visible longer:

```bash
--min-duration 0.15
```

The default minimum duration is `0.10` seconds.

## 9. Recommended Editing Workflow

1. Time the lyrics in the app.
2. Download `word_timings.csv` and the `.fcpxml`.
3. Import into Final Cut Pro and watch the timing.
4. Fix any timing values in the CSV.
5. Regenerate the FCPXML from the CSV.
6. Import the corrected version.

The CSV is the source of truth. Once it is correct, you can regenerate the
Final Cut Pro XML as many times as needed.

## 10. Test the Tool

Run the tests:

```bash
python3 -m pytest -q
node --test web/*.test.mjs
```

You can also test with the included example CSV:

```bash
python3 lyric_fcpxml.py \
  --csv examples/word_timings.csv \
  --output examples/lyrics_titles.fcpxml \
  --fps 30 \
  --format vertical \
  --uppercase
```

## Troubleshooting

If you see a missing CSV column error, make sure your CSV header starts with:

```csv
index,word,start,end
```

If the timing window does not open in a browser, allow pop-ups for
`127.0.0.1`.

If Final Cut Pro import fails, try a short test CSV first, then confirm the
generated file ends in `.fcpxml`.

If the timing feels slightly off everywhere, use `--offset`.

If only some words are wrong, edit those rows in the CSV.
