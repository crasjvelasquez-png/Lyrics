# Repository Instructions

## macOS app auto-reinstall

After making any code, asset, or UI changes in this repository, always rebuild and reinstall the macOS app so `/Applications/Lyric Studio.app` stays up to date:

```bash
.venv/bin/python build_macos_app.py --install
```

## GitHub commit handoff

After making any changes in this repository, end the final response with a commit-ready handoff containing:

- `Summary title`: a concise, imperative title suitable for a GitHub commit.
- `Description`: a short explanation of the changes made and their purpose, suitable for the GitHub commit description.

Always include both fields, even when the change is small. Describe only changes made during the current task, and do not include unrelated pre-existing worktree changes.
