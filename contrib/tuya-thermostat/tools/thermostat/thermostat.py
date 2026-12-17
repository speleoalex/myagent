#!/usr/bin/env python3
"""Tuya thermostat on the local network: read it, set it.

Talks to the device itself (TCP 6668, Tuya protocol 3.3), so it keeps working
with the internet down and nothing leaves the house. The protocol is small
enough to write here: a framed message with a CRC and an AES-128-ECB payload
keyed by the device's local key. AES is the one thing the standard library
lacks, hence the `cryptography` import.

Only 3.3 is spoken. 3.4 and 3.5 negotiate a session key first, and some 3.3
devices ("device22") want a different query: both are reported as errors
instead of guessed at, because there was no such device to test against.

`watch` is meant as the check of a scheduled task (Task.check): it prints
nothing while the heating behaves, and an alert when it has called for heat
for hours without the room warming, the one sign of low radiator pressure a
thermostat can see. The scheduler wakes no model for the rounds that print
nothing.
"""
import binascii
import json
import os
import re
import socket
import struct
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:
    sys.exit("python package 'cryptography' is not installed")

PORT = 6668
TIMEOUT = 5
PREFIX = 0x000055AA
SUFFIX = 0x0000AA55
CONTROL = 0x07
DP_QUERY = 0x0A
# Every command but the query carries this in clear before the ciphertext.
VERSION_HEADER = b"3.3" + bytes(12)
# Frames are a few hundred bytes: a longer one is not a thermostat talking.
MAX_FRAME = 4096
# A guard against a slip of the model (210 for 21), not the device's range:
# the device applies its own limits, and a value it did not take is an error.
MIN_TARGET = 5.0
MAX_TARGET = 35.0
# The device acknowledges a write and still answers the old values for a
# moment (about two seconds, seen live), so the status is read until it agrees.
SETTLE_WAIT = 6
SETTLE_EVERY = 0.5
DATAPOINT = re.compile(r"([a-z_]+)=(\d+)(?:/(\d+))?")
# watch: calling for heat in earnest is the room this far below the target; an
# alert needs that for WATCH_HOURS with the room never WATCH_RISE above where
# it started. At most one a day, and only in the daytime hours.
WATCH_GAP = 1.5
WATCH_HOURS = 3
WATCH_RISE = 0.3
WATCH_DAYTIME = range(7, 23)


class ToolError(Exception):
    pass


def setting(key):
    value = os.environ.get("TOOL_" + key.upper(), "").strip()
    if not value:
        raise ToolError(f"thermostat not configured: setting '{key}' is empty")
    return value


def parse_datapoints(text):
    """'power=1 target=2/10' -> {'power': ('1', 1), 'target': ('2', 10)}."""
    points = {}
    for token in text.split():
        match = DATAPOINT.fullmatch(token)
        if not match or match.group(3) == "0":
            raise ToolError(f"setting 'datapoints': cannot read '{token}'")
        points[match.group(1)] = (match.group(2), int(match.group(3) or 1))
    return points


def encrypt(key, data):
    pad = 16 - len(data) % 16
    aes = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return aes.update(data + bytes([pad]) * pad) + aes.finalize()


def decrypt(key, data):
    aes = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    plain = aes.update(data) + aes.finalize()
    return plain[:-plain[-1]]


class Device:
    def __init__(self, address, device_id, key):
        self.device_id = device_id
        self.key = key
        self.sequence = 0
        try:
            self.sock = socket.create_connection((address, PORT), timeout=TIMEOUT)
        except OSError:
            raise ToolError(f"thermostat unreachable at {address}") from None

    def send(self, command, body):
        body = {"devId": self.device_id, "uid": self.device_id,
                "t": str(int(time.time())), **body}
        # Compact separators: the device ignores JSON that contains spaces.
        payload = encrypt(self.key, json.dumps(body, separators=(",", ":")).encode())
        if command != DP_QUERY:
            payload = VERSION_HEADER + payload
        self.sequence += 1
        frame = struct.pack(">4I", PREFIX, self.sequence, command, len(payload) + 8) + payload
        self.sock.sendall(frame + struct.pack(">2I", binascii.crc32(frame), SUFFIX))

    def read(self, size):
        data = b""
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise ToolError("thermostat closed the connection")
            data += chunk
        return data

    def receive(self, command):
        """The answer to `command`; the device may push status frames before it."""
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            prefix, _, received, length = struct.unpack(">4I", self.read(16))
            if prefix != PREFIX or not 12 <= length <= MAX_FRAME:
                raise ToolError("thermostat sent an unreadable frame")
            frame = self.read(length)
            if received == command:
                return struct.unpack(">I", frame[:4])[0], frame[4:-8]
        raise ToolError("thermostat did not answer")

    def decode(self, payload):
        if payload.startswith(b"3.3"):
            payload = payload[len(VERSION_HEADER):]
        try:
            text = decrypt(self.key, payload).decode()
        except (ValueError, IndexError):
            raise ToolError("thermostat answer unreadable: check the local key") from None
        if "data unvalid" in text:
            raise ToolError("this device needs the 'device22' query, not supported")
        try:
            return json.loads(text)["dps"]
        except (ValueError, KeyError, TypeError):
            raise ToolError("thermostat answer unreadable: check the local key") from None

    def status(self):
        self.send(DP_QUERY, {"gwId": self.device_id})
        _, payload = self.receive(DP_QUERY)
        return self.decode(payload)

    def control(self, values):
        self.send(CONTROL, {"dps": values})
        code, _ = self.receive(CONTROL)
        if code:
            raise ToolError(f"thermostat refused the command (code {code})")

    def settled(self, values):
        """The status once it shows `values`, or the last one read, and which."""
        deadline = time.monotonic() + SETTLE_WAIT
        while True:
            status = self.status()
            shown = all(status.get(number) == value for number, value in values.items())
            if shown or time.monotonic() >= deadline:
                return status, shown
            time.sleep(SETTLE_EVERY)


def render(values, points):
    # Without a map the raw datapoints are shown: that is how the map is written.
    if not points:
        return [f"dp {number}: {json.dumps(value)}" for number, value in values.items()]
    lines = []
    for name, (number, divisor) in points.items():
        value = values.get(number)
        if isinstance(value, bool):
            text = "on" if value else "off"
        elif isinstance(value, (int, float)):
            text = f"{value / divisor:g}"
            if name in ("target", "current"):
                text += " C"
        elif value is None:
            continue
        else:
            text = str(value)
        lines.append(f"{name}: {text}")
    return lines


def reading(status, points, name):
    """One named datapoint, scaled; None when the device did not send it."""
    if name not in points:
        raise ToolError(f"setting 'datapoints' has no '{name}'")
    number, divisor = points[name]
    value = status.get(number)
    return value if value is None or isinstance(value, bool) else value / divisor


def watch(status, points, state_path, now):
    """The alert to send, or "" (see the module docstring). The window and the
    day of the last alert live in `state_path`, between one run and the next."""
    power = reading(status, points, "power")
    target = reading(status, points, "target")
    current = reading(status, points, "current")
    try:
        state = json.loads(state_path.read_text())
    except (OSError, ValueError):
        state = {}
    alert = ""
    if not power or target is None or current is None or target - current < WATCH_GAP:
        state.pop("since", None)
    elif "since" not in state or current >= state["from"] + WATCH_RISE:
        # Heating starts now, or the room warmed: the window starts again.
        state.update({"since": now.isoformat(timespec="minutes"), "from": current})
    else:
        hours = (now - datetime.fromisoformat(state["since"])) / timedelta(hours=1)
        if (hours >= WATCH_HOURS and now.hour in WATCH_DAYTIME
                and state.get("alerted") != now.date().isoformat()):
            state["alerted"] = now.date().isoformat()
            alert = (f"Heating: the thermostat has been calling for heat for {hours:.0f} hours "
                     f"(target {target:g} C) and the room is at {current:g} C, "
                     f"it was {state['from']:g} C. The radiator pressure may be low: "
                     "check the boiler gauge.")
    state_path.write_text(json.dumps(state))
    return alert


def changes(args, points):
    """The datapoints a `set` call writes, validated."""
    wanted = {}
    temperature = args.get("temperature")
    if temperature is not None:
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
            raise ToolError("temperature must be a number")
        if not MIN_TARGET <= temperature <= MAX_TARGET:
            raise ToolError(f"temperature must be between {MIN_TARGET:g} and {MAX_TARGET:g}")
        wanted["target"] = temperature
    power = args.get("power")
    if power is not None:
        if not isinstance(power, bool):
            raise ToolError("power must be true or false")
        wanted["power"] = power
    if not wanted:
        raise ToolError("set needs temperature or power")
    values = {}
    for name, value in wanted.items():
        if name not in points:
            raise ToolError(f"setting 'datapoints' has no '{name}'")
        number, divisor = points[name]
        values[number] = value if isinstance(value, bool) else round(value * divisor)
    return values


def main():
    try:
        args = json.load(sys.stdin)
    except ValueError:
        raise ToolError("arguments are not JSON") from None
    action = args.get("action") if isinstance(args, dict) else None
    if action not in ("status", "set", "watch"):
        raise ToolError("action must be status, set or watch")
    points = parse_datapoints(os.environ.get("TOOL_DATAPOINTS", ""))
    values = changes(args, points) if action == "set" else None
    key = setting("local_key").encode()
    if len(key) != 16:
        raise ToolError("setting 'local_key' must be 16 characters")
    device = Device(setting("address"), setting("device_id"), key)
    try:
        if values:
            device.control(values)
            status, shown = device.settled(values)
        else:
            status, shown = device.status(), True
    except socket.timeout:
        raise ToolError("thermostat did not answer") from None
    except OSError:
        raise ToolError("connection to the thermostat lost") from None
    finally:
        device.sock.close()
    if action == "watch":
        state = Path(os.environ.get("MYAGENT_STATE_DIR", ".")) / "watch.json"
        print(watch(status, points, state, datetime.now()))
        return
    lines = render(status, points)
    if not shown:
        # The status goes out all the same: it says what the device did instead.
        print("\n".join(lines))
        raise ToolError("thermostat does not show the requested values")
    print("\n".join(["OK"] + lines))


if __name__ == "__main__":
    try:
        main()
    except ToolError as error:
        sys.exit(str(error))
