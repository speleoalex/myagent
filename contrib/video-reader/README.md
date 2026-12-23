# Video reader

A reader for the `file_read` tool: with it, `file_read("talk.mp4")` returns what is said
in the video and the text written on screen, and `more="frames"` shows frames
of it in the chat. Without it the bundled Audio reader reads a video's sound
only.

An [add-on](../../docs/ADDONS.md): kept in `contrib/` because it runs ffmpeg
over the whole picture, which a small machine may not want for every video.
It installs into your readers (`~/myagent/readers/video`), where it takes the
video extensions over from the Audio reader.

## What it returns

- **Speech**: the transcript, from the Audio reader (faster-whisper).
- **Text on screen**: OCR of frames picked where the picture stands still,
  one line per text that changed, with its time (`[0:12] ...`). Captions that
  slide in come out of OCR scrambled while they move and right once they
  stop, so the still moments come first, then the frames just after a cut,
  then evenly spaced ones.
- **`frames`**: frames shown to the user; `frames 1:20` that moment,
  `frames 1:00-2:00` that stretch.

## Requirements

- `ffmpeg` and `ffprobe`. Some builds decode video only in hardware (the one
  of a Jetson): put a software build in `~/.local/bin/ffmpeg`, or name it in
  the environment variable `MYAGENT_FFMPEG`.
- `tesseract` with the English and Italian data, for the text on screen.
- faster-whisper in the server's virtualenv, for the speech (the same the
  Audio reader needs). Without it the speech is skipped with a note, and the
  text on screen is still read: ffmpeg and tesseract are all the add-on itself
  needs.

## Install

Open **Tools → Add-ons**, show the catalog and install *Video reader*. From a
terminal, for a per-user install and a checkout in `~/src/myagent`:

```bash
cd ~/myagent/bin/server && .venv/bin/python -m app.addons install --path ~/src/myagent/contrib/video-reader
```

No restart: the next `file_read` of a video uses it.
