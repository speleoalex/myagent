"""The devices of the machine MyAgent runs on, for network_scan.

[(what, proposal)], read from /sys, /proc and /dev: Linux only, like the
satellite that cameras and microphones are proposed for. Printers come from
CUPS, so macOS has them too. Each source is optional: a missing one gives
nothing, never an error.
"""
import grp
import os
import re
import subprocess
from pathlib import Path

# Module paths so the tests can point them at a fake tree.
SYS = Path("/sys")
PROC = Path("/proc")
DEV = Path("/dev")


def read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def cameras():
    """The nodes the satellite's camera tool captures from: USB webcams
    (uvcvideo; the second node of each carries metadata only) and loopback
    relays (v4l2loopback: how a laptop camera behind Intel IPU6 is reached).
    The raw nodes of an ISP or a codec are left out: dozens of them, none
    gives a picture on its own."""
    found = []
    nodes = sorted((SYS / "class" / "video4linux").glob("video*"),
                   key=lambda node: int(node.name[5:]))
    for node in nodes:
        loopback = "/virtual/" in str(node.resolve())
        webcam = ((node / "device" / "driver").resolve().name == "uvcvideo"
                  and read(node / "index") == "0")
        if loopback or webcam:
            found.append((f'camera "{read(node / "name")}" (/dev/{node.name})',
                          "satellite: photos for the agents"))
    return found


def microphones():
    """USB sound cards that capture. A built-in chip has capture streams
    with nothing behind them (a Jetson's APE has twenty): only a USB card
    says that a microphone was plugged in."""
    asound = PROC / "asound"
    names = dict(re.findall(r"^\s*(\d+) \[[^\]]*\]: .*? - (.+)$",
                            read(asound / "cards"), re.M))
    cards = sorted({int(line.split("-")[0]) for line in read(asound / "pcm").splitlines()
                    if "capture" in line})
    return [(f'microphone "{names.get(str(card), card)}"', "satellite: talk to an agent by voice")
            for card in cards if (asound / f"card{card}" / "usbid").exists()]


def serial_ports():
    """USB serial adapters by their stable name: microcontrollers, Zigbee
    and Z-Wave sticks. A tool built for one runs as this user, so whether
    this user may open it is said here."""
    found = []
    for link in sorted((DEV / "serial" / "by-id").glob("*")):
        try:
            group = grp.getgrgid(link.stat().st_gid).gr_name
        except (OSError, KeyError):
            continue
        name = re.sub(r"_+", " ", re.sub(r"^usb-|-if\d+(-port\d+)?$", "", link.name))
        proposal = "tool" if os.access(link, os.R_OK | os.W_OK) else \
            f"tool: no access for this user, group {group}"
        found.append((f'serial "{name}" ({link})', proposal))
    return found


def printers():
    """The CUPS print queues, by name."""
    try:
        out = subprocess.run(["lpstat", "-e"], capture_output=True, text=True,
                             timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [(f'printer "{queue}"', f"tool: print with lp -d {queue}") for queue in out.split()]


def devices():
    return cameras() + microphones() + serial_ports() + printers()
