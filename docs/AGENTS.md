# Agents, and the devices they drive

An agent is `model + system prompt + tools`, stored as a JSON file under
`~/myagent/config/agents/` and editable from the UI.

![The bundled agents in the web UI](images/agents.png)

In the list, *live* marks an agent with at least one enabled task, and
*autonomous* one whose hourly self-check is on (see
[Autonomous agents](AUTONOMY.md)); the *Badge legend* below the list explains
every badge.

## The bundled agents

First run seeds nine, each on the model chosen in **Settings**:

| Agent | Does | Needs internet? |
|---|---|---|
| **Master** | the general assistant: works with its own tools (files, the offline library, reminders and recurring jobs, messages) and hands the web, pictures and longer work to the other agents | only for the web |
| **Librarian** | answers from the offline library | no |
| **Illustrator** | draws pictures from a description, edits existing ones in the workspace, cuts the subject of a photo out onto a new background, and shows them in the chat | only if the image model chosen in Settings is remote |
| **Home Automation** | drives IoT devices over their local HTTP APIs: ships **disabled**, enable it after listing your devices | no |
| **System Administrator** | shell and file operations on the machine; converts PDFs, images and audio to text | no |
| **Coder** | writes scripts and programs in the workspace, runs them, and fixes what fails; builds HTML pages and reports for the chat and publishes web pages, following the `html-page` [skill](SKILLS.md) | no |
| **Conversation** | plain chat, no tools | no |
| **MyAgent Manager** | changes MyAgent itself: agents, tools, [add-ons](ADDONS.md), [MCP servers](MCP.md), [checks that alert you](AUTONOMY.md#checks-wake-the-agent-only-when-there-is-something-to-do), its own [code](CONFIGURATION.md#changes-to-the-code-by-an-agent); it loads the instructions of each job as a [skill](SKILLS.md) | no |
| **Web Researcher** | searches and reads web pages | yes |

**Master does the short jobs itself.** What needs a shell or a context of its
own (code to write and run, a command, the current time, a change to MyAgent)
goes to another agent, and so do the web (Web Researcher) and pictures
(Illustrator): with web tools in hand, a 4B looked on the web for files missing
from the workspace. Master is **not delegatable** (`callable: false`): the
entry point, not a target.

All those tools make a long prompt, about 6,500 tokens. On slow hardware switch
on *Activate automatically only when needed* in its Tools tab, under *Advanced*
([`lazy_tools`](TOOLS.md#groupjson-describing-a-group)): a turn then carries
only the categories the model switched on, at the price of one more decision
per turn. A small model picks the wrong category more often than the wrong
tool, which is why the switch ships off.

**MyAgent Manager** is the one agent for every change to MyAgent. Its
instructions (`myagent-agents`, `myagent-tools`, `myagent-automations`,
`myagent-code`, `myagent-integrations`, `myagent-readers`) are skills loaded
when a job needs them, not text carried on every turn; it is delegatable, so
Master can hand it a change. Its safety is not in who may call it but in where
the request comes from: from a messaging channel its tools that change MyAgent
neither appear nor run ([Security](SECURITY.md)), every turn takes a restore
point first, a code change goes in on trial, and a scheduled change is reported
to you.

An installation seeded before these changes keeps its older Master, Agent
Manager and Tool Manager; to get the new Master, delete yours and import the
bundled one from the dimmed card in the agent list.

**Master keeps what its agents told it.** A delegated agent's reply is the only
record of what it found, so the last few stay in front of Master on every
following turn, and `recall_delegation` pulls up the full text of any of them.

**Long work can go to the background.** With *Can delegate in the background*
switched on (inside *Can delegate to other agents*), an agent may hand a long
task to another agent and keep talking. The chat shows the job above the
message box, with a link to watch it and a button to stop it. When it ends, the
result comes back to the same chat as a new answer of the agent that launched
it: the web chat (with a *New result* badge in the history if you moved to
another chat), the Telegram or other connector chat it was launched from, or
the session of an autonomous agent. A job cut short by the tool budget goes on
in a new turn from a note of what is done and what is next, up to five turns.
Off by default; without it every delegation waits for its answer.

**HTML pages** are built by Coder, which has the `html-page` [skill](SKILLS.md)
pinned, because a small model asked for "an HTML page" never looks up
instructions for something so ordinary. Any other agent that can write files
and use `show_file` loads the skill through `activate_tools`. The page is
written as a file in the workspace, then delivered with `show_file`: it appears
in the chat as a card that opens in a sandboxed viewer, and the HTML never
travels through the conversation. Pages are single self-contained files (CSS,
JavaScript and inline SVG embedded, no CDN), so they render offline and can be
copied anywhere as one file. Until 2026-12 this was the job of a separate HTML
Designer agent; installs that already have it keep it.

**Questions about MyAgent itself** ("how do I write a tool?", "what does the
sandbox stop?") are answered from this manual by the `myagent-guide`
[skill](SKILLS.md). Every agent that holds `local_search` and `local_read` can
load it; of the bundled ones that is Librarian. The manual is in English, and
the answer comes in the language of the question.

**Illustrator** draws with `generate_image` and reworks with `edit_image`, two
of the three tools of the `images/` group, once an image model is chosen in
Settings ([how](CONFIGURATION.md#image-generation-optional)). Ask for a picture
and it appears in the chat; ask for a change (another style, another season,
one element replaced) and the agent edits the existing file, keeping the
original. It writes its prompts in English whatever language you use: the image
model is not the one reading the conversation. The third tool,
`remove_background`, needs no image model: ask for "a white background", "cut
the person out" or "put me on the beach picture" and a segmentation network
isolates the subject pixel for pixel, so the face is never redrawn. "Put me on
a tropical beach" is that call with the scene as background: the tool has the
image model draw the empty scene and places the cut-out on it. Only when the
scene should be painted *around* the person does the agent hand the mask to
`edit_image`.

If your install predates an agent listed above, it shows in **Agents** as a
dimmed card; one click on *Import* adds it.

**Don't want to pick an agent yourself?** The chat's agent selector has an
**Auto** entry: every message is first classified (one short LLM call over the
agent directory) and routed to the best-suited agent, with a small "via
*agent*" label at the top of each answer. Follow-ups stick: "try again" or
"more detail" goes back to the agent that just answered. When the classifier
can't decide, the chat's last-used agent answers, and a notice above the answer
says so. Outside Auto the label appears only on the first answer of each agent
after a mid-chat switch. Auto respects the same opt-out as delegation: agents
with *callable* off are never auto-picked, except Master, the natural target
for general questions; nor are agents whose tools all wait on setup, like the
Librarian with an empty library and no folder of its own, which stays out of
Auto and of Master's directory until there is something to search. A tool
declares that setup in `tool.json` ([`needs`](TOOLS.md#tooljson)).

## The home page

![The home page: what runs on its own, one card per agent, and the link that makes a new one](images/home.png)

The home page is where MyAgent is used; everything managed (agents, tasks,
tools, models, channels, settings) sits in the *Configuration* menu at the top
right, next to *Chat*.

It shows a card for every enabled agent with its picture. One click opens the
chat with that agent: the current chat when it is already theirs, a new one
otherwise (the previous goes to the history, and an answer still being written
goes on there: the history marks it *Answering*, then *New result*; open it to
follow the answer or stop it). The agent of the chat in progress
has a *continue chat* badge; inside a chat, a card above the first message says
which agent it is held with, and the gear in its corner opens that agent's form.

Above the cards, the tasks tile is always there: when the next scheduled task
runs and for whom, or *Nothing scheduled*; one click opens the task list. Beside
it, when there are autonomous agents, a tile says how many are on. The *New
Agent* link, at the bottom, opens the form for a new agent.

An agent at work now, in a chat, on a messaging channel, in a background job or
in a scheduled run, has a spinner on its picture; hover it to read what it is
doing. The page checks every few seconds, and nothing moves while every agent
is idle.

The cards come in this order, by name within each group:

1. live agents, marked with a badge;
2. agents that delegate: `call_agent` and someone to call (Master);
3. all the others;
4. agents no other agent may call (*callable* off), which you open on purpose.

## Editing never loses anything

- An agent or tool you changed shows a **modified** badge with a *reset to
  original* button.
- An agent you deleted stays in the list as a dimmed card you can re-import in
  one click.
- Your edits live in `~/myagent/`, outside the install directory, so upgrading
  never overwrites them.

## The agent form

An agent's page is a row of tabs, one question each, like Settings. Each tab
has an address of its own under the agent's (`#/agents/edit/<id>/tools` and so
on), and what only matters for tuning sits in its *Advanced* block:

| Tab | What it holds |
|---|---|
| **General** | name, description, model, reasoning, system prompt; under *Advanced* the id, *Enabled*, the two temperatures and the date in the prompt |
| **Tools** | the tool list, pinned skills, sandbox, the user's device, the working folder; under *Advanced* *Activate only when needed*, the call and round limits, and the tools that change MyAgent itself |
| **Memory** | long-term memory and the share of the chat history |
| **Delegation** | whether it delegates and to whom; under *Advanced* whether others may call it |
| **Messaging** | `notify_user`, the default recipient, who a message reaches |
| **Autonomy** | its tasks, the *Autonomous* switch, *Wake now*, what it may schedule; under *Advanced* the wake limits |
| **Recollections** | what it remembers (below) |

Moving between tabs keeps what you typed: one **Save** writes the whole agent,
from any tab, and a warning about a field in another tab links to it. A new
agent shows *General* only, the picture changed by clicking it; the other tabs
open once it is created, on *Tools*.

What an agent remembers is the last tab, **Recollections**: its topics, and the
text its model reads at every turn. **Forget** on a topic first shows everything
that holds it (archived notes and summaries, conversations, wake log, tasks) and
removes only what you confirm. A conversation can be left, deleted, or cleared
of what the model reads while its transcript stays.

Some grants are managed rather than picked: the three memory tools follow the
single *memory* switch, and `call_agent` (with `recall_delegation`, which reads
what an earlier `call_agent` returned and is useless alone) follows *can
delegate*. That pair is also joined in the server: a file granting `call_agent`
alone gets `recall_delegation` anyway ([the only implied
grant](TOOLS.md#tool-groups-categories)). The autonomy tools stay individually
selectable: an agent without tasks can still be given `manage_tasks`.

Three groups sit in a box of their own out of the tool list, each member with a
sentence saying what granting it really means: **autonomy** (*Autonomy* tab),
**messaging** (`notify_user` with its default recipient, *Messaging* tab, since
an agent in chat sends messages too) and **self management** (`manage_agents`,
`manage_tools`, `manage_code`, `manage_addons`, `manage_mcp`, *Tools* tab, under
*Advanced*). The last box is the one to read twice: an agent that writes agents
can give itself any permission, one that writes tools can run new code on the
machine, and one that changes the code changes the server (checked, on trial
and undoable, but code all the same). All are granted one tool at a time, never
as a whole category, so a tool added to the group later cannot widen an existing
agent.

*Activate automatically only when needed* (Tools, *Advanced*) does not change
what an agent may call, only when its schemas are sent
([how](TOOLS.md#groupjson-describing-a-group)). It pays off on small local
models, where the tool schemas can be half the context window.

*Run its tools in a sandbox* (Tools, under the tool list) confines what the
agent's tools can touch: MyAgent's own data becomes unreadable and writes are
limited to the workspace and the agent's folder. What it covers is in
[SECURITY.md](SECURITY.md#sandboxed-agents).

*Can use the tools of the user's device* (Tools, under the tool list) lets the
agent look at the screen, read the GPS position, take a photo with the camera of
whoever is chatting, and use a satellite's tools (screen, position, shell) from
any chat. The switch only says the agent may: each tool is switched on on the
device that has it
([TOOLS.md](TOOLS.md#tools-that-run-on-the-users-device)). Off by default; a
[device that offers its own tools](#devices-that-offer-their-own-tools) follows
its channel instead, which names the agents that get them.

*Reasoning* (General, under the model) decides whether a thinking model reasons
for this agent: *as the model* keeps the model's own setting, *off* suits a
mechanical job. On the 4B local model a proofreader spent 2,600 tokens thinking
about one garbled sentence before correcting it. The chat's lightbulb, once
touched, still decides for that turn, and an agent's setting is not passed to
the agents it delegates to: each follows its own.

*Pinned skills* (Tools, under the tool list) puts the whole text of the chosen
[skills](SKILLS.md#pinning-a-skill-to-an-agent) into the agent's instructions at
every turn. A red *Skill problem* badge means a pinned skill no longer exists,
is too large to pin, or needs a tool the agent does not hold.

### Today's date

A model does not know what day it is. Asked for "yesterday's report" it answers
from its training calendar, years out of date, without hesitating or saying so;
a scheduled agent here mailed a timesheet for October 2024 instead of September
2026, every number wrong.

*General → Tell the agent today's date* adds one line to the system prompt with
the current date, plus the instruction to resolve "today", "yesterday" or "last
month" against it and to pass tools the absolute date. Leave it off for agents
that never touch dates: it is a handful of tokens on every turn.

*Add the time too* costs more. The date line is identical for a whole day, so
the prompt is reused as it stands; the time changes with every message, and a
changed prompt has to be read again from the start, the slowest part of a reply
on a local model. Turn it on for agents that reason about hours, not the rest.

### Working folder

*General → Working folder* points an agent at one directory. It becomes the
default root of the search tools ([details](TOOLS.md#the-run-contract)):
`local_search` and `local_read` look there when a call passes no `path`, so the
agent stops repeating that path in its prompt, where a small model must copy it
exactly or the result id will not open.

Simplifying such a prompt afterwards, **remove the path and nothing else**.
Measured on a 4B model against a folder of service manuals: deleting the path
alone kept the search working 3 times out of 3, while a broader rewrite of the
same prompt stopped the agent calling any tool and left it answering from its
own memory with an invented source.

The agent also carries what its tools returned earlier in the chat into the
next turn's prompt, so a follow-up ("is there a report too?") is answered from
what it FOUND, not from what it once said. That covers recall, not the
instruction to search again, which is what gets fresh facts. Keep whatever
tells the agent **when** to search: "never invent" describes the answer, not the
procedure, and a small model then handles follow-ups from its own replies,
confidently and eventually contradicting itself. One line is what puts the tool
call back: *"your FIRST action is always local_search, at every message, even
for a follow-up"*.

The scope stops at searching. It does not change where `file_write` writes, nor
the tools' working directory, both on the workspace. A folder that does not
exist is an error, never a silent fall back to the library: an agent pointed at
a drive you unplugged tells you so.

### Writing a description that routes

An agent's `description` is not a label: it is the **routing key**. In Auto mode
a classifier picks the agent from these one-liners alone, and when `master`
delegates it reads the same list. Everything measured on a 4B model against a
real installation:

- **Say what SUBJECT it covers, in the words the user will use.** "Esperto di
  salute" loses "quando era la visita cardiologica?" to the general library
  agent; the actual nouns (*referti, esami, analisi, ricette, prenotazioni,
  date delle visite*) win it. 5/7 → 7/7.
- **Say whose material it is** when that is the distinction. Between an agent
  holding the user's medical records and one holding an encyclopedia, the
  separating word is *PERSONALI*, not *mediche*.
- **A negative half is often the load-bearing one.** "Non conoscenza medica
  generale" stops a health-records agent from being handed "che cos'è
  l'ipertensione?", the same way `master`'s prompt says coder is "not
  'sysadmin', which is for one-shot commands".
- **Do not write instructions to the router.** A description saying "you MUST
  use this agent for…" is a megaphone: the bundled `librarian` carried 553
  characters of it against 63 for a user's own agent, and won questions that
  were not its own. Routing rules belong in `master`'s prompt.
- **The id does not do this work.** Renaming an agent to smuggle in a keyword
  changes nothing measurable: the classifier reads the description.
- **After cloning, rewrite the description first.** A clone inherits it
  verbatim, so two agents describe the same subject and the router picks
  between them by coin-flip.

### Cloning

Every agent card has a **Clone** button. It opens the form filled in from that
agent, id and name blank, so you review the copy before it exists and name it
yourself. Long-term memory, scheduled tasks and autonomous state are keyed by
agent id and stay with the original, so the clone starts with no task and is
not live until you give it one.

## Local devices & home automation

Agents reach the devices on your LAN through the `http_request` tool, which
speaks the local HTTP APIs home-automation gear already exposes: Home
Assistant, Shelly, Tasmota, ESPHome, Philips Hue, ESP32 sketches, a Raspberry
Pi you wrote yourself. It all happens inside your network: no vendor cloud, no
internet.

The bundled **Home Automation** agent is a template, and ships disabled so that
neither Auto nor Master sends requests to example devices. Open **Agents → Home
Automation**, list your devices in the *My devices* section of its system
prompt, one line each with the exact URL, then switch it on:

```text
- Living room light (Shelly): ON -> GET http://192.168.1.50/relay/0?turn=on
- Living room light (Shelly): OFF -> GET http://192.168.1.50/relay/0?turn=off
- Home Assistant: POST http://192.168.1.10:8123/api/services/light/turn_on
  header {"Authorization": "Bearer TOKEN"}  body {"entity_id": "light.kitchen"}
- Kitchen temperature: GET http://192.168.1.62/sensor/temp
```

### Finding what to integrate

`network_scan` looks at the local network and at the machine MyAgent runs on,
and says what MyAgent could do with what it finds.

```text
OK: 192.168.1.0/24, this machine, 3 hosts and 2 devices with something to integrate (14 others skipped)
192.168.1.3 — tuya (6668) -> addon tuya-thermostat
192.168.1.10 homeassistant.local — home-assistant (8123) -> home-automation: needs a token, http://192.168.1.10:8123
127.0.0.1 this machine — llama.cpp (8080) -> models: http://127.0.0.1:8080
this machine — camera "USB Camera" (/dev/video0) -> satellite: photos for the agents
this machine — printer "Office_Laser" -> tool: print with lp -d Office_Laser
```

- **What it looks at.** Without arguments, this machine's networks (the default
  route's first, at most 1024 addresses, a wider one narrowed to the /24 around
  this machine) and its own services. `subnet` scans one network, `host` looks
  closely at one address (every open port up to 1024, with the HTTP server and
  page title). It only makes TCP connections to the ports of its table and reads
  the neighbour table and mDNS (`avahi-browse`, Linux only, if installed).
- **Guards.** Private IPv4 addresses only (RFC 1918, loopback, link-local,
  100.64.0.0/10 for ZeroTier and Tailscale), at most a /22 per call. A network
  it left out is named in a `NOT scanned:` line. MyAgent's own port is skipped.
- **What it recognises.** The generic table is `signatures.json` next to the
  tool: model servers (Ollama, llama.cpp), Home Assistant, Shelly, Tasmota,
  MQTT, Modbus, RTSP cameras, databases (Postgres, MySQL, MongoDB, Redis,
  InfluxDB), network shares (SMB, NFS, Synology). An add-on adds its own device
  with `detect` ([ADDONS.md](ADDONS.md#publishing)). Hosts with nothing
  recognised are only counted.
- **Devices of this machine.** Without arguments, also what is plugged into it
  (Linux): cameras that give a picture (USB webcams, and loopback relays such
  as the one of a laptop camera behind Intel IPU6), USB microphones, USB serial
  adapters (from `/dev/serial/by-id`, saying whether MyAgent's user may open
  them) and the CUPS print queues (`lpstat`, macOS too). Cameras and
  microphones are proposed for a [satellite](../satellite/README.md) on the same
  machine, which gives the agents photos and voice. It reads `/sys`, `/proc`
  and `/dev` and opens no device, so no camera light comes on. A built-in
  microphone is not listed: sound chips report capture streams even with
  nothing behind them.
- **New devices.** The hosts seen are remembered per network, and one earlier
  scans did not see is marked `NEW`. With `new_only` the tool prints only the
  new hosts, and nothing when there are none, so a task can use it as a
  [check](AUTONOMY.md) without waking a model on the days nothing changes.

Master has it in a new installation; anywhere else, give it to an agent or lend
it from the **+** of the message box.

From the list to the setup: type `/init` in a chat (or `/init 192.168.1.0/24`).
The [recipe](SKILLS.md#shipped-skills) runs the scan, shows a numbered list and
asks what to set up, changing nothing until you answer. Then it hands the work
to MyAgent Manager, which installs the add-on, adds the MCP server, puts the
device in Home Automation's list or schedules the check for new devices.
Passwords and tokens are never asked in the chat: you enter them in the form of
the tool, model or MCP server.

Keep the lines literal, the exact URL and header, because the model copies
them; your devices are already described in their own docs or your notes, and a
registry would be one more schema to migrate.

For protocols beyond HTTP (MQTT, Zigbee, serial, GPIO) write a tool: a folder
with a `tool.json` and a `run` script that shells out to `mosquitto_pub`, a
Python library, or whatever your hardware speaks. See [TOOLS.md](TOOLS.md).

## Devices that offer their own tools

The list above suits a device you can only call. When you write the device's
software, let it describe its own tools instead: MyAgent offers them as they
are, a new tool on the device reaches the agents without touching MyAgent, and
nothing is copied into a prompt. A bedside pulse oximeter, say, offers
`read_vitals` and `read_night`, and an agent answers "how was my oxygen last
night?" from the device itself.

MyAgent calls the device with plain HTTP and JSON, so any language will do, a
microcontroller included:

| Request | Answer |
|---|---|
| `GET /tools` | `{"tools": [...]}`, each with `name`, `description` and `parameters` (JSON Schema), as in a [`tool.json`](TOOLS.md#tooljson). Optional: `"returns": "image"`, and `"attended": true` for a tool that only a turn somebody watches may get (no scheduled task, no autonomous wake) |
| `POST /tool` with `{"name", "arguments"}` | `{"result": "text"}` or `{"error": "text"}`; a tool declared with `"returns": "image"` answers `{"image": "data:image/png;base64,..."}` |
| `GET /health` | `{"name": "..."}`, for the test button of the channel form |

Every request carries `Authorization: Bearer <key>`: refuse the others.

A complete device in Python, standard library only. Replace the two functions
with real readings:

```python
#!/usr/bin/env python3
"""A bedside monitor that offers its readings to MyAgent's agents."""
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = os.environ["DEVICE_KEY"]  # the same key goes into the channel in MyAgent

TOOLS = [
    {"name": "read_vitals",
     "description": "Current heart rate and blood oxygen (SpO2).",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "read_night",
     "description": "Lowest SpO2 and highest heart rate of the last N hours.",
     "parameters": {"type": "object",
                    "properties": {"hours": {"type": "integer", "description": "1 to 24"}},
                    "required": ["hours"]}},
]


def read_vitals(args):  # read the sensor here
    return {"result": "OK heart rate 72 bpm, SpO2 97%"}


def read_night(args):
    hours = int(args.get("hours", 8))
    if not 1 <= hours <= 24:
        return {"error": "hours must be 1 to 24"}
    return {"result": f"OK last {hours} h: SpO2 min 91%, heart rate max 88 bpm"}


RUN = {"read_vitals": read_vitals, "read_night": read_night}


class Device(BaseHTTPRequestHandler):
    def answer(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        sent = self.headers.get("Authorization", "").encode()
        if hmac.compare_digest(sent, f"Bearer {KEY}".encode()):
            return True
        self.answer(401, {"detail": "wrong key"})

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/tools":
            self.answer(200, {"tools": TOOLS})
        elif self.path == "/health":
            self.answer(200, {"name": "Bedside monitor"})
        else:
            self.answer(404, {"detail": "not found"})

    def do_POST(self):
        if not self.allowed():
            return
        if self.path != "/tool":
            return self.answer(404, {"detail": "not found"})
        call = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        run = RUN.get(call.get("name"))
        self.answer(200, run(call.get("arguments") or {}) if run else {"error": "no such tool"})


ThreadingHTTPServer(("0.0.0.0", 8765), Device).serve_forever()
```

```bash
openssl rand -hex 24 > device.key
DEVICE_KEY=$(cat device.key) python3 device.py
```

Then in MyAgent, with the [connectors plugin](../connectors/README.md)
installed:

**Channels → New channel**, type *Device*: an id such as `monitor`, *Device
URL* `http://<device>:8765`, *Shared key* the content of `device.key`. The Test
button calls `/health`. Under *Agents that can use its tools*, tick the agents
that may read the device: they get its tools in every chat and task, and no
other agent does.

The model sees `monitor_read_vitals` and `monitor_read_night`, described as
`On <channel name>: ...`. The channel id comes first so the model knows which
device it asks, and two devices never clash.

What to know:

- **Health data is personal.** A reading reaches the agent's model: with a
  local model it stays on your machines, with a cloud model every reading the
  agent asks for goes to that provider. Give these tools to agents on a local
  model.
- **The key travels in clear** over plain HTTP: keep the device on your LAN or
  a VPN.
- **Limits.** The list is asked at most once a minute and gets 3 seconds: a
  device that does not answer offers nothing until the next try. A call gets
  75 seconds and a text result is cut at 4,000 characters. Tool names use
  lowercase letters, digits and `_`.
- **A Device channel only offers tools**: nothing writes in, and `notify_user`
  cannot write to it. A device that should also speak is a
  [satellite](../satellite/README.md), whose tools go to the agents with *Can
  use the tools of the user's device*.
- **Granted tool by tool** instead of device by device, and usable by other
  hosts: make the device an [MCP server](MCP.md) over HTTP, at the cost of an MCP
  library on it.

To be warned when a value goes out of range without a model reading every
measurement, use a scheduled task with a
[check](AUTONOMY.md#checks-wake-the-agent-only-when-there-is-something-to-do).
A check runs one of the agent's folder tools, not a device tool: write a small
[tool](TOOLS.md) that asks the device and prints only what is out of range.

### A computer's desktop, over VNC

The *Desktop (VNC)* channel gives agents the screen, mouse and keyboard of a
computer on your network. The computer runs only a VNC server; MyAgent is the
client, so any system will do.

| Computer | VNC server |
|---|---|
| KDE Plasma (Wayland) | `krfb` |
| Any X11 desktop | `x11vnc` |
| Sway, Hyprland, Raspberry Pi OS | `wayvnc` |
| macOS | Screen Sharing, with *VNC viewers may control screen with password* |
| Windows | TightVNC, UltraVNC or TigerVNC |

**Channels → New channel**, type *Desktop (VNC)*: an id such as `office`, the
address `vnc://<computer>:5900`, the VNC password, and under *Agents that can
use its tools* who may use it. The Test button logs in and shows the server's
own name.

The model gets one tool, `office_desktop`. It looks at the screen, clicks,
double-clicks, right-clicks, scrolls, drags, types text or presses keys such as
`ctrl+s`; every call answers with a picture of the whole screen once it has
stopped changing, with a red ring where a click or a scroll landed. The picture
is a square of 1,000 by 1,000 pixels, the screen stretched to fill it. Pixels
are also thousandths: small vision models point in thousandths whatever they
are told, larger ones in pixels, and on a 1,280 by 720 picture a cloud model
mixed the two, clicking far above what it meant every few clicks; on the square
both read the same. A faint grid, a line every 100 pixels numbered along the
top and left edges, lets the model read x and y instead of guessing. After a
click the pointer steps aside and back before each picture, and the VNC server
sends a fresh one.

The tool compares each picture with the one before (for a turn's first action,
with the screen just before it), and an action that changed nothing says so
before the picture. Typing that shows nowhere is answered `NOT typed`, with how
to choose the field (`ctrl+l` for the browser's address bar). When a click
moves the page under it, the ring follows what was clicked, marking the element
the model meant and not the next link.

A 10-pixel label on a 1080p screen is hard to hit, so a look at a point answers
with a closer picture: a quarter of the last one around the point, stretched
the same way, whose pixels the next x, y are; any other action shows the whole
screen again. Clicking 20 small words of a web page, a small local model hit
none on the whole screen and 9 of 12 in the closer picture; two cloud models
went from about 40 % to over 80 %.

Small models point poorly at small things, so the model can name what to click
instead: with `tesseract` on the MyAgent host, `target` takes the text on a
button, menu entry or link, and the tool finds it on the screen and clicks its
middle, looking only in what the picture shows. Text found more than once comes
back as an error listing where each one is, to pick by x, y; text not found
comes back with the text most like it and where it is. Given together, x, y
pick the nearer of several and stand in for text that is not on the screen.
Without tesseract the argument is not offered. `type` with `target` or x, y
clicks there first, so the model fills a field in one call.

A drag starts where a click would, at `target` or x, y, and ends at `drop`: a
point `x,y` or, with tesseract, text on the screen. The tool presses the button,
moves in steps with it held, moves a little on the spot so the place it drops on
notices, and lets go. That moves a window by its title bar, a slider, a file onto
a folder (a file manager then asks whether to move or copy) and an item a web
page lets you drag.

What to know:

- **Only agents on a model that sees images get it.**
- **Only while somebody is watching.** A chat, a messaging channel and a
  satellite get the tool; a scheduled task, an autonomous wake and the agents
  and jobs they start do not.
- **It is your session.** The agent moves your mouse and types into the window
  that has focus: touch the computer during a turn and you get in each other's
  way. It does whatever the model decides, and a model that misreads the screen
  clicks the wrong thing, or drags a file to the wrong folder. Choose a model
  that reads screens well for agents that get this tool.
- **Every look, click and key is a tool call.** Updating packages through
  Discover took a cloud model six; a small model takes more. Raise
  *Max tool calls* on the agents that get this tool: the default of 5 ends the
  turn halfway.
- **A password prompt holds it, when there is one.** The agent does not know
  your passwords. What your session may do without a password, the agent may
  do too.
- **A screen in power saving is black** to any capture. When the picture is
  black, the tool moves the pointer to the middle of the screen and looks again
  3 seconds later.
- **VNC encrypts nothing** and reads only the first 8 characters of the
  password. Keep the computer on your LAN or a VPN, and let a firewall open the
  port to the MyAgent host only.
- **The picture goes to the agent's model.** With a cloud model, whatever is on
  the screen goes to that provider.
- **With krfb, don't watch through a second VNC viewer while the agent types.**
  Sending the screen to the viewer keeps krfb busy, and keys then reach the
  desktop late or out of order: in a browser's address bar a letter went
  missing in up to half the lines. Without a second viewer, no key out of 2,660
  went missing, over a VPN too.
- **KDE Plasma under Wayland** asks the person at the computer to allow remote
  control every time krfb starts. For a computer nobody sits at, allow it once
  for good, from the desktop session:
  `flatpak permission-set kde-authorized remote-desktop org.kde.krfb yes`.
  Then start krfb at login with an autostart entry named `org.kde.krfb.desktop`
  that runs `krfb --nodialog` (the name is how the permission recognises it),
  and turn on *Unattended access* with its password in krfb's settings. On a
  computer that logs in by itself, also tick *Do not store passwords using KDE
  wallet*: a wallet left locked would hide the password from krfb.

## Writing your own agents

Create one from **Agents → New**, or let the AI do it: the **MyAgent Manager**
creates and updates agents (through `manage_agents`) and writes and tests their
tools (through `manage_tools`).

A good agent is narrow. Every tool description ends up in the model's prompt,
so an agent with thirty tools spends its context explaining itself instead of
working.
