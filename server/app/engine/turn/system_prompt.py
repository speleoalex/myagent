"""The system prompt of a turn: the agent's own prompt, the text-protocol
tool instructions, the directory of agents it may delegate to, the targets of
its scheduling and notification tools, its skills, the date, the attachments
manifest. The sections about earlier turns are in earlier_turns.py.
"""
from __future__ import annotations

import copy
import json
import logging
import os
from typing import TYPE_CHECKING

from app import config, skills
from app.engine import imagegen, prompts
from app.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from app.engine.llm_provider import LLMProvider
    from app.models import Agent, ModelConfig

log = logging.getLogger(__name__)


# How many of a delegatable agent's tools the "Available Agents" directory names
# before summarizing the rest. An MCP wildcard (mcp:<server>/*) can expand to
# dozens, and this block goes into a router agent's prompt on every single turn.
_DIRECTORY_TOOLS_PER_AGENT = 12

# How many contact names notify_user's 'to' parameter lists as an enum. Above this
# the enum is dropped entirely and the model goes back to discovering names from the
# tool's error, which lists candidates too: the text protocol renders an enum
# truncated to 20 values with no sign that it was cut (see _build_tools_prompt), and
# a silently shortened address book is worse than none — the missing name is
# unaskable rather than merely unknown.
_NOTIFY_TARGETS_MAX = 20

# The tools about an agent's own schedule, and therefore the ones that gain an
# ``agent_id`` parameter when Agent.schedule_others is on. Their tool.json says
# "your own": _with_scheduling_targets amends the description in the same pass
# that adds the parameter, so the schema and the prose can never disagree.
_SCHEDULING_TOOLS = ("manage_tasks", "autonomy_control")


def _need_met(need: str, agent: dict) -> bool:
    """Whether the setup a tool declares in tool.json ``needs`` is in place.

    Without it the tool can only answer ERROR, so it is no capability to route
    on (measured on a fresh install: "who was Leonardo da Vinci" went to the
    librarian, which spent five calls and 66 s on an empty library). The
    agent's OWN turn still gets the tool: its error says what to set up. An
    unknown need never hides a tool, a typo must not make one vanish."""
    if need == "library":
        # local_search/local_read search the agent's folder before the library.
        folder = agent.get("folder")
        if isinstance(folder, dict) and folder.get("path"):
            return True
        try:
            with os.scandir(config.LIBRARY_DIR) as entries:
                return any(not e.name.startswith(".") for e in entries)
        except OSError:
            return False
    if need == "image_model":
        return bool(imagegen.image_model_id())
    return True


def directory_entry(a: dict, tool_registry: ToolRegistry) -> str | None:
    """One ``- {id}: {desc} [tools: ...]`` line for a raw agent dict — shared
    by the delegation directory (_build_agents_directory) and the auto-route
    classifier (engine.agent_router), so the two never describe the same agent
    differently. Tool resolution goes through ``get_definitions_for_agent()``,
    the same call the agent's own turn uses: disabled or uninstalled tools drop
    out, and MCP wildcards are expanded — a tool the agent cannot actually run
    is not a capability. Nor is one whose ``needs`` is unmet (_need_met), and
    an agent left with none of its tools for that reason is no target at all:
    None, and both callers leave it out."""
    desc = a.get("description") or a.get("name", "")
    declared = a.get("tools") or []
    resolved = tool_registry.get_definitions_for_agent(declared)
    defs = [d for d in resolved if _need_met(d.get("needs", ""), a)]
    if resolved and not defs:
        return None
    if defs:
        # Capped: one MCP wildcard can expand to dozens of tools.
        # The reader only needs enough to choose an agent.
        shown = [d["id"] for d in defs[:_DIRECTORY_TOOLS_PER_AGENT]]
        extra = len(defs) - len(shown)
        can = ", ".join(shown) + (f", +{extra} more" if extra > 0 else "")
    elif declared:
        # Declared but unresolvable: an MCP server that is down, or a
        # deleted tool folder. Say so instead of claiming it has none.
        can = "none reachable right now"
    else:
        can = "no tools — answers from its own model"
    return f"- {a['id']}: {desc} [tools: {can}]"


class SystemPrompt:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    agent: Agent
    model_config: ModelConfig
    provider: LLMProvider
    tool_registry: ToolRegistry
    spoken: bool
    _system_suffix: str

    def _prepare_turn(self, tool_defs: list[dict], attachments: list[dict] | None,
                      memory_context: list | None = None,
                      transcribed: bool = False,
                      foreign_context: str | None = None):
        """Return (system_content, tool_defs, openai_tools) for this turn.

        When the user attaches files, append a manifest so the model knows what
        it received, which items are inline vs available only as a workspace file
        (with its `path`, to hand to document_extract), and — for router agents —
        how to forward them to a sub-agent by index."""
        if tool_defs and any(d["id"] == "call_agent" for d in tool_defs):
            tool_defs = self._with_delegation_targets(tool_defs)
        if tool_defs and any(d["id"] == "notify_user" for d in tool_defs):
            tool_defs = self._with_notify_targets(tool_defs)
        if tool_defs and getattr(self.agent, "schedule_others", False) \
                and any(d["id"] in _SCHEDULING_TOOLS for d in tool_defs):
            tool_defs = self._with_scheduling_targets(tool_defs)
        openai_tools = ToolRegistry.to_openai_format(tool_defs) if tool_defs else None
        # Turn-scoped additions (memory digest, attachments manifest) are kept
        # as a suffix on self too: the no-tools fallback rebuilds the system
        # prompt mid-loop from _system_prompt_with_tools alone and would
        # otherwise silently drop them (llama.cpp starts in that mode).
        # Date first: it is the most STABLE thing in the suffix (one string for
        # a whole day), and the prompt cache only keeps what precedes the first
        # change. Behind the memory digest it would be re-processed every turn
        # for nothing.
        # Pinned skills before the date: they change only when a SKILL.md
        # does, the date once a day, so this order keeps more of it cached.
        suffix = self._build_skills_section()
        suffix += self._build_now_section()
        suffix += self._build_memory_section(memory_context)
        suffix += self._build_findings_section()
        suffix += self._build_tool_results_section()
        has_attachment = bool(attachments) and any(
            (a or {}).get("data") or (a or {}).get("path") for a in attachments
        )
        if has_attachment:
            suffix += self._build_attachments_manifest(attachments)
        if transcribed:
            suffix += prompts.SECTION_VOICE
            # Only reachable with supports_audio: otherwise _run_stream_inner
            # took the recording out of the turn.
            if any((a or {}).get("kind") == "audio" for a in attachments or []):
                suffix += prompts.VOICE_RECORDING_NOTE
        if self.spoken:
            suffix += prompts.SECTION_SPOKEN
        if foreign_context:
            suffix += prompts.SECTION_FOREIGN_HISTORY.format(
                transcript=foreign_context)
        self._system_suffix = suffix
        system_content = self._system_prompt_with_tools(tool_defs) + suffix
        return system_content, tool_defs, openai_tools

    def _system_prompt_with_tools(self, tool_defs: list[dict]) -> str:
        """Return the system prompt, appending the text-protocol tool
        instructions ONLY when this run uses the text protocol
        (supports_tools is False). In native/auto mode the `tools` payload is
        the tool documentation — injecting the JSON instructions on top made
        models emit JSON as prose (double protocol) and cost ~650 tokens per
        turn. A server that accepts `tools` but never calls one is handled by
        the per-model override (ModelConfig.supports_tools = False)."""
        prompt = self.agent.system_prompt
        # Inject agent directory if agent can call other agents
        if "call_agent" in self._granted_tools():
            prompt += self._build_agents_directory()
        if tool_defs and self.provider.supports_tools is False:
            prompt += self._build_tools_prompt(tool_defs)
        return prompt

    @staticmethod
    def _build_tools_prompt(tool_defs: list[dict]) -> str:
        """Build a text description of available tools for models that don't
        support native tool calling. Instructs the model to respond with JSON."""
        if not tool_defs:
            return ""
        lines = [
            prompts.SECTION_TOOLS + prompts.TOOLS_PROTOCOL
        ]
        for td in tool_defs:
            schema = td.get("parameters", {})
            params = schema.get("properties", {})
            required = set(schema.get("required", []))
            parts = []
            for pname, pinfo in params.items():
                opt = "" if pname in required else ", optional"
                desc = pinfo.get("description", "")
                # Enums are constraints the model must see in text mode (the
                # native path carries them in the schema itself).
                if isinstance(pinfo.get("enum"), list) and pinfo["enum"]:
                    values = "|".join(str(v) for v in pinfo["enum"][:20])
                    desc = (desc + " " if desc else "") + f"(one of: {values})"
                items_enum = (pinfo.get("items") or {}).get("enum")
                if isinstance(items_enum, list) and items_enum:
                    values = "|".join(str(v) for v in items_enum[:20])
                    desc = (desc + " " if desc else "") + f"(any of: {values})"
                parts.append(f'{pname} ({pinfo.get("type", "string")}{opt}): {desc}')
            params_desc = ", ".join(parts)
            # Concrete example using this tool's real parameter names so small
            # models don't copy a generic placeholder key like "param".
            example_keys = list(required) or list(params.keys())[:1]
            example_args = {k: "..." for k in example_keys}
            example = json.dumps({"name": td["id"], "arguments": example_args}, ensure_ascii=False)
            lines.append(
                f"- **{td['id']}**: {td.get('description', '')}. "
                f"Parameters: {params_desc}\n  Example: {example}"
            )
        return "\n".join(lines)

    def _build_agents_directory(self) -> str:
        """Compact directory of the agents this one may call: one line per
        agent — description + tool ids, nothing else. An agent can only act
        through the tools it holds, so that list is the part of "what it can
        do" the caller can rely on (a description is hand-written and may be
        vague, stale or empty). Line formatting (including tool resolution)
        lives in the module-level ``directory_entry``, shared with the
        auto-route classifier. This block lands in the router's prompt on
        every turn, so it stays as small as it can be."""
        entries = [directory_entry(a, self.tool_registry)
                   for a in self._delegation_targets()]  # never None here
        if not entries:
            return ""
        return "\n".join([
            prompts.SECTION_AGENTS.rstrip("\n"),
            prompts.AGENTS_PREAMBLE,
            *entries,
        ])

    def _with_delegation_targets(self, tool_defs: list[dict]) -> list[dict]:
        """Pin call_agent's ``agent_id`` to the ids this agent may reach.

        The prompt directory is advisory; constraining the schema is what keeps a
        model from inventing an id and burning an iteration on "agent not found".
        Definitions are cached by the registry, so the entry is deep-copied."""
        ids = sorted(a["id"] for a in self._delegation_targets())
        if not ids:
            return tool_defs
        out = []
        for td in tool_defs:
            if td.get("id") != "call_agent":
                out.append(td)
                continue
            td = copy.deepcopy(td)
            props = td.get("parameters", {}).get("properties", {})
            prop = props.get("agent_id")
            if isinstance(prop, dict):
                prop["enum"] = ids
                # The ids live in the enum and in the Available Agents block —
                # repeating them here would be a third copy on every turn.
                prop["description"] = "Agent to call (see Available Agents)"
            if self.may_background():
                props["background"] = {
                    "type": "boolean",
                    "description": "true for a long task: returns at once, the result arrives later"}
            out.append(td)
        return out

    def _with_scheduling_targets(self, tool_defs: list[dict]) -> list[dict]:
        """Add the optional ``agent_id`` to manage_tasks / autonomy_control when
        this agent may act on others, pinned to the ids it may reach.

        The parameter is INJECTED rather than declared in tool.json: without the
        grant the schema must not even mention it, or every agent would be told
        about a capability its handler refuses — and a small model reads a
        parameter as an invitation. With the grant, the enum is what keeps it from
        inventing an id, exactly as for call_agent. Definitions are cached by the
        registry, so each entry is deep-copied before it is touched."""
        ids = self.scheduling_target_ids()
        if not ids:
            return tool_defs
        out = []
        for td in tool_defs:
            if td.get("id") not in _SCHEDULING_TOOLS:
                out.append(td)
                continue
            td = copy.deepcopy(td)
            props = td.setdefault("parameters", {}).setdefault("properties", {})
            props["agent_id"] = {
                "type": "string",
                "enum": ids,
                # What it is FOR, first, and the trigger phrase second. Measured
                # with a local model: a description opening with "Omit to act on
                # yourself" got exactly that — asked to "schedule X for agent
                # worker" it dropped the parameter and created the task on itself,
                # then reported success. A small model acts on the head of a
                # sentence, so the condition has to come before the exception.
                "description": "Which agent this call is about. Required whenever "
                               "the request names another agent ('schedule … for "
                               "agent X'); leave it out only when the request is "
                               "about yourself.",
            }
            # The tool.json prose says "your own"; left alone it contradicts the
            # parameter that was just added.
            td["description"] = (td.get("description", "").rstrip()
                                 + " If the request names another agent, pass its "
                                   "id as agent_id — without it this acts on you.")
            out.append(td)
        return out

    def _with_notify_targets(self, tool_defs: list[dict]) -> list[dict]:
        """Pin notify_user's ``to`` to the names in the address book.

        Same trade as ``_with_delegation_targets``: a handful of names in the schema
        costs ~15 tokens and lands the message in one call, where the alternatives
        cost more. A separate "list the contacts" tool would carry its own
        definition in every payload — more tokens than the enum it replaces — plus
        an iteration a small model tends to skip; a prompt section costs more than
        the enum for the same names and constrains nothing.

        The names come from a plugin, through the registry, and may be absent: no
        contacts (or too many) leaves the schema exactly as it is, and the tool's
        error still lists candidates. Definitions are cached by the registry, so the
        entry is deep-copied before it is touched.
        """
        provider = getattr(self.tool_registry, "notify_targets", None)
        if provider is None:
            return tool_defs
        targets = provider() or {}
        names = [n for n in (targets.get("contacts") or []) if n]
        channels = [c for c in (targets.get("channels") or []) if c]
        if not names or len(names) > _NOTIFY_TARGETS_MAX:
            names = []
        if not names and not channels:
            return tool_defs
        # Broadcast last: given a list, a small model reaches for the first value,
        # and "tell everyone" is the one choice that must be asked for.
        broadcast = targets.get("broadcast") or ""
        if names and broadcast and len(names) > 1:
            names = [*names, broadcast]
        out = []
        for td in tool_defs:
            if td.get("id") != "notify_user":
                out.append(td)
                continue
            td = copy.deepcopy(td)
            props = td.get("parameters", {}).get("properties", {})
            to = props.get("to")
            if names and isinstance(to, dict):
                # On the elements when 'to' is a list; on 'to' itself when an
                # older user-layer tool.json still declares a string.
                items = to.get("items") if to.get("type") == "array" else None
                (items if isinstance(items, dict) else to)["enum"] = names
            if channels and isinstance(props.get("channel"), dict):
                props["channel"]["enum"] = channels
            out.append(td)
        return out

    def _build_skills_section(self) -> str:
        """The body of every skill pinned to the agent (app/skills.py). Empty
        when there is none, so the prompt stays byte for byte what it was.
        The skills that are not pinned are not here: they are offered by the
        activate_tools gate (_lazy_gate_def).

        Pinned skills are injected even when the agent lacks a tool they rely
        on (the agent list warns about it); one that is missing or over the
        size cap is skipped and logged, never cut."""
        found = skills.load_skills()
        out = ""
        for sid in dict.fromkeys(getattr(self.agent, "skills", None) or []):
            skill = found.get(sid)
            if skill and not skill.model_invocable:
                log.warning("Agent '%s': pinned skill '%s' is started only by the "
                            "user, not injected", self.agent.id, sid)
                continue
            body = skills.pinned_body(skill) if skill else None
            if body is None:
                log.warning("Agent '%s': pinned skill '%s' %s, not injected",
                            self.agent.id, sid,
                            "is too large" if skill else "does not exist")
                continue
            out += (prompts.SECTION_PINNED_SKILL.format(id=sid)
                    + prompts.PINNED_SKILL_NOTE + body
                    + self._skill_files_note(skill))
        return out

    def _build_now_section(self) -> str:
        """The '## Today is <date>' line. Empty unless the agent opted in.

        Resolved HERE and not once at startup because a long-lived server
        crosses midnight: a date computed at import time is wrong for every
        turn after the first day, and wrong in the one way nobody checks.

        The clock line is a separate opt-in on purpose. It is not extra prose
        under the same switch: the date is identical for a whole day, so the
        cached prefix survives, while the time differs every turn and costs a
        full re-process of the prompt. Agents that only need to say which day
        it is must not pay that.

        The zone is the agent's own, falling back to the install's and then to
        the machine's (config.now_in_timezone). A server's host zone is an
        accident of the image it was built from: injecting the host date on a
        UTC box would hand an Italian team yesterday's date every evening after
        22:00 — the exact failure this block exists to prevent, moved three
        hours instead of removed.
        """
        if not getattr(self.agent, "date_in_prompt", False):
            return ""
        now = config.now_in_timezone(getattr(self.agent, "timezone", ""))
        lines = [prompts.NOW_DATE.format(
            date=now.strftime("%Y-%m-%d"), weekday=now.strftime("%A"))]
        if getattr(self.agent, "time_in_prompt", False):
            lines.append(prompts.NOW_TIME.format(
                time=now.strftime("%H:%M"), tz=now.strftime("%Z") or now.strftime("%z")))
        return prompts.SECTION_NOW + "\n".join(lines)

    def _build_attachments_manifest(self, attachments: list[dict]) -> str:
        """List this turn's attachments with index, kind, name and workspace
        PATH, plus how to reach each: read inline (if it was sent inline), read
        the file via a tool (document_extract on its path), or forward to a
        sub-agent by index (call_agent's attachment_indices)."""
        vision = getattr(self.model_config, "supports_vision", True)
        audio_ok = getattr(self.model_config, "supports_audio", False)
        granted = self._granted_tools()
        has_extract = "document_extract" in granted
        has_call = "call_agent" in granted

        hints = ["Items marked 'inline' are already included in the message — "
                 "read them directly."]
        if has_extract:
            hints.append("For an item marked 'file only' (audio, PDF, a binary "
                         "document, or an image you can't see), call `document_extract` "
                         "with its `path` to get the text or transcription.")
        if has_call:
            hints.append("You may forward one or more items to a sub-agent via "
                         "call_agent's `attachment_indices` (0-based), e.g. attachment_indices=[0].")

        lines = [prompts.SECTION_ATTACHMENTS,
                 "The user attached the item(s) below. " + " ".join(hints)]
        for i, a in enumerate(attachments or []):
            a = a or {}
            kind = a.get("kind") or "file"
            name = a.get("name") or "unnamed"
            path = a.get("path")
            inlined = (
                (kind == "image" and vision)
                or (kind == "audio" and audio_ok)
                or kind == "text"
            )
            tag = "inline" if inlined else "file only"
            extra = f" — path: {path}" if path else ""
            lines.append(f"- [{i}] {kind}: {name} ({tag}){extra}")
        return "\n".join(lines)
