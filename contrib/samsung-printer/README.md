# Samsung printer (AirPrint)

A tool that lets an agent print on a Samsung C43x (Xpress C430W) or a similar
AirPrint printer, straight over IPP from the MyAgent host: no CUPS and no
driver. It is meant for hosts where the Samsung driver cannot run (it ships
only x86 binaries, so not on a Jetson or a Raspberry Pi).

An [add-on](../../docs/ADDONS.md): kept in `contrib/` because it depends on a
device you may not have, and installed on request.

## Requirements

- Ghostscript (`gs`) on the host.
- `avahi-browse`, only to find the printer when no address is set.
- Pillow, installed with the add-on into the server's virtualenv. Only images
  need it.

## Install

From a terminal, for a per-user install and a checkout in `~/src/myagent`:

```bash
cd ~/myagent/bin/server && .venv/bin/python -m app.addons install --path ~/src/myagent/contrib/samsung-printer
```

No restart. The printer address goes in **Tools → Print on the Samsung printer
→ Settings**; left empty, the tool looks for the printer on the network. Then
add the tool to the agents that may print.

## Actions

| Action | What it does |
| --- | --- |
| `print` | prints `file` (PDF, PostScript, image, text), optionally `first_page`/`last_page`, `copies`, `monochrome` |
| `preview` | PNGs of the first pages (at most 4) in the agent's workspace; nothing is sent |
| `cancel` | stops the job being printed (at the end of its sheet) and empties the queue |
| `status` | printer state, paper, queued jobs |
| `counters` | page counters and toner levels, from the printer's web service |
| `test` | one test page |
| `list` | IPP printers found on the network |

Before a job is sent the tool checks the printer: if it needs paper, a door is
open or it does not accept jobs, nothing is printed unless `force` is set.
`cancel` skips that check: a jammed printer is when it is needed.

## How it prints

Documents become Apple Raster (URF), A4 at 300 dpi, sRGB 24 bit or gray 8 bit,
through Ghostscript's `urf` device. That device is CUPS' gdevcups driving the
libcups Apple Raster writer, the encoder CUPS uses for AirPrint. Its defaults
(1 bit per pixel) are not valid AirPrint, so the tool sets the colour space and
depth explicitly.

Before sending, `urf_encoder.check_urf` decodes the stream with the libcups
rules. A stream the printer cannot decode would come out as a sheet reading
`URF ERROR - [URF] Decoding Fail. LINE : n`. Seen with this printer:

| Sheet | Stream |
| --- | --- |
| `LINE : 30` | 1 bit per pixel (the `urf` device left at its defaults) |
| `LINE : 38` | colour space 5 (DeviceRGB) instead of 1 (sRGB) |
| `LINE : 381` | a `0x80` byte after every complete line |

In URF `0x80` fills the rest of a line with white. It is not an end-of-line
marker: a line ends when it reaches the page width.
