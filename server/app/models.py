from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime

from pydantic import BaseModel, Field, field_validator, model_validator

# Entity-id charset: single definition in app.ids (see its docstring).
from app.ids import check_id as _check_id

# MCP server ids are stricter: they are embedded in the tool names sent to the
# LLM, so no dots (rejected by remote providers) and short enough to leave room
# for the remote tool name inside the 64-char function-name budget
# (MCP_ID_MAX_LEN is also what the mcp router's slugifier must respect).
MCP_ID_MAX_LEN = 24
_VALID_MCP_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,%d}$" % (MCP_ID_MAX_LEN - 1))


# What a registered model is FOR. A model store that only ever held chat models
# now also holds image generators and embedders, and almost every consumer
# wants exactly one of the three: the agent form and the default-model resolver
# must never offer an image generator or an embedder, the image tool must never
# be pointed at an LLM, and the semantic index must never be pointed at a
# picture generator. One field answers that, and "chat" is the default so every
# config written before this existed keeps meaning what it meant.
#
# "embedding" is advisory on the READ side: an embedder registered before the
# kind existed carries "chat", and app.engine.embedding keeps accepting it, so
# nobody has to re-register anything. What the kind buys is the other direction
# — an embedding model is hidden from every chat picker, where it could only
# produce a turn that answers nothing.
CHAT_KIND = "chat"
EMBED_KIND = "embedding"
IMAGE_KIND = "image"
MODEL_KINDS = (CHAT_KIND, EMBED_KIND, IMAGE_KIND)

#: ModelConfig.masking (app.engine.privacy): off (the chat's shield may switch
#: it on), on (the shield may switch it off), always (the server ignores the
#: shield).
MASKING_MODES = ("off", "on", "always")

# There is deliberately no list of "providers that may carry an api_key": EVERY
# provider may. This used to exclude ollama and llamacpp as "local, therefore
# keyless", and the server force-cleared the field on save for them. That is
# simply not true — `llama-server --api-key` is a first-class flag, and a local
# server is exactly what gets put behind an auth proxy or published over HTTPS
# once it is worth reaching from another machine. The rule cost a live node its
# key: the form hid the field for llama.cpp, so saving any other change on that
# model sent api_key="" and wiped it, with nothing on screen to show what had
# been lost. The key is write-only and masked either way (routers/secrets.py);
# whether it is empty is the user's answer, not the provider's.


class ModelConfig(BaseModel):
    id: str
    name: str
    # What this model is FOR: CHAT_KIND (an LLM — the only thing that existed
    # before) or IMAGE_KIND (a text-to-image generator, used by the
    # generate_image tool and never by the executor).
    kind: str = CHAT_KIND
    # kind=chat:  the name of a module in app/engine/providers ("ollama",
    #             "llamacpp", "openai", "anthropic", "claude_code"); an unknown
    #             name is spoken to as a generic OpenAI-compatible API
    # kind=image: "openai" (POST /v1/images/generations — OpenAI itself and
    #             every server that copies it, stable-diffusion.cpp's sd-server
    #             included) | "a1111" (POST /sdapi/v1/txt2img — Automatic1111,
    #             Forge, SwarmUI, sd-server again). Two wire formats cover the
    #             whole field, and the transport is plain HTTP either way —
    #             which is what makes "local or remote" a matter of base_url
    #             alone, with no second mechanism for a local generator.
    provider: str = "ollama"
    model: str = ""
    base_url: str = "http://localhost:11434"
    # API key for remote providers: Bearer token for OpenAI-compatible ones
    # (OpenAI, OpenRouter, Groq, Mistral, ...), x-api-key for Anthropic. Never
    # sent back to the frontend in clear (masked by the models router); empty
    # for local providers.
    api_key: str = ""
    # Modalities the model can read natively. They gate whether an attachment is
    # sent INLINE to the model: an image goes in as image_url only if the model
    # is vision-capable, audio as input_audio only if audio-capable. When false,
    # the attachment is still available as a workspace file (path in the turn's
    # attachment manifest) so the model can read it via a tool (read).
    supports_vision: bool = True   # images inlined by default (back-compat)
    supports_audio: bool = False   # audio inlined only when explicitly enabled
    # Native tool calling (OpenAI `tools` + `tool_calls` in the reply).
    # None = auto: the tools are sent and the endpoint's answer decides (a 400
    # falls back to the text protocol, where tool calls are parsed out of the
    # model's text — the JSON instructions are in the system prompt either way).
    # Set False for a server that accepts `tools` but never emits a tool_call.
    supports_tools: bool | None = None
    # Does this model REASON (emit a chain of thought before the answer)?
    # None = auto: model_probe decides — Ollama reports "thinking" among its
    # capabilities, llama.cpp betrays it by the kwarg its chat template tests.
    # Set explicitly when the probe cannot know (every remote provider) and you
    # still want the chat's reasoning switch to appear.
    supports_reasoning: bool | None = None
    # Whether reasoning is ON by default for this model. None = don't ask
    # either way and let the model/server decide, which is what every config
    # written before this field meant. True/False force it, and a chat turn can
    # still override per message (ChatRequest.reasoning).
    #
    # The wire shape is the provider's, not ours — chat_template_kwargs
    # locally, reasoning_effort on OpenAI, a `thinking` block on Anthropic — so
    # this stays a plain intent and LLMProvider does the translating.
    reasoning: bool | None = None
    # Context window in tokens. None (or 0) means "auto": the real value is
    # probed from the model server — llama.cpp /props, Ollama /api/show +
    # /api/ps, remote /v1/models when it declares one — see
    # app.engine.model_probe. An explicit value overrides the probe and, on
    # Ollama, is also what we ask the server to allocate.
    context_window: int | None = None
    options: dict = {}
    # Personal data masked on the way to this model, one of MASKING_MODES. A
    # config saved before the field reads "off": whoever touches nothing keeps
    # today's behaviour.
    masking: str = "off"

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        return _check_id(v)

    @field_validator("kind")
    @classmethod
    def validate_kind(cls, v: str) -> str:
        # Unknown or empty degrades to "chat" rather than raising: the field is
        # new, so every config written before it exists arrives here as absent,
        # and it has always described a chat model.
        v = (v or "").strip().lower()
        return v if v in MODEL_KINDS else CHAT_KIND

    @field_validator("masking")
    @classmethod
    def validate_masking(cls, v: str) -> str:
        # Anything unknown is "off", never an error: a hand-edited file must
        # not take the model down.
        v = (v or "").strip().lower()
        return v if v in MASKING_MODES else "off"

    @field_validator("context_window")
    @classmethod
    def validate_context_window(cls, v: int | None) -> int | None:
        # 0 / negative from a cleared form field means "auto", not "no context".
        return v if v and v > 0 else None

    @model_validator(mode="before")
    @classmethod
    def migrate_num_ctx(cls, data):
        """Back-compat: the context window used to live in options.num_ctx.

        It is now a first-class field, so lift any legacy value out of the
        free-form options blob (where it would otherwise be forwarded twice).
        """
        if not isinstance(data, dict):
            return data
        opts = data.get("options")
        if not isinstance(opts, dict) or "num_ctx" not in opts:
            return data
        data = {**data, "options": {k: v for k, v in opts.items() if k != "num_ctx"}}
        if not data.get("context_window"):
            data["context_window"] = opts["num_ctx"]
        return data


class McpOAuth(BaseModel):
    """How an MCP server is authorized, when `auth == "oauth"`.

    Empty endpoints mean "discover them" (RFC 9728 resource metadata, then
    RFC 8414 authorization server metadata). A preset fills them in where the
    provider publishes no discovery document, which is the case for Google.
    """

    client_id: str = ""
    client_secret: str = ""   # a secret like `bearer`: 0600, shown by the API
    authorization_endpoint: str = ""
    token_endpoint: str = ""
    revocation_endpoint: str = ""
    scopes: list[str] = []
    # Extra query parameters of the authorization request, e.g. Google's
    # access_type=offline and prompt=consent (without them, no refresh token).
    authorize_params: dict[str, str] = {}
    # "" = what the authorization server metadata says (client_secret_post by
    # default when a secret is configured).
    token_auth_method: str = ""


def valid_mcp_id(value: str) -> bool:
    """Whether a string can be an MCP server id (single definition of the rule)."""
    return bool(_VALID_MCP_ID.match(value or ""))


class McpServer(BaseModel):
    """An external MCP (Model Context Protocol) server providing tools.

    The id becomes part of the tool name exposed to the LLM
    (``mcp_<id>_<tool>``), which must match ``^[a-zA-Z0-9_-]{1,64}$`` — remote
    OpenAI-compatible providers reject dots — hence the stricter id charset and
    the length cap (see app.mcp.naming for the name budget).
    """

    id: str
    name: str = ""
    description: str = ""
    transport: str = "stdio"  # "stdio" (local subprocess) | "http" (Streamable HTTP)
    enabled: bool = True
    # stdio transport
    command: str = ""
    args: list[str] = []
    env: dict[str, str] = {}  # merged over os.environ; may hold secrets
    cwd: str = ""
    # http transport
    url: str = ""
    headers: dict[str, str] = {}  # may hold secrets
    bearer: str = ""              # convenience, folded into Authorization
    # authorization: "none" (bearer or nothing above) or "oauth" (app.mcp.oauth)
    auth: str = "none"
    oauth: McpOAuth = McpOAuth()
    # limits
    connect_timeout: int = 20  # initialize + tools/list budget inside a chat turn
    timeout: int = 60          # per tools/call

    @property
    def connect_budget(self) -> float:
        """The effective connect/handshake/list wait, floored at 5s. Used by
        both the manager and the client — one clamp, not six copies."""
        return max(5.0, float(self.connect_timeout or 20))
    # Characters of a result that may reach the model. 0 (the default) means
    # "as much as this turn's context allows": the same share of the free room
    # the file tools get (RESULT_SHARE, engine/turn/tool_round.py). A positive
    # value is an explicit cap, for a server whose output the user wants short.
    max_output: int = 0
    max_tools: int = 32        # guard against flooding a small model's context
    tools_ttl: int = 300       # discovery cache TTL (seconds)
    # gating: which of the server's tools are exposed (empty allow = all)
    allow_tools: list[str] = []
    deny_tools: list[str] = []

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        if not valid_mcp_id(v):
            raise ValueError(
                "MCP server id must be 1-24 chars, lowercase letters, digits, "
                "hyphens or underscores, and start with a letter or digit"
            )
        return v

    @field_validator("transport")
    @classmethod
    def validate_transport(cls, v: str) -> str:
        if v not in ("stdio", "http"):
            raise ValueError("transport must be 'stdio' or 'http'")
        return v

    @field_validator("auth")
    @classmethod
    def validate_auth(cls, v: str) -> str:
        if v not in ("none", "oauth"):
            raise ValueError("auth must be 'none' or 'oauth'")
        return v

    @model_validator(mode="after")
    def check_transport_fields(self):
        if self.transport == "stdio":
            if not (self.command or "").strip():
                raise ValueError("stdio transport requires a command")
            if self.auth != "none":
                raise ValueError("OAuth applies to the http transport only")
        elif not (self.url or "").startswith(("http://", "https://")):
            raise ValueError("http transport requires an http(s):// url")
        return self


#: Upper bound of Task.history_runs: enough for a week of a daily task, and
#: the share of the context it may take caps it further anyway.
TASK_HISTORY_MAX = 10


class TaskJob(BaseModel):
    """What makes a Task a background job: a delegation that runs on its own
    (``call_agent`` with ``background``) and reports to the session that
    launched it. Written by call_agent and the job runner only
    (``app.engine.jobs``): the tasks API and ``manage_tasks`` refuse it, and
    neither the Tasks page nor the scheduler of live agents sees these tasks.

    ``phase`` is the life of a job: ``work`` (the called agent's turns, in the
    session ``job_<task id>``), then ``report`` (one turn of the caller in
    ``reply_to``), then the task and its session are removed.

    A job can also be a tool call that outran its ``timeout`` (``tool`` set,
    ToolRegistry hands it over): its work is the process already running, and
    ``agent_id`` is the caller itself.
    """

    caller_id: str
    reply_to: str                   # session id the result goes back to
    reply_kind: str = "web"         # web (SessionStore) | named (NamedSessionStore)
    # A messaging chat: where the connector delivers the report's reply,
    # {"binding_id", "chat_id"}. Empty for the web chat and the wakes.
    origin: dict = {}
    # Carried from the turn that launched it, as call_agent carries them.
    unattended: bool = False
    external: bool = False
    sandboxed: bool = False
    model_override: str | None = None
    reasoning: bool | None = None
    # The launching turn's privacy choice (app.engine.privacy): the chat's
    # shield, and the id of the temporary chat it came from ("" = none). The
    # job runs later, outside that turn, so the choice travels here.
    mask: bool | None = None
    temporary: str = ""
    # Jobs launched one after another (a report turn launching the next one):
    # the guard against a model that feeds itself between turns.
    chain: int = 0
    phase: str = "work"             # work | report
    turns: int = 0                  # turns of the called agent run so far
    # When the turn now running started, "" between turns: a restart that
    # finds it set knows that turn died with the process.
    started: str = ""
    # done | failed | stopped | timeout | blocked | interrupted | turn_limit
    outcome: str = ""
    detail: str = ""                # why, when it did not finish
    # The calls of the last turn, to tell a continuation that only repeats
    # itself (B5's stall guard).
    last_calls: list[str] = []
    # A tool call gone to the background: the tool, its arguments, the process
    # group it runs in, and its output once it ended. "" = a delegation.
    tool: str = ""
    arguments: dict = {}
    pid: int = 0
    result: str = ""


#: Task.kind of the agent's self-check, the task behind the "Autonomous" switch.
INTROSPECTION = "introspection"


class TaskCheck(BaseModel):
    """A tool the scheduler runs when the task is due, before any model: what
    it prints decides whether the agent is woken (app.engine.task_check)."""

    tool: str
    args: dict = {}

    @field_validator("args", mode="before")
    @classmethod
    def args_from_text(cls, v):
        # A small model often writes the object as a JSON string.
        if isinstance(v, str):
            try:
                v = json.loads(v or "{}")
            except ValueError:
                raise ValueError("check args must be a JSON object")
        return v


class Task(BaseModel):
    """One scheduled job: an agent, what it must do, and when.

    THE unit of autonomous work — there is no separate heartbeat. A recurring
    routine is a task with a ``cron`` expression, a reminder is a task with an
    ``at`` timestamp; both are addressable by id, so they can be listed, edited
    and cancelled from the UI, the API and the agent's own ``manage_tasks``
    tool. ``next_at`` is the only thing the scheduler reads: recomputed on save
    and after every successful run by ``TaskStore``, never by hand.
    """

    id: str
    agent_id: str
    # What the agent is asked to do at wake time. May be empty with a check:
    # then what the check prints is sent to the user as it is, no model.
    prompt: str = ""
    # Run first, with no model; the agent is woken only when it prints
    # something (app.engine.task_check).
    check: TaskCheck | None = None
    # "" = a task. "introspection" = the agent's self-check, at most one per
    # agent, behind the "Autonomous" switch (TaskStore.set_introspection): its
    # wake shows the agent its own state, and an empty prompt means
    # prompts.INTROSPECTION, read at every wake and never copied here.
    kind: str = ""
    cron: str = ""                  # 5-field expression; "" = one-shot
    at: str = ""                    # ISO local timestamp; used only when cron == ""
    enabled: bool = True
    # ---- runtime, owned by TaskStore/AutonomyService
    next_at: str = ""               # "" = nothing more to run (one-shot, done)
    last_run: str = ""
    last_result: str = ""           # acted | undelivered | noop | error | timeout | stopped
    last_reply: str = ""            # short summary of what the agent did
    # Failed runs in a row, and when the next attempt is let through ("" = no
    # wait). A failed task keeps its next_at: this is what delays the retry.
    errors: int = 0
    retry_at: str = ""
    # How many of THIS task's previous runs the agent sees when it runs again,
    # each as the request and the final reply, never the tool calls. 0 (the
    # default) = none: a recurring task's past is mostly copies of itself, and
    # a model reading its last output tends to repeat it. Raise it for a task
    # that builds on the last run ("report only what is new since yesterday").
    # Older runs are dropped first when they don't fit (autonomy.task_history).
    history_runs: int = Field(default=0, ge=0, le=TASK_HISTORY_MAX)
    source: str = "user"            # user | agent | api
    created_at: str = ""
    # Set: a background job, not a scheduled task (see TaskJob).
    job: TaskJob | None = None

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        # Empty only on creation: POST /tasks then picks one (TaskStore.new_id).
        return v and _check_id(v)

    @field_validator("check", mode="before")
    @classmethod
    def check_or_none(cls, v):
        """No tool means no check: how a form or manage_tasks removes one."""
        if isinstance(v, str):
            try:
                v = json.loads(v) if v.strip() else None
            except ValueError:
                raise ValueError("check must be an object: {\"tool\": ..., \"args\": {...}}")
        if isinstance(v, dict) and not (v.get("tool") or "").strip():
            return None
        return v

    @model_validator(mode="after")
    def check_schedule(self) -> "Task":
        # Imported here, not at module scope: models.py is imported by config.py
        # and must stay free of engine dependencies.
        from app.engine import cron as cron_parser

        self.cron = (self.cron or "").strip()
        self.at = (self.at or "").strip()
        if self.kind not in ("", INTROSPECTION):
            raise ValueError(f"unknown task kind: {self.kind!r}")
        if self.check and self.kind == INTROSPECTION:
            raise ValueError("a self-check has no check: it looks at the agent's state")
        # A self-check without a prompt asks prompts.INTROSPECTION.
        if not self.prompt.strip() and self.kind != INTROSPECTION and not self.check:
            raise ValueError("prompt is required: a task must say what to do "
                             "(or have a check whose output is sent as it is)")
        if self.cron:
            cron_parser.parse(self.cron)   # raises ValueError with a readable message
        elif self.at:
            try:
                datetime.fromisoformat(self.at)
            except ValueError:
                raise ValueError(
                    f"'at' must be an ISO timestamp (e.g. 2026-07-30T18:15), got {self.at!r}")
        # Neither one is legal and means "run once, as soon as possible": that
        # is how an external poke (a webhook, a connector) queues work.
        return self


class AutonomousConfig(BaseModel):
    """Optional tuning of how an agent runs its tasks. All fields have sane
    defaults, so an agent with a task needs none of this. There is
    deliberately NO ``enabled`` here, and WHEN the agent runs is not here
    either: both are the task list (see Task)."""

    max_wakes_per_hour: int = 12
    max_consecutive_errors: int = 5
    wake_timeout_s: int = 600
    # Who hears from the agent when the CALLER named nobody — a name from the
    # address book, a raw chat id (a group's id is negative and no address book
    # can hold it), or several of either separated by commas. A fallback only:
    # notify_user's own ``to`` and ``chat_id`` both win over it.
    notify_to: str = ""

    @model_validator(mode="before")
    @classmethod
    def migrate_notify_chat_id(cls, data):
        """Back-compat: the default target used to be a chat id and nothing else.

        It now goes through the same resolver as ``notify_user``'s ``to``, so it
        holds a person rather than a number and the key says so. Lifted on read,
        like ModelConfig.migrate_num_ctx: the stored files are never rewritten,
        and a legacy id still resolves — the plugin passes a bare id through.
        """
        if not isinstance(data, dict) or "notify_chat_id" not in data:
            return data
        legacy = data["notify_chat_id"]
        data = {k: v for k, v in data.items() if k != "notify_chat_id"}
        if not data.get("notify_to"):
            data["notify_to"] = legacy
        return data


class FolderConfig(BaseModel):
    """The folder an agent works on: the default root of the search tools.

    A block rather than a bare string because the next fields (language,
    exclude globs, depth) belong with it — the same reason AutonomousConfig is
    a block. ``path`` empty means the block is inert.

    Scope is deliberately narrow: this changes what ``local_search`` /
    ``local_read`` search when the call passes no ``path``, and nothing else.
    It is NOT a second root for relative paths — ``file_read``/``file_write``
    and the tool subprocess cwd all stay on the workspace, or reading
    "dati.txt" from here and writing "dati.txt" back would silently create a
    NEW file in the workspace while the model believes it edited the original.
    """

    path: str = ""
    # Stage 2 (semantic index): OCR scanned PDFs / images while indexing.
    index_ocr: bool = False

    @field_validator("path")
    @classmethod
    def expand_path(cls, v: str) -> str:
        v = (v or "").strip()
        # Expanded once, here, so every reader sees the same absolute path.
        # Existence is NOT checked: an external disk may be unmounted at save
        # time. It is REPORTED instead (``missing``: the agent list, the start
        # of a wake), and a missing folder fails loudly at SEARCH time —
        # local_search already errors on a missing root, and it must never
        # fall back to the shared library, or an agent pointed at a detached
        # drive would quietly answer from Wikipedia.
        return os.path.expanduser(v) if v else ""

    async def missing(self, timeout: float = 2.0) -> bool:
        """True when the folder is set and cannot be reached right now.

        In a thread with a deadline because the folder is often a network
        mount (sshfs on the Orin): a stat on a dead mount can block for minutes,
        and the two callers — the agent list and the start of a wake — must not
        hang with it. Too slow to answer counts as missing. The thread itself is
        left to finish on its own; nothing waits for it."""
        if not self.path:
            return False
        try:
            return not await asyncio.wait_for(
                asyncio.to_thread(os.path.isdir, self.path), timeout)
        except asyncio.TimeoutError:
            return True


class Agent(BaseModel):
    id: str
    name: str
    description: str = ""
    model_id: str = ""
    system_prompt: str = ""
    tools: list[str] = []
    # Skills PINNED to this agent (app/skills.py): their whole SKILL.md goes
    # into the system prompt, every turn. Empty = none; the catalogue of the
    # other skills is offered either way. Costs tokens at every iteration, so
    # it is for specialists that do that one job, not for generalists.
    skills: list[str] = []
    # The folder this agent works on: default root for local_search/local_read
    # when the call passes no `path`. None = the shared library, i.e. today's
    # behaviour. See FolderConfig for why the scope stops there.
    folder: FolderConfig | None = None
    max_iterations: int = 10
    max_tool_calls: int = 5  # hard cap on total tool executions per turn
    temperature: float | None = None
    response_temperature: float | None = None
    # Whether THIS agent reasons by default. None follows the model's own
    # policy (ModelConfig.reasoning). A specialist with a mechanical job
    # (correcting, translating) answers as well without a chain of thought, in
    # a fraction of the time: measured on the 4B, 2,600 tokens of thinking over
    # one garbled sentence. The chat's lightbulb, when the user touches it,
    # still wins for that turn.
    reasoning: bool | None = None
    enabled: bool = True
    callable: bool = True             # can be called/selected by others (delegation + pickers)
    callable_agents: list[str] = ["*"]  # agents this agent may delegate to via call_agent; ["*"] = all
    # State today's date in the system prompt (opt-in). Off by default because
    # most agents never resolve a relative date, and the system prompt is the
    # cached PREFIX of every request: anything that changes here is re-processed.
    # A model without it answers "yesterday" from its training prior, silently.
    date_in_prompt: bool = False
    # Add the clock time beside the date. A SECOND switch rather than more text
    # under the first, because the two cost differently: the date line is stable
    # for a day, the time line differs every turn and invalidates the prompt
    # cache with it. Inert while date_in_prompt is off — one block, one gate.
    time_in_prompt: bool = False
    # The zone THIS agent works in (IANA name, e.g. "Europe/Rome"). Empty =
    # inherit the install-wide Settings.timezone, itself empty = the machine's.
    # Per-agent because one install serves agents that do not share a clock: a
    # scheduled report for an Italian team and one for a US account disagree on
    # what "yesterday" is. Only read when date_in_prompt is on — it is what the
    # injected date is computed IN, not a second switch. Resolution and
    # validation live in config.now_in_timezone / config.is_valid_timezone.
    timezone: str = ""
    # Per-agent long-term memory (opt-in). False = hard exclusion: no compaction, no
    # prompt injection, and the memory_* tools refuse even if attached.
    memory_enabled: bool = False
    # Compaction threshold in estimated tokens of the CLEANED conversation:
    # above it, the oldest turns are archived to long-term memory and summarized.
    memory_threshold: int = 4000
    # Shares of the room the model has for messages (LLMProvider.context_state
    # `fit`), in percent, enforced at every prompt build whatever the threshold
    # says: a 4k window cannot hold 4000 tokens of history on top of a prompt.
    # memory = memory.md + this chat's summaries (memory agents only);
    # history = the earlier turns sent as messages (every agent).
    memory_share: int = Field(default=15, ge=0, le=60)
    history_share: int = Field(default=35, ge=5, le=80)
    # May this agent schedule/steer OTHER agents? Default off, and off means the
    # historical behaviour their descriptions promise: manage_tasks and
    # autonomy_control act on the caller alone. On, the executor injects an
    # optional ``agent_id`` into both, limited to the agents this one may reach
    # (permissions.agent_can_schedule) — one flag, so the capability is
    # granted deliberately and is visible in the agent file.
    schedule_others: bool = False
    # May this agent run a delegation in the background? On, the executor adds
    # an optional ``background`` to call_agent, on the turns that have a
    # session to report to (app.engine.jobs). Off, the schema does not mention
    # it: a small model is never asked to choose.
    background_jobs: bool = False
    # Optional autonomy knobs; None = all defaults.
    autonomous: AutonomousConfig | None = None
    # Run this agent's tools in a sandbox (app/tools/sandbox.py): MyAgent's
    # state hidden, writes only in the workspace, the agent's folder and the
    # tool's own state. Off = tools run as the server user with no limit.
    # It follows delegation: every agent a sandboxed one calls is sandboxed
    # for that call, or call_agent would be the way out.
    sandbox: bool = False
    # May this agent receive the tools of the user's DEVICE (the chat page:
    # screen, position, camera; a satellite)? Off = the tools a device
    # declares are ignored for this agent, whatever the client sends. They run
    # on the device, so the sandbox does not cover them. A Device channel is
    # not covered: it names its own agents. See app/engine/device_tools.py.
    device_tools: bool = False
    # Send the tool SCHEMAS only once the model asks for them. Off = today's
    # behaviour (every granted schema in every iteration, which is the single
    # biggest fixed cost of a turn: schemas count twice in
    # LLMProvider.context_state, in `used` AND in `reserve`). On, the first
    # iteration carries a catalogue of activatable categories plus the one
    # `activate_tools` schema; the real schemas arrive when the model turns a
    # category on, and stay for the rest of the turn.
    #
    # It never changes WHAT the agent may execute — `tools` alone decides that,
    # and ToolRegistry.execute is not gated by the definitions. This is a
    # visibility filter, so a mistake costs a round trip, never a capability.
    lazy_tools: bool = False
    # With lazy_tools on: the categories this chat used in its last turns are
    # switched on again when the next turn starts, as long as their schemas fit
    # in this share (percent) of the room the model has for messages. Measured
    # on the Orin, 2026-12-03: every Telegram turn paid a whole round (~6.5 s
    # on a 4B model, prompt re-processed from the top) to switch `web` on
    # again. A share and not a count, so a small window keeps only the light
    # categories and a large one keeps them all. 0 = every turn starts from the
    # gate alone, as before.
    sticky_tools_share: int = Field(default=10, ge=0, le=50)

    @model_validator(mode="before")
    @classmethod
    def migrate_autonomy_wildcard(cls, data):
        """Back-compat: notify_user moved from the ``autonomy`` group to its own
        ``messaging`` group (2026-11-25), since an agent in chat sends messages
        too. An ``autonomy/*`` grant written before that held it, and still does.
        Lifted on read, like ModelConfig.migrate_num_ctx: the file is rewritten
        only when the agent is next saved."""
        if not isinstance(data, dict):
            return data
        tools = data.get("tools")
        if (isinstance(tools, list) and "autonomy/*" in tools
                and not {"notify_user", "messaging/*"} & set(tools)):
            data = {**data, "tools": [*tools, "notify_user"]}
        return data

    @model_validator(mode="before")
    @classmethod
    def migrate_file_readers(cls, data):
        """Back-compat: ``document_extract`` became part of the one
        ``file_read`` tool (2026-12-22). A grant of it is a grant of
        ``file_read``, lifted on read like the one above."""
        if not isinstance(data, dict):
            return data
        tools = data.get("tools")
        if isinstance(tools, list) and FILE_READ_REPLACES & set(tools):
            kept = [t for t in tools if t not in FILE_READ_REPLACES]
            covered = {"file_read", "file_management/*", "*"} & set(kept)
            data = {**data, "tools": kept if covered else [*kept, "file_read"]}
        return data

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        return _check_id(v)


#: The tools ``file_read`` replaced (Agent.migrate_file_readers).
FILE_READ_REPLACES = frozenset({"document_extract"})


class ChatMessage(BaseModel):
    # content is a plain string for normal turns, or a list of OpenAI
    # multimodal content parts (text / image_url) when files are attached.
    role: str
    content: str | list | None = None
    tool_calls: list[dict] | None = None
    tool_call_id: str | None = None
    name: str | None = None
    # Prompt-time marker (the executor pops it before the LLM payload and the
    # returned conversation; a stored null is inert): this history entry was
    # answered by ANOTHER agent (the chat's Auto selector routes per message).
    # The executor keeps such turns out of the message list — quoted in the
    # system prompt instead — while still returning them in the conversation
    # it hands back, so the stored history stays whole.
    foreign: bool | None = None


class Attachment(BaseModel):
    name: str
    kind: str  # "image" | "audio" | "text" (anything else is treated as a binary file)
    # image/audio: data: URI (base64); text: the content. Empty when the file
    # was uploaded first and only ``path`` names it.
    data: str = ""
    mime: str | None = None
    # A file POST /api/chat/attachments stored. Only that shape: a path the
    # client chose freely would point the model at any file in the workspace.
    # A temporary chat's files sit in a folder of their own (tmp-<chat id>/),
    # deleted with the chat.
    path: str | None = Field(
        default=None, pattern=r"^_attachments/(tmp-[A-Za-z0-9_-]+/)?[A-Za-z0-9_.-]+$")


class DeviceTool(BaseModel):
    """One tool a device offers for a turn: the shape of a ``tool.json``.

    ``returns`` = "image" says the answer is a picture: the turn offers the
    tool only to a model that can see it. ``view`` says that picture is the
    current look of something (a screen), which the next picture replaces: the
    chat shows only the newest of a slot, and the turn keeps only that one."""
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    description: str = Field(max_length=2000)
    parameters: dict = {}
    returns: str | None = None
    view: bool = False


class DeviceDeclaration(BaseModel):
    """The device a chat message comes from and the tools it can run now.

    ``id`` is made up and kept by the client. It only tells the clients of
    one session apart, so that the device that opened the turn is the one
    that answers: it is not a credential."""
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    tools: list[DeviceTool] = Field(default=[], max_length=16)
    # Server tools the device stands in for during the turn: the browser
    # extension's tab sets the server's own browser aside, so a small model is
    # not offered two browsers. It can only take tools away from the turn.
    replaces: list[str] = Field(default=[], max_length=16)


class DeviceResult(BaseModel):
    """A device's answer to one call (POST /api/chat/device-result/{id}):
    text, a picture (``data:image/...`` URI), or why it could not."""
    result: str | None = None
    image: str | None = None
    error: str | None = None


class TranscribeRequest(BaseModel):
    """A recording from the chat's microphone (POST /api/chat/transcribe).

    ``language`` is the UI's, a hint and not a command: whisper told the wrong
    language does not fail, it TRANSLATES (Italian speech forced to English
    came back in English), so a confident detection overrides it
    (``pick_language`` in the audio reader, readers/audio/reader.py)."""
    data: str            # data:audio/...;base64,... as the attachment carries it
    language: str = ""


class SpeakRequest(BaseModel):
    """Text to read aloud (POST /api/chat/speak), already plain: the page
    strips the Markdown, because it also needs plain text for the browser's
    own voice when the server has none for ``language`` (the one the user
    spoke, else the UI's). ``voice`` names an installed voice instead: the
    Settings page trying one before it is chosen."""
    text: str
    language: str = ""
    voice: str = ""


class ChatRequest(BaseModel):
    agent_id: str
    message: str
    conversation: list[ChatMessage] = []
    attachments: list[Attachment] = []
    # Optional channel-scoped session key. When set (used by external
    # connectors), the turn runs against a named, persistent session addressed
    # by this id (see NamedSessionStore) instead of the web UI's singleton
    # current chat. Constrained to the same safe charset as entity ids, since
    # it becomes a filename.
    session_id: str | None = None
    # The chat the page shows (web chat only). A slot can pass to another chat
    # under a page that has not heard yet: the message is then refused (410)
    # instead of landing in a conversation its writer never saw.
    chat_id: str | None = None
    # Optional provenance of a channel-scoped turn — the connector type (e.g.
    # "telegram"). Stored on the session so the history UI can show where the
    # chat came from. Ignored for regular web chats.
    source: str | None = None
    # Optional display of who sent this channel message (e.g. "Alessandro via
    # Telegram"), resolved by the connector against its address book. Injected
    # as a provenance line on the MODEL-visible user message only — the stored
    # display message stays exactly what the person typed. Per message, not per
    # session, because in a group chat the sender changes at every turn.
    sender: str | None = None
    # True when `message` arrived as SPEECH and was machine-transcribed (the
    # chat's microphone, voice satellite, Telegram voice note). The executor
    # adds a turn-scoped system note (prompts.SECTION_VOICE): a garbled
    # transcript should earn a short "please repeat", not a best guess. Per
    # message, like `sender` — the next turn may well be typed. An audio
    # attachment on such a message is its recording: inlined for a model with
    # supports_audio, left out of the turn for any other.
    transcribed: bool = False
    # True when the reply will be read aloud (the chat's "read replies" switch;
    # a voice satellite always). The executor adds prompts.SECTION_SPOKEN, so
    # the model writes sentences instead of tables and knows it is speaking.
    spoken: bool = False
    # Model id to use FOR THIS CHAT in place of the configured default. Applies
    # only to agents whose model is the "default" sentinel — an agent pinned to
    # a specific model keeps it — and rides the executor into call_agent, so a
    # delegated sub-agent on "default" runs on the same override. Never written
    # to settings: the choice lives in the request (and on the current session,
    # for the UI selector to survive a reload).
    model_override: str | None = None
    # Reason on THIS turn, or not: the chat's reasoning checkbox. None means
    # "whatever the model config says" — the only thing a client that predates
    # the switch can mean. Unlike model_override this is not scoped to agents
    # on the "default" sentinel: reasoning is a property of whichever model
    # ends up running, so a pinned agent obeys it too. Rides into call_agent
    # for the same reason the model pick does.
    reasoning: bool | None = None
    # The chat's privacy shield: mask personal data on the way to the model
    # (True), or don't (False), whatever the model's own flag. None = follow
    # the model. A model set to "always" ignores False (app.engine.privacy).
    # Kept on the current session like the reasoning switch, and inherited by
    # every call of the turn: sub-agents, the auto-router, the compactor.
    mask: bool | None = None
    # The device this message comes from, with the tools the user switched on
    # there. Only the streaming web chat reads it (the device is called back
    # on the turn's event stream), and only for an agent with `device_tools`.
    device: DeviceDeclaration | None = None
    # The tools the user switched on for THIS chat with the "+" (web chat
    # only, AgentExecutor.chat_tools): one the agent holds is shown from the
    # first round, one it lacks is lent for the turn. Sent with every
    # message, like model_override, and kept on the current session for the
    # UI. Ignored on a channel session (session_id). Unknown ids are ignored.
    tools: list[str] = []
    # Set by the server when `agent_id` arrived as the "auto" sentinel and was
    # resolved to a concrete agent (routers/chat.py, the connectors plugin): it
    # tells the channel turn that this session's history may hold other
    # agents' turns (agent_router.mark_foreign). Never meaningful from a
    # client; a fixed agent leaves it False and keeps its verbatim history.
    agent_auto: bool = False

    @field_validator("session_id")
    @classmethod
    def validate_session_id(cls, v: str | None) -> str | None:
        # Strict: an empty string is a malformed channel key and must fail
        # loudly (422), not silently fall through to the web current chat.
        return None if v is None else _check_id(v)

    @field_validator("source")
    @classmethod
    def validate_source(cls, v: str | None) -> str | None:
        return None if not v else _check_id(v)

    @field_validator("model_override")
    @classmethod
    def validate_model_override(cls, v: str | None) -> str | None:
        # Same charset as every entity id; empty = no override, not an error
        # (the UI sends '' when the selector is back on "default").
        return None if not v else _check_id(v)

    @field_validator("sender")
    @classmethod
    def validate_sender(cls, v: str | None) -> str | None:
        # Free text from an external transport (a Telegram first_name is
        # user-chosen): keep it one collapsed line and short, so it cannot
        # smuggle extra prompt lines into the provenance marker.
        if not v:
            return None
        return " ".join(str(v).split())[:120] or None


class ChatResponse(BaseModel):
    reply: str
    # Chain-of-thought of a thinking model, split out of the reply (see
    # engine/reasoning.py). Shown collapsed in the chat and stored with the
    # turn; deliberately NOT part of `conversation` — it is never fed back to
    # the model, sent to a channel or spoken by a voice satellite.
    reasoning: str = ""
    conversation: list[ChatMessage] = []
    iterations: int = 0
    tool_results: list[dict] = []
    # Full recursive execution trace: {agent_id, model_id, iterations, reply,
    # steps:[{tool, arguments, result, result_preview, ts, sub_trace?}]}.
    # sub_trace is itself a trace (a called agent's own run), so the whole
    # multi-agent flow is captured recursively.
    trace: dict | None = None
    # How full the model's context got during this turn:
    # {window, used, reserve, fit, source, ratio, peak_used, demoted}.
    # Deliberately HERE and not inside `trace`: steps_from() persists only
    # trace["steps"], so a trace field reaches the live `done` event and then
    # vanishes on reload. Same three-file shape as `reasoning` above.
    #
    # `peak_used` and not the last call's `used`: the final iteration is the one
    # AFTER any demotion (and the forced synthesis carries no tool schemas at
    # all), so it systematically understates how close the turn came.
    context: dict | None = None


class Settings(BaseModel):
    default_model_id: str | None = None
    # Where embeddings for the semantic index come from. Two accepted values:
    # the id of a registered model (queried over its /v1/embeddings endpoint),
    # or the reserved id "local" — in-process via fastembed, no endpoint and
    # nothing to register. None = no semantic search: local_search does exactly
    # what it always did, even with fastembed installed (nothing is chosen
    # automatically; see app.engine.embedding for why).
    #
    # A named model must be LOCAL, and that is enforced where the value is USED
    # (AgentExecutor.tool_env_overrides) as well as on save. Indexing sends the
    # CONTENT of every document to the endpoint — not the query, the corpus —
    # so a remote embedder would ship the user's whole library off the machine
    # on an app whose whole point is working offline. "local" needs no such
    # policing: it cannot reach a network.
    embedding_model_id: str | None = None
    # Which registered model the generate_image tool uses. Mirrors
    # embedding_model_id — a model chosen for a purpose that is not the chat —
    # with the opposite policy on where it may live: a REMOTE one is fine here.
    # The embedder rule exists because indexing ships the CONTENT of the user's
    # documents off the machine; an image generator receives a sentence the user
    # deliberately wrote to be turned into a picture, so refusing a remote one
    # would protect nothing and would rule out the only backend some machines
    # can run. See app.engine.imagegen, which is a separate module from
    # app.engine.embedding for exactly this reason.
    image_model_id: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    llamacpp_base_url: str = "http://localhost:8080"
    # How full the context may get before the executor starts DEMOTING the
    # oldest tool results of the turn to a one-line stub (see
    # AgentExecutor._fit_context). A fraction of what the messages may cost —
    # the model's window minus the tool schemas minus the room for the answer —
    # and NOT of the raw window: deciding against the raw window is the bug the
    # `reserve=` parameter was added to fix.
    #
    # Below the threshold nothing is touched, which is the point: a short turn
    # pays nothing for this. Global rather than per-agent because the number it
    # is a fraction OF is already per-model (probed, not typed), so one setting
    # adapts by itself; and an agent-level knob nobody understands makes a turn
    # worse in silence.
    context_compact_at: float = 0.90
    # Verbose executor tracing, and the ONLY place it is switched: writes the
    # COMPLETE prompt, tool schemas and tool results of every iteration to
    # ~/myagent/logs/debug.log — full chat content on disk — so it is off by
    # default and meant to be turned on for a while, read, and turned off.
    debug: bool = False
    # Mark the HTML pages agents write as AI-generated (EU AI Act art. 50(2)):
    # file_write puts <meta name="generator" content="MyAgent — AI-generated
    # content"> into every .html file it writes. Done by the tool, not asked
    # of the model, so it holds whatever the prompt says. Off unless the
    # operator turns it on: for personal use the Act does not apply
    # (docs/COMPLIANCE.md), and a page nobody asked to change should not be.
    ai_marking: bool = False
    # Once the server is up, ask GitHub whether a newer version is there
    # (`update.sh --check`: a git fetch, nothing installed); the menu then
    # says so. Off unless turned on: nothing leaves the machine unasked.
    check_updates: bool = False
    # How THIS install introduces itself. Several MyAgent servers (the laptop,
    # the Jetson in the kitchen, the one behind the public HTTPS name) serve a
    # UI that looks identical, and the only thing telling them apart used to be
    # the address bar — which a phone hides and an installed PWA has none of.
    # The name goes into the navbar brand, the browser tab and the web-app
    # manifest; the colour paints the brand so the eye tells two tabs apart
    # before reading anything. Both empty by default: the UI then falls back to
    # the hostname, which /system/info already reports, so a fresh install is
    # still distinguishable without anyone having typed anything.
    instance_name: str = ""
    instance_color: str = ""
    # The install-wide working zone (IANA name). Empty = the machine's zone,
    # which is the honest default: on a laptop it is already right, and pinning
    # it here would only go stale when the laptop travels. Set it on a SERVER,
    # where the host zone is an accident of the image it was built from — the
    # production node runs Etc/UTC while everyone it answers is on Europe/Rome,
    # and for three hours every evening those are different dates.
    #
    # An agent may override it (Agent.timezone); this is the fallback for the
    # ones that do not care. See config.now_in_timezone for the order.
    timezone: str = ""
    # The agents' working directory (absolute path). Empty = the default under
    # MYAGENT_HOME; MYAGENT_WORKSPACE, when set, wins. See config.workspace_dir.
    workspace_dir: str = ""
    # The read-only WebDAV mount (routers/webdav.py). OFF by default: a mount
    # is a credential that outlives the page, held by every program on the PC,
    # so it is switched on when it is needed and off again. The Files page
    # carries the switch, next to the instructions.
    webdav_enabled: bool = False
    # The Piper voice that reads each language, e.g. {"it": "it_IT-paola-medium"}.
    # A language with no entry, or whose voice was deleted, is read by its
    # first installed voice (app/voices.py).
    voices: dict[str, str] = Field(default_factory=dict)
    # manage_code apply (app/tools/code_tools.py): a change over these is
    # refused. Guards against a change gone out of control, not limits on
    # what a capable model may do: settings.json only.
    code_change_max_files: int = Field(default=20, ge=1)
    code_change_max_lines: int = Field(default=1500, ge=1)
    # Minutes a change to the code stays on trial once the server is up with
    # it: not kept by then, it goes back (boot_guard.py). 0 = no deadline,
    # only the guard at boot.
    code_trial_minutes: int = Field(default=10, ge=0, le=1440)
    # No connectors_base_url / connectors_api_key any more: notify_user reaches
    # the connectors plugin in-process, so there is no URL or bearer key to
    # configure. Pydantic ignores unknown keys, so an existing settings.json
    # that still carries them loads fine — they are dropped on the next save.
