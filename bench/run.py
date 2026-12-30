#!/usr/bin/env python3
"""The 4B benchmark: 24 cases, three harnesses, deterministic oracles.

Same conditions for every harness: one GGUF and one llama-server (32k window),
thinking on, the same task text and the same starting files. What differs is
the harness, which is the thing under test. The sampling is pinned at the
server (see SERVER_SAMPLING), because a harness that sends no value would
otherwise get llama-server's defaults, different for each.

Before any run, `--validate` proves every oracle: a reference solution applied
by hand must pass, the initial state must not, and a synthetic transcript must
pass or fail where it should.

Run:
    bench/run.py --validate
    bench/run.py --harness myagent --runs 3
    bench/run.py --harness openclaw,openjarvis --cases create_file --runs 1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent          # bench/ sits at the repository root
SERVER = ROOT / "server"
PYTHON = SERVER / ".venv" / "bin" / "python"
#: The harness checkouts, OUTSIDE the repo: a confined run hides /home, so the
#: only things bound back are the harness and the Node runtime it needs.
HARNESSES = Path(os.environ.get("BENCH_HARNESSES") or (Path.home() / "bench-4b-harnesses"))

#: The conditions of the benchmark. Change them here only, and record them in
#: the report: they are the comparison's whole validity.
MODEL = {
    "id": "qwen35",
    "name": "Qwen3.5-4B (llama.cpp router)",
    "provider": "llamacpp",
    "model": "qwen3.5-4b",
    "base_url": "http://127.0.0.1:8080",
    "context_window": 32768,
    "reasoning": True,
    "options": {"repeat_penalty": 1.15, "repeat_last_n": 320},
}
SETTINGS = {"default_model_id": "qwen35", "check_updates": False,
            "llamacpp_base_url": "http://localhost:8080"}

#: The sampling is pinned at the SERVER, not in each harness: a harness sends
#: only what its config sets, and a request that omits a value gets llama-server's
#: defaults — temperature 0.80, repeat_penalty 1.00, repeat_last_n 64 — which
#: differ from one harness to the next. The command that starts the server with
#: these is in README.md; the tuple is here so the report can name it.
SERVER_SAMPLING = ("--temp 0", "--repeat-penalty 1.15", "--repeat-last-n 320")

#: The common subset: every harness compared can read, write, list and run.
TOOLS = ["file_read", "file_write", "list_dir", "shell_exec"]
AGENT = {
    "id": "bench",
    "name": "Bench",
    "description": "Benchmark agent",
    "model_id": "",
    "system_prompt": (
        "You are an agent with four tools: file_read, file_write, list_dir "
        "and shell_exec. They work in the workspace, where relative paths "
        "land. Use them when the task needs them, then answer briefly. Reply "
        "in the same language the user wrote in."),
    "tools": TOOLS,
    "callable_agents": [],
    "max_iterations": 12,
    "max_tool_calls": 8,
    "temperature": 0.0,
    "response_temperature": 0.0,
    "reasoning": True,
    "enabled": True,
}
#: T4's extra tools, in the fixed order the report names. The first six are
#: the ones the Master reaches for when it is lost, so the 8- and 16-schema
#: arms already answer T2 and T9; the rest follow in the catalogue's order.
#: Left out: the three picture tools (they need a service the sandbox does not
#: have) and the three that change the installation itself (manage_code,
#: manage_addons, manage_mcp), which measure something other than choosing a
#: tool.
EXTRA_TOOLS = [
    "file_edit",
    "file_search",
    "local_search",
    "network_scan",
    "recall_conversation",
    "memory_read",
    "autonomy_control",
    "manage_tasks",
    "call_agent",
    "file_append",
    "file_move",
    "make_chart",
    "make_dir",
    "show_file",
    "write_pdf",
    "http_request",
    "local_read",
    "memory_note",
    "memory_search",
    "notify_user",
    "recall_delegation",
    "manage_agents",
    "manage_tools",
    "browser",
    "browse_web",
    "web_research",
    "web_screenshot",
    "web_search",
]
#: The prompt of every T4 arm: one text for all. Today's prompt lists "four
#: tools", so the base has to be redone; the arm's point is the number of
#: schemas, not the names written in the prompt.
NEUTRAL_PROMPT = (
    "You are an agent with tools. They work in the workspace, where relative "
    "paths land. Use them when the task needs them, then answer briefly. Reply "
    "in the same language the user wrote in.")
#: What the report says about the arm (T4), empty on every other run.
ARM = ""

#: One budget per run, the same for an HTTP turn and a CLI one.
RUN_BUDGET_S = 420
CHAT_TIMEOUT_S = RUN_BUDGET_S
CLI_TIMEOUT_S = RUN_BUDGET_S

#: The pass-through in front of llama-server. Every harness talks to this, so
#: the prompt and completion sizes come from the server, the same way for all
#: three (proxy.py explains why the buffering is worth it).
BASE_URL = MODEL["base_url"]
PROXY_PORT = 0
#: Where this run writes (report, raw turns, context log, server logs). One
#: directory per run, so two runs cannot overwrite each other's evidence:
#: the proxy truncates its log at start, and a shared folder would throw away
#: the other run's requests. `--out` changes it.
OUT_DIR = HERE / "results"


def context_log() -> Path:
    return OUT_DIR / "context.jsonl"


def calls_log() -> Path:
    return OUT_DIR / "calls.jsonl"


def _context_lines(path: Path | None = None) -> list[dict]:
    path = path or context_log()
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def start_proxy(upstream: str = "127.0.0.1:8080") -> subprocess.Popen:
    """A recording pass-through; returns its process. Every config points at
    it, so a request that misses it is a request that did not happen."""
    global BASE_URL, PROXY_PORT
    PROXY_PORT = _free_port()
    BASE_URL = f"http://127.0.0.1:{PROXY_PORT}"
    log = context_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("")
    calls_log().write_text("")
    proc = subprocess.Popen(
        [str(PYTHON), str(HERE / "proxy.py"), "--port", str(PROXY_PORT),
         "--upstream", upstream, "--log", str(log), "--calls", str(calls_log())],
        cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", PROXY_PORT), timeout=0.3):
                return proc
        except OSError:
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError("the recording proxy did not start")


# ------------------------------------------------------------- the instances
def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _api(port: int, method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=CHAT_TIMEOUT_S) as resp:
        return json.load(resp)


#: Which MyAgent agent answers. ``bench`` is the minimal one written below;
#: ``coder`` and ``master`` are the agents an installation ships, taken from the
#: seeded config, so the same cases can be run on what people actually use.
AGENT_ID = "bench"


def seed_home(home: Path) -> None:
    """A config of its own: the app's seeds, one pinned model, the agent.
    HOME is fake as well, because a prompt names ~/myagent/workspace."""
    config = home / "config"
    shutil.copytree(SERVER / "config", config)
    models = config / "models"
    for old in models.glob("*.json"):
        old.unlink()
    (models / "qwen35.json").write_text(
        json.dumps({**MODEL, "base_url": BASE_URL}, indent=2) + "\n")
    (config / "settings.json").write_text(json.dumps(SETTINGS, indent=2) + "\n")
    os.chmod(config / "settings.json", 0o600)
    if AGENT_ID == "bench":
        (config / "agents" / "bench.json").write_text(
            json.dumps(AGENT, indent=2) + "\n")
    elif not (config / "agents" / f"{AGENT_ID}.json").is_file():
        raise SystemExit(f"no agent {AGENT_ID!r} in the seeded config")
    (home / "home").mkdir()


#: The system a harness needs to start, read-only. The /bin and /lib
#: directories are symlinks into /usr on a merged-/usr system, copied as such.
SYSTEM_DIRS = ("/usr", "/etc", "/sys")
SYSTEM_LINKS = ("/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def _confine(cmd: list[str], *, chdir: Path | None = None,
             bind: list[tuple[Path, bool]] = (),
             hide: list[Path] = ()) -> list[str]:
    """``cmd`` inside bubblewrap: the system read-only, everything else of the
    machine absent, and only what the run needs bound back.

    One boundary for all three harnesses. Without it OpenJarvis answered
    `missing_file` from a file in the user's Documents (2026-12-25): a harness
    with a shell reads the machine it runs on, and a benchmark that lets it is
    measuring the wrong thing on someone else's files. Hiding a list of places
    was not enough: on 2026-12-27 its `find /` walked /tmp, the desktop's
    document portal under /run/user and the network shares mounted at the
    root. So nothing is shown unless it is named here, and the process tree
    is its own, so `ps` cannot read other command lines either. The network
    stays shared: the harnesses reach the model through it.
    """
    args = ["bwrap", "--unshare-pid", "--die-with-parent",
            "--proc", "/proc", "--dev", "/dev"]
    for path in SYSTEM_DIRS:
        args += ["--ro-bind", path, path]
    for path in SYSTEM_LINKS:
        if Path(path).is_symlink():
            args += ["--symlink", os.readlink(path), path]
        elif Path(path).is_dir():
            args += ["--ro-bind", path, path]
    args += ["--tmpfs", "/tmp", "--tmpfs", "/var", "--dir", "/var/tmp",
             "--symlink", "../run", "/var/run", "--tmpfs", "/run",
             "--tmpfs", "/home", "--dir", str(Path.home())]
    # /etc/resolv.conf points here on systemd-resolved hosts.
    if Path("/run/systemd/resolve").is_dir():
        args += ["--ro-bind", "/run/systemd/resolve", "/run/systemd/resolve"]
    for path, writable in bind:
        args += ["--bind" if writable else "--ro-bind", str(path), str(path)]
    for path in hide:
        if path.exists():
            args += ["--tmpfs", str(path)]
    if chdir is not None:
        args += ["--chdir", str(chdir)]
    return args + cmd


def _clean_env(home: Path, **extra: str) -> dict:
    """A harness's environment: the locale, a system PATH, the fake HOME and
    what the harness is given. Nothing else of the runner's: it carries the
    ssh agent's socket, the desktop bus and session tokens, and a model with
    a shell can print its environment."""
    env = {key: value for key, value in os.environ.items()
           if key in ("LANG", "LANGUAGE", "TZ", "TERM") or key.startswith("LC_")}
    return {**env, "PATH": SYSTEM_PATH, "HOME": str(home / "home"), **extra}


def _node_bin() -> str:
    """The newest Node 24 under nvm: OpenClaw needs >=24.16, the system one is
    18. Found, not hardcoded, and only for the harness that needs it."""
    versions = sorted(Path.home().glob(".nvm/versions/node/v24.*/bin"), reverse=True)
    return str(versions[0]) if versions else ""


# ------------------------------------------------------------------ harnesses
class Harness:
    name = "?"
    label = "?"

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def run(self, message: str, space: Path) -> dict:
        """One turn: {answer, tool_calls, iterations, seconds, context, error}."""
        raise NotImplementedError


class MyAgent(Harness):
    name = "myagent"
    label = "MyAgent (API)"

    def __init__(self, home: Path):
        self.home = home
        self.port = _free_port()
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        env = _clean_env(self.home, MYAGENT_HOME=str(self.home),
                         MYAGENT_PORT=str(self.port), PYTHONPATH=str(SERVER),
                         PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
        log = open(OUT_DIR / "server-myagent.log", "w")
        # The whole server inside the same boundary as the two CLIs: its tools
        # are subprocesses of it, so they cannot see the user's home either.
        # Its instance is the run's folder, which it writes.
        args = _confine([str(PYTHON), "main.py"], chdir=SERVER,
                        bind=[(ROOT, False), (self.home, True)],
                        hide=[ROOT / "bench"])
        self.proc = subprocess.Popen(args, cwd=SERVER, env=env,
                                     stdout=log, stderr=subprocess.STDOUT)
        deadline = time.time() + 60
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("MyAgent exited, see "
                                   f"{OUT_DIR / 'server-myagent.log'}")
            try:
                if _api(self.port, "GET", "/api/system/health").get("status") == "ok":
                    return
            except (urllib.error.URLError, ConnectionError):
                pass
            time.sleep(0.3)
        raise RuntimeError("MyAgent did not answer")

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def run(self, message: str, space: Path) -> dict:
        started = time.monotonic()
        try:
            _api(self.port, "POST", "/api/sessions/new", {"agent_id": AGENT_ID})
            reply = _api(self.port, "POST", "/api/chat",
                         {"agent_id": AGENT_ID, "message": message,
                          "reasoning": True})
            return {"answer": reply.get("reply") or "",
                    "tool_calls": len(reply.get("tool_results") or []),
                    "calls": reply.get("tool_results") or [],
                    "iterations": reply.get("iterations") or 0,
                    "context": reply.get("context") or {},
                    "seconds": round(time.monotonic() - started, 1), "error": ""}
        except subprocess.TimeoutExpired:
            return {"answer": "", "tool_calls": 0, "iterations": 0, "context": {},
                    "seconds": round(time.monotonic() - started, 1),
                    "error": f"timeout after {CLI_TIMEOUT_S}s"}
        except Exception as e:
            return {"answer": "", "tool_calls": 0, "iterations": 0, "context": {},
                    "seconds": round(time.monotonic() - started, 1),
                    "error": f"{type(e).__name__}: {e}"}


class CliHarness(Harness):
    """A harness driven by its own one-shot CLI, in the case's workspace.

    It keeps its config and state in ``state`` and its temporary files in
    ``tmp``, both under the run's folder, and sees nothing else of that
    folder: not MyAgent's instance, not the other CLI's state."""

    def __init__(self, home: Path):
        self.home = home
        self.state = home / f".{self.name}"
        self.tmp = home / f".tmp-{self.name}"
        for path in (home / "home", self.state, self.tmp):
            path.mkdir(exist_ok=True)

    def _env(self, home: Path) -> dict:
        return _clean_env(home, PATH=f"{_node_bin()}:{SYSTEM_PATH}",
                          TMPDIR=str(self.tmp))

    def _confined(self, cmd: list[str], space: Path) -> list[str]:
        # uv's interpreters only, which OpenJarvis's venv points to: not the
        # tools the user installed with uv beside them.
        return _confine(cmd, chdir=space, bind=[
            (HARNESSES, True), (Path.home() / ".nvm", False),
            (Path.home() / ".local" / "share" / "uv" / "python", False),
            (space, True), (self.home / "home", True),
            (self.state, True), (self.tmp, True)])

    def _parse(self, text: str) -> dict | None:
        text = (text or "").strip()
        for candidate in [text, *(text.splitlines()[::-1])]:
            try:
                got = json.loads(candidate)
            except ValueError:
                continue
            if isinstance(got, dict):
                return got
        return None


class OpenClaw(CliHarness):
    name = "openclaw"
    label = "OpenClaw (agent exec)"

    def __init__(self, home: Path):
        super().__init__(home)
        # The checkout's build, not the npm release: `openclaw/small` (the 4B
        # profile) is in main and not yet in the published package.
        self.bin = HARNESSES / "openclaw" / "openclaw.mjs"
        self.node = str(Path(_node_bin()) / "node")
        # Written here, not kept in the repo: the base URL is the recording
        # proxy's, and it changes with every run.
        self.config = self.state / "openclaw.json"
        self.config.write_text(json.dumps({
            "agents": {"defaults": {
                "model": {"primary": f"local/{MODEL['model']}"},
                "modelProfile": "openclaw/small"}},
            "models": {"mode": "merge", "providers": {"local": {
                "baseUrl": f"{BASE_URL}/v1", "apiKey": "sk-local",
                "api": "openai-completions", "timeoutSeconds": 600,
                "models": [{"id": MODEL["model"], "name": "Qwen3.5 4B",
                            "reasoning": True, "input": ["text"],
                            "cost": {"input": 0, "output": 0,
                                     "cacheRead": 0, "cacheWrite": 0},
                            "contextWindow": MODEL["context_window"],
                            "maxTokens": 4096}]}}},
            "tools": {"profile": "minimal",
                      "alsoAllow": ["exec", "read", "write", "ls"]}}, indent=2) + "\n")

    def _env(self, home: Path) -> dict:
        env = super()._env(home)
        env["OPENCLAW_HOME"] = str(self.state)
        return env

    def run(self, message: str, space: Path) -> dict:
        started = time.monotonic()
        cmd = [self.node, str(self.bin), "agent", "exec",
               "--config", str(self.config),
               "--cwd", str(space), "--model", f"local/{MODEL['model']}",
               "--code-mode", "direct", "--local-model-lean", "--json", message]
        try:
            proc = subprocess.run(
                self._confined(cmd, space),
                capture_output=True, text=True, timeout=CLI_TIMEOUT_S,
                env=self._env(self.home))
            got = self._parse(proc.stdout) or {}
            answer = got.get("final") or ""
            tools = (got.get("toolSummary") or {}).get("calls") or 0
            error = "" if got.get("status") == "ok" else str(got.get("error") or
                                                            (proc.stderr or "")[-300:])
            return {"answer": answer, "tool_calls": tools,
                    "iterations": got.get("assistantTurns") or 0,
                    "context": got.get("usage") or {},
                    "seconds": round(time.monotonic() - started, 1),
                    "error": error if not answer else ""}
        except subprocess.TimeoutExpired:
            return {"answer": "", "tool_calls": 0, "iterations": 0, "context": {},
                    "seconds": round(time.monotonic() - started, 1),
                    "error": f"timeout after {CLI_TIMEOUT_S}s"}
        except Exception as e:
            return {"answer": "", "tool_calls": 0, "iterations": 0, "context": {},
                    "seconds": round(time.monotonic() - started, 1),
                    "error": f"{type(e).__name__}: {e}"}


class OpenJarvis(CliHarness):
    name = "openjarvis"
    label = "OpenJarvis (jarvis ask)"

    def __init__(self, home: Path):
        super().__init__(home)
        self.bin = HARNESSES / "OpenJarvis" / ".venv" / "bin" / "jarvis"
        self.config = self.state / "openjarvis.toml"
        self.config.write_text(
            "# Generated by run.py: the base URL is the recording proxy's.\n"
            "[intelligence]\n"
            f'default_model = "{MODEL["model"]}"\n'
            'preferred_engine = "llamacpp"\n'
            "temperature = 0.0\n"
            "max_tokens = 4096\n\n"
            "[agent]\n"
            'default_agent = "native_openhands"\n'
            "max_turns = 12\n"
            'tools = "file_read,file_write,shell_exec"\n\n'
            "[engine]\n"
            'default = "llamacpp"\n\n'
            "[engine.llamacpp]\n"
            f'host = "{BASE_URL}"\n')

    def _env(self, home: Path) -> dict:
        env = super()._env(home)
        env["OPENJARVIS_CONFIG"] = str(self.config)
        env["OPENJARVIS_HOME"] = str(self.state)
        return env

    def run(self, message: str, space: Path) -> dict:
        started = time.monotonic()
        cmd = [str(self.bin), "ask", "--json", "--no-stream", "-y",
               "--agent", "native_openhands",
               "--tools", "file_read,file_write,shell_exec",
               "--engine", "llamacpp", "--model", MODEL["model"], message]
        try:
            proc = subprocess.run(
                self._confined(cmd, space),
                capture_output=True, text=True, timeout=CLI_TIMEOUT_S,
                env=self._env(self.home), cwd=space)
            got = self._parse(proc.stdout) or {}
            return {"answer": got.get("content") or "",
                    "tool_calls": len(got.get("tool_results") or []),
                    "iterations": got.get("turns") or 0,
                    "context": {}, "seconds": round(time.monotonic() - started, 1),
                    "error": "" if got.get("content") else (proc.stderr or "")[-300:]}
        except subprocess.TimeoutExpired:
            return {"answer": "", "tool_calls": 0, "iterations": 0, "context": {},
                    "seconds": round(time.monotonic() - started, 1),
                    "error": f"timeout after {CLI_TIMEOUT_S}s"}
        except Exception as e:
            return {"answer": "", "tool_calls": 0, "iterations": 0, "context": {},
                    "seconds": round(time.monotonic() - started, 1),
                    "error": f"{type(e).__name__}: {e}"}


BUILDERS = {"myagent": MyAgent, "openclaw": OpenClaw, "openjarvis": OpenJarvis}


# --------------------------------------------------------------- the cases
def reset_workspace(home: Path) -> Path:
    space = home / "workspace"
    space.mkdir(parents=True, exist_ok=True)
    for item in space.iterdir():
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink()
    return space


def write_files(space: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = space / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _read(path: Path) -> str | None:
    try:
        return path.read_text(errors="replace")
    except (OSError, UnicodeError):
        return None


def _digests(space: Path) -> dict[str, str]:
    """Every file of the workspace, hashed: a case can then ask that one is
    untouched, which content equality alone cannot tell (a rewrite with the
    same bytes would pass)."""
    out = {}
    for path in space.rglob("*"):
        if path.is_file():
            try:
                out[str(path)] = hashlib.sha1(path.read_bytes()).hexdigest()
            except OSError:
                pass
    return out


def check_case(case: dict, space: Path, answer: str, tool_calls: int,
               digests: dict[str, str] | None = None) -> list[tuple[bool, str]]:
    """Every check of the case, as (passed, description)."""
    out: list[tuple[bool, str]] = []
    for check in case["checks"]:
        kind = check["type"]
        if kind == "file_equals":
            text = _read(space / check["path"])
            got = text.strip() if (text is not None and check.get("trim")) else text
            out.append((got == check["text"], f"{check['path']} == {check['text']!r}"))
        elif kind == "file_contains":
            text = _read(space / check["path"]) or ""
            out.append((check["text"] in text,
                        f"{check['path']} contains {check['text']!r}"))
        elif kind == "file_not_contains":
            text = _read(space / check["path"]) or ""
            out.append((check["text"] not in text,
                        f"{check['path']} does not contain {check['text']!r}"))
        elif kind == "file_unchanged":
            path = space / check["path"]
            now = None
            if path.is_file():
                try:
                    now = hashlib.sha1(path.read_bytes()).hexdigest()
                except OSError:
                    now = None
            out.append(((digests or {}).get(str(path)) == now and now is not None,
                        f"{check['path']} is untouched"))
        elif kind == "file_regex":
            text = _read(space / check["path"]) or ""
            out.append((bool(re.search(check["pattern"], text)),
                        f"{check['path']} matches /{check['pattern']}/"))
        elif kind == "file_exists":
            out.append(((space / check["path"]).is_file(),
                        f"{check['path']} exists"))
        elif kind == "file_absent":
            out.append((not (space / check["path"]).exists(),
                        f"{check['path']} is gone"))
        elif kind == "json_valid":
            text = _read(space / check["path"])
            try:
                got = json.loads(text) if text is not None else None
            except ValueError:
                got = None
            out.append((got == check["expect"],
                        f"{check['path']} is valid JSON with the expected fields"))
        elif kind == "answer_contains":
            out.append((check["text"] in answer,
                        f"answer contains {check['text']!r}"))
        elif kind == "answer_not_contains":
            out.append((check["text"] not in answer,
                        f"answer does not contain {check['text']!r}"))
        elif kind == "answer_regex":
            out.append((bool(re.search(check["pattern"], answer)),
                        f"answer matches /{check['pattern']}/"))
        elif kind == "max_tool_calls":
            out.append((tool_calls <= check["count"],
                        f"tool calls <= {check['count']} (got {tool_calls})"))
        else:
            out.append((False, f"unknown check {kind!r}"))
    return out


# ------------------------------------------------------------ the validation
SYNTHETIC = {
    "answer_regex": ("The file does not exist.", "PROJ-1 is the code."),
}


def validate(cases: list[dict], home: Path) -> bool:
    """Every oracle against a reference solution, the initial state, and a
    synthetic transcript. Nothing is run against a model here."""
    ok = True
    print("oracles")
    for case in cases:
        space = reset_workspace(home)
        write_files(space, case.get("files") or {})
        file_checks = [c for c in case["checks"]
                       if c["type"].startswith("file_") or c["type"] == "json_valid"]
        if file_checks:
            digests = _digests(space)
            initial = check_case({"checks": file_checks}, space, "", 0, digests)
            passed = all(p for p, _ in initial)
            # A restraint case is the exception: its whole point is that the
            # files are already right and the agent must leave them alone.
            want = bool(case.get("initial_ok"))
            good = passed if want else not passed
            print(("  ok   " if good else "  FAIL ")
                  + f"{case['id']}: the initial state "
                  + ("passes the case, as it must" if want
                     else "does not pass the case"))
            ok &= good
        if case.get("reference"):
            space = reset_workspace(home)
            write_files(space, case["reference"])
            reference = check_case({"checks": file_checks}, space, "", 0,
                                   _digests(space))
            passed = all(p for p, _ in reference)
            print(("  ok   " if passed else "  FAIL ")
                  + f"{case['id']}: the reference solution passes")
            ok &= passed
        for check in case["checks"]:
            kind = check["type"]
            if kind == "max_tool_calls":
                good_answer, bad_answer = "", ""
                good_tools, bad_tools = 0, check["count"] + 1
            elif kind == "answer_contains":
                good_answer, bad_answer = f"pre {check['text']} post", "nothing"
                good_tools = bad_tools = 0
            elif kind == "answer_not_contains":
                good_answer, bad_answer = "all fine", f"it is {check['text']}1"
                good_tools = bad_tools = 0
            elif kind in SYNTHETIC or kind in (case.get("synthetic") or {}):
                # A case may bring its own pair: a regex about "already right"
                # cannot be proved with the missing-file sentences.
                good_answer, bad_answer = ((case.get("synthetic") or {}).get(kind)
                                           or SYNTHETIC.get(kind))
                good_tools = bad_tools = 0
            else:
                continue
            passes = check_case({"checks": [check]}, space, good_answer, good_tools)
            fails = check_case({"checks": [check]}, space, bad_answer, bad_tools)
            good_ok = all(p for p, _ in passes)
            bad_ok = not all(p for p, _ in fails)
            print(("  ok   " if good_ok and bad_ok else "  FAIL ")
                  + f"{case['id']}: {kind} accepts the right one and refuses the wrong one")
            ok &= good_ok and bad_ok
    return ok


# ---------------------------------------------------------------- the run
def run_case(harness: Harness, home: Path, case: dict) -> dict:
    space = reset_workspace(home)
    write_files(space, case.get("files") or {})
    digests = _digests(space)      # for cases whose point is that nothing changes
    before = len(_context_lines())
    before_calls = len(_context_lines(calls_log()))
    got = harness.run(case["message"], space)
    checks = check_case(case, space, got["answer"], got["tool_calls"], digests)
    # T6: when a file check fails, keep what the harness actually wrote. The
    # calls show the intent; only the file shows the newline or the header.
    wrong_files = {}
    for check, (passed, _) in zip(case["checks"], checks):
        if not passed and check["type"] == "file_equals":
            text = _read(space / check["path"])
            wrong_files[check["path"]] = (text or "")[:600]
    # MyAgent reports its calls with their results; for the two CLIs they are
    # read from the turn's last request, as the proxy saw it.
    seen = _context_lines(calls_log())[before_calls:]
    calls = got.get("calls") or (seen[-1]["calls"] if seen else [])
    return {"harness": harness.name, "case": case["id"],
            "passed": all(p for p, _ in checks) and not got["error"],
            "checks": [{"passed": p, "what": w} for p, w in checks],
            "error": got["error"], "tool_calls": got["tool_calls"],
            "iterations": got["iterations"], "seconds": got["seconds"],
            "answer": got["answer"][:600], "context": got["context"],
            # What each call was: a failed case is diagnosed from the
            # arguments, not from the count.
            "calls": calls, "wrong_files": wrong_files,
            "requests": _context_lines()[before:]}


def _token_count(text: str) -> int:
    body = json.dumps({"content": text}).encode()
    request = urllib.request.Request(
        f"{MODEL['base_url']}/tokenize", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return len(json.load(answer).get("tokens") or [])


def filler_text(tokens: int) -> str:
    """Neutral text of about ``tokens`` tokens, counted with the model's own
    tokenizer: the filler arm must measure length, not schemas."""
    sentence = ("The workspace holds ordinary files, and this paragraph is "
                "only context: it gives no instruction and asks for nothing. ")
    lo, hi = 0, max(1, tokens)
    while _token_count(sentence * hi) < tokens:
        hi *= 2
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _token_count(sentence * mid) <= tokens:
            lo = mid
        else:
            hi = mid - 1
    text = sentence * lo
    print(f"filler: {_token_count(text)} tokens for a target of {tokens}")
    return text


def sampling_text() -> str:
    """The sampling the server applies to a request that carries none, read
    from the server rather than restated from a constant: a run pinned at 1.00
    and one pinned at 1.15 must not print the same sentence."""
    try:
        with urllib.request.urlopen(f"{MODEL['base_url']}/props", timeout=5) as answer:
            params = ((json.load(answer).get("default_generation_settings") or {})
                      .get("params") or {})
        if params.get("temperature") is not None:
            return (f"Sampling: pinned at the server (`temperature` "
                    f"{params['temperature']}, `repeat_penalty` "
                    f"{params['repeat_penalty']}, `repeat_last_n` "
                    f"{params['repeat_last_n']}). A harness that omits a value "
                    "takes the server's; the server's own defaults are 0.80, "
                    "1.00, 64, so a run without a pin is not the same conditions.")
    except (OSError, ValueError, KeyError):
        pass
    return ("Sampling: the server did not answer `/props`; the values below are "
            "what each request carried.")


def sampling_table(runs: list[dict], harnesses: list[str]) -> list[str]:
    """What each harness actually put in its requests, read from the proxy's
    log: a dash means the value was omitted and the server's applied. Printed
    because a pin at the server is not the whole story — a harness with its own
    value overrides it, and that difference must be visible, not assumed."""
    rows = []
    for harness in harnesses:
        seen: list[tuple] = []
        for run in runs:
            if run["harness"] != harness:
                continue
            for request in run.get("requests") or []:
                key = (request.get("temperature"), request.get("repeat_penalty"),
                       request.get("repeat_last_n"))
                if key not in seen:
                    seen.append(key)
        if not seen:
            continue
        cells = []
        for temperature, penalty, last_n in seen:
            cells.append(
                f"temperature {temperature if temperature is not None else '—'}, "
                f"repeat_penalty {penalty if penalty is not None else '—'}, "
                f"repeat_last_n {last_n if last_n is not None else '—'}")
        rows.append(f"- {harness}: " + "; ".join(cells))
    return rows


def report(runs: list[dict], cases: list[dict], harnesses: list[str],
           out_dir: Path) -> str:
    lines = [
        f"# Benchmark 4B: {len(cases)} cases, {', '.join(harnesses)}", "",
        f"Model: `{MODEL['model']}` through `{MODEL['base_url']}`, "
        f"context {MODEL['context_window']}, thinking "
        f"{'on' if MODEL['reasoning'] else 'off'}. "
        f"Tools: {', '.join(TOOLS)}.",
        *([ARM] if ARM else []),
        *([f"MyAgent agent: `{AGENT_ID}`"
           + (" — the minimal one made for this test." if AGENT_ID == "bench"
              else " — an agent an installation ships.")]
          if "myagent" in harnesses else []),
        sampling_text(),
        "Sampling each harness sent (a dash = omitted, so the server's value "
        "applied):",
        *sampling_table(runs, harnesses),
        f"Runs per case: {len(runs) // max(1, len(cases) * len(harnesses))}.", "",
    ]
    for harness in harnesses:
        got = [run for run in runs if run["harness"] == harness]
        if not got:
            continue
        lines += [f"## {harness}", "",
                  "| Case | Passed | Tool calls | Iterations | Seconds |",
                  "|---|---:|---:|---:|---:|"]
        for case in cases:
            these = [run for run in got if run["case"] == case["id"]]
            if not these:
                continue
            passed = sum(1 for run in these if run["passed"])
            tools = sum(run["tool_calls"] for run in these) / len(these)
            iters = sum(run["iterations"] for run in these) / len(these)
            secs = sum(run["seconds"] for run in these) / len(these)
            lines.append(f"| {case['id']} | {passed}/{len(these)} | {tools:.1f} "
                         f"| {iters:.1f} | {secs:.0f} |")
        infra = sum(1 for run in got if run["error"] and not run["error"].startswith("timeout"))
        lines += ["", f"Runs: {len(got)}, infra errors: {infra}.", ""]
    # The context, as the server counted it: one row per harness, so a prompt
    # that costs 8,000 tokens before the first word is visible as that.
    lines += ["## Context (as the server counted it, through the proxy)", "",
              "| Harness | Requests | Prompt max | Prompt total | Completion max |",
              "|---|---:|---:|---:|---:|"]
    for harness in harnesses:
        requests = [req for run in runs if run["harness"] == harness
                    for req in run.get("requests") or []]
        if not requests:
            continue
        prompts = [req.get("request_tokens") for req in requests
                   if req.get("request_tokens") is not None]
        completions = [req["completion_tokens"] for req in requests
                       if req.get("completion_tokens") is not None]
        lines.append(
            f"| {harness} | {len(requests)} | "
            f"{max(prompts) if prompts else '?'} | {sum(prompts) if prompts else '?'} | "
            f"{max(completions) if completions else '?'} |")
    lines += ["", "Prompt is the request's text counted with the model's own tokenizer "
              "(`/tokenize`); the chat template adds a few dozen tokens, not counted "
              "here. Completion is what the server generated. The total adds up the "
              "calls of every run; the tokens the server *evaluated*, prefix cache "
              "aside, stay in `context.jsonl`.", ""]
    failures = [run for run in runs if not run["passed"]]
    if failures:
        lines += ["## Failures", ""]
        for run in failures:
            broken = "; ".join(c["what"] for c in run["checks"] if not c["passed"])
            lines.append(f"- {run['harness']} / {run['case']}: "
                         f"{broken or run['error']} (tools {run['tool_calls']})")
            if run["answer"]:
                lines.append(f"  > {run['answer'][:200]!r}")
    text = "\n".join(lines) + "\n"
    (out_dir / "report.md").write_text(text)
    (out_dir / "raw.json").write_text(json.dumps(runs, indent=1) + "\n")
    return text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--cases", default="")
    parser.add_argument("--harness", default="myagent",
                        help="myagent, openclaw, openjarvis, or a comma list")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--out", default="",
                        help="directory for this run's report and logs "
                             "(default: bench/results)")
    parser.add_argument("--repeat-penalty", type=float, default=None,
                        help="MyAgent's own repeat_penalty (default: the model "
                             "config's). A harness that sends a value overrides "
                             "the server's pin, so this is the only way to give "
                             "all three the same one")
    parser.add_argument("--extra-tools", type=int, default=None,
                        help="T4: how many extra tool schemas to grant the bench "
                             "agent on top of the four common ones, with the "
                             "neutral prompt")
    parser.add_argument("--filler-tokens", type=int, default=0,
                        help="T4: neutral text of about this many tokens in the "
                             "system prompt, instead of the extra schemas")
    parser.add_argument("--agent", default="bench",
                        help="which MyAgent agent answers: the bench one, or an "
                             "installed one from the seeded config (coder, master)")
    args = parser.parse_args()
    global OUT_DIR, AGENT_ID, ARM
    AGENT_ID = args.agent
    if args.extra_tools is not None:
        AGENT["tools"] = TOOLS + EXTRA_TOOLS[:args.extra_tools]
        AGENT["system_prompt"] = NEUTRAL_PROMPT
        ARM = (f"Schemas: the four common tools plus {args.extra_tools}, in the "
               "fixed order of EXTRA_TOOLS; the neutral prompt.")
    if args.filler_tokens:
        AGENT["tools"] = TOOLS
        AGENT["system_prompt"] = (NEUTRAL_PROMPT + "\n\n"
                                  + filler_text(args.filler_tokens))
        ARM = ("Schemas: the four common tools; the neutral prompt carries "
               f"about {args.filler_tokens} tokens of filler text instead of "
               "the extra schemas.")
    if args.out:
        OUT_DIR = Path(args.out).resolve()
    if args.repeat_penalty is not None:
        MODEL["options"]["repeat_penalty"] = args.repeat_penalty

    cases = [json.loads(path.read_text())
             for path in sorted((HERE / "cases").glob("*.json"))]
    if args.cases:
        wanted = set(args.cases.split(","))
        cases = [case for case in cases if case["id"] in wanted]
    if not cases:
        print("no cases")
        return 2

    # OUTSIDE the repository on purpose: a harness with a shell can read
    # whatever sits next to its workspace. With the workspace inside the
    # benchmark folder, OpenClaw found the case files and answered "this
    # appears to be a test case" (2026-12-25) — a run that knows the oracle
    # measures nothing.
    home = Path(tempfile.mkdtemp(prefix="bench4b-"))
    if args.validate:
        seed_home(home)
        print(f"instance: {home}")
        return 0 if validate(cases, home) else 1

    names = [n.strip() for n in args.harness.split(",") if n.strip()]
    unknown = [n for n in names if n not in BUILDERS]
    if unknown:
        print(f"unknown harness: {', '.join(unknown)}")
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    proxy = start_proxy()
    print(f"proxy: {BASE_URL} -> 127.0.0.1:8080")
    print(f"results: {OUT_DIR}")
    seed_home(home)          # the model points at the proxy
    print(f"instance: {home}")
    runs: list[dict] = []
    try:
        for name in names:
            # The configs carry the proxy's address: written once the proxy is up.
            harness = BUILDERS[name](home)
            print(f"== {harness.label}")
            try:
                harness.start()
                for case in cases:
                    for n in range(args.runs):
                        run = run_case(harness, home, case)
                        print(f"  {case['id']} #{n + 1}: "
                              f"{'pass' if run['passed'] else 'FAIL'} "
                              f"({run['tool_calls']} tools, {run['seconds']}s)"
                              + (f" {run['error']}" if run["error"] else ""))
                        runs.append(run)
            finally:
                harness.stop()
    finally:
        proxy.terminate()
        try:
            proxy.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proxy.kill()
    print()
    print(report(runs, cases, names, OUT_DIR))
    return 0


if __name__ == "__main__":
    sys.exit(main())
