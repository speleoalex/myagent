# Tuya thermostat on the local network

A tool that lets an agent read a Tuya (Smart Life) thermostat and set it:
target temperature, heating on or off. It talks to the device itself over the
LAN, so it works with the internet down and nothing goes through Tuya's cloud.

An [add-on](../../docs/ADDONS.md): kept in `contrib/` because it depends on a
device you may not have, and installed on request.

## Requirements

- The MyAgent host on the same network as the thermostat.
- A thermostat that speaks Tuya protocol **3.3**. Versions 3.4 and 3.5, and the
  3.3 devices that need the "device22" query, are not supported: the tool says
  so instead of failing obscurely.

The Python package `cryptography` is installed with the add-on, into the
server's virtualenv.

## Install

Open **Tools → Add-ons**, show the catalog and install *Tuya thermostat*. From
a terminal, for a per-user install and a checkout in `~/src/myagent`:

```bash
cd ~/myagent/bin/server && .venv/bin/python -m app.addons install --path ~/src/myagent/contrib/tuya-thermostat
```

No restart. Then open **Tools → Thermostat → Settings** and fill in:

| Setting | Value |
| --- | --- |
| Thermostat address | its IP address. Reserve it on the router, or it will change. |
| Device ID | shown in the Smart Life app under the device's *Device information* |
| Local key | see below |
| Datapoints | see below. Leave empty at first. |

Finally add the tool to the agents that may use it.

## The local key

Every message to the device is encrypted with a 16 character key that only
Tuya's cloud will tell you. You read it once; it changes only if the thermostat
is paired with the app again.

### With the app's QR code

`fetch_key.py` logs in the way Home Assistant does: you scan a QR code with the
app and the script reads the key. No developer account, and being a member of
the home is enough. It runs on any computer, not necessarily the MyAgent host.

```bash
python3 -m venv ~/.local/share/tuya-fetch-key
~/.local/share/tuya-fetch-key/bin/pip install tuya-device-sharing-sdk cryptography qrcode
~/.local/share/tuya-fetch-key/bin/python contrib/tuya-thermostat/fetch_key.py USER_CODE
```

`USER_CODE` is in the app under *Me → Settings → Account and Security → User
Code*. The command above lists the devices of the account; with a device ID as
second argument it prints that device's datapoints and its local key. To store
the key in the tool's settings without showing it, set `MYAGENT_URL` (and
`MYAGENT_API_KEY` if the server has one) before the command.

The login uses Home Assistant's client identifier, the only one Tuya issues for
it.

### With a developer account

1. Sign up at <https://platform.tuya.com> and create a cloud project
   (*Cloud → Development*), choosing the data center of your app account
   (Central Europe for European accounts).
2. In the project open *Devices → Link App Account* and scan the QR code with
   the Smart Life app. The thermostat appears in the device list.
3. In *Cloud → API Explorer* run *Device Management → Query Device Details*
   with the device ID. The answer contains `local_key`.

The names of the menus change from time to time; the request behind step 3 is
`GET /v1.0/devices/{device_id}`.

## Datapoints

A Tuya device exposes numbered datapoints and each model numbers them its own
way. With *Datapoints* empty, the status lists them raw:

```text
OK
dp 1: true
dp 2: 210
dp 3: 195
dp 4: "manual"
```

Change the temperature on the thermostat and read again to see which is which,
then describe them as `name=number`, or `name=number/divisor` when the device
stores a scaled integer (210 for 21.0 degrees is `/10`):

```text
power=1 target=2/10 current=3/10 mode=4
```

`power`, `target` and `current` are the names the tool acts on. Any other name
is only shown in the status.

## Low radiator pressure alert

The thermostat cannot read the pressure of the heating system, but it sees the
usual symptom: the heating has been calling for heat for hours and the house
does not get warmer. `action=watch` looks for exactly that. It prints nothing,
or an alert when the room has stayed at least 1.5 degrees below the target for
3 hours with the heating on, without rising 0.3 degrees. At most one alert a
day, and only between 07:00 and 23:00. It remembers the window between runs
in the tool's state folder (`watch.json`).

It is meant as the check of a scheduled task, which runs it with no model and
wakes nobody while it prints nothing (see *Checks* in
[AUTONOMY.md](../../docs/AUTONOMY.md)). On the **Tasks** page add a task for an
agent that holds the tool, every 25 minutes, and under *Advanced* choose the
check *Thermostat*, arguments `{"action": "watch"}`. Leave *What it should do*
empty to receive the alert as it is, through the agent's notification target;
write an order instead ("tell me in Italian, and suggest what to check") to
have the agent woken with it.

The same symptom has other causes: radiator valves closed, air in the
circuit, the boiler locked out, a window open. The alert says what was seen,
not why.

## Try it by hand

```bash
echo '{"action":"status"}' | MYAGENT_APP_DIR=~/myagent/bin/server \
  TOOL_ADDRESS=192.168.0.3 TOOL_DEVICE_ID=... TOOL_LOCAL_KEY=... \
  ~/myagent/tools/thermostat/run
```
