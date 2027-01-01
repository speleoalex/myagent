"""The tools a turn offers: the agent's grant, those the user lent the chat,
the device tools, the skills; and the activate_tools gate (Agent.lazy_tools).

The schemas are the fixed cost of a turn: every iteration resends the whole
array, and LLMProvider.context_state charges it twice, to `used` AND to
`reserve`. Measured over the 29 bundled tools the full schemas are 7.9k
tokens, 63% of which is `parameters` — the half that only matters at the
instant a tool is called. So the flag splits the catalogue (what I can do)
from the schema (how I call it), sends the first always and the second on
request.

It is a VISIBILITY filter and nothing else. ToolRegistry.execute is not
gated by the definitions, _granted_tools() keeps returning the full expanded
grant, and a call to a tool that is held but not yet loaded is honoured (see
_launch). A mistake here costs a round trip, never a capability.
"""
from __future__ import annotations

import copy
import json
import logging
from typing import TYPE_CHECKING

from app import skills
from app.engine import prompts, trace
from app.engine.turn.permissions import lendable
from app.engine.turn.state import TurnState
from app.engine.turn.tool_calls import ACTIVATE_TOOLS
from app.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from app.engine.device_tools import DeviceTools
    from app.engine.llm_provider import LLMProvider
    from app.models import Agent, ModelConfig

log = logging.getLogger(__name__)


class OfferedTools:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    agent: Agent
    model_config: ModelConfig
    provider: LLMProvider
    tool_registry: ToolRegistry
    external: bool
    unattended: bool
    chat_tools: list[str]
    _lent: set[str]
    device: DeviceTools | None
    _device_tools: dict[str, str | None]
    _device_of: dict
    preload_tools: set[str]
    _full_tool_defs: list[dict]
    _lazy_catalogue: list[dict]
    _lazy_active: set[str]
    _lazy_tools: set[str]
    _turn_skills: dict[str, skills.Skill]
    _lazy_dirty: bool

    async def _turn_tool_defs(self, chosen: list[dict], lent_defs: list[dict],
                              invoked: skills.Invocation | None,
                              recent_tools: list[str] | None) -> list[dict]:
        """The definitions of the tools this turn may call: the agent's own,
        the device's, the lent ones, then filtered by the lazy-tools gate."""
        # ensure_mcp() lazily connects the MCP servers this agent's tools live on:
        # discovery is async while the definition lookup below is sync. This is the
        # single funnel for every caller (streaming, non-streaming and sub-agents,
        # which run their own _run_stream_inner), and it never raises.
        await self.tool_registry.ensure_mcp(self.agent.tools)
        tool_defs = self.tool_registry.get_definitions_for_agent(self.agent.tools)
        if self.external:
            tool_defs = [d for d in tool_defs if not d.get("restore_point")]
        replaced = (set().union(*(device.replaces for device in self.devices))
                    if self.agent.device_tools else set())
        if replaced:
            # The device's own stands in for these (DeviceDeclaration.replaces).
            aside = [d["id"] for d in tool_defs if d["id"] in replaced]
            tool_defs = [d for d in tool_defs if d["id"] not in replaced]
            if aside:
                trace.log(f"  SET ASIDE for the device: {', '.join(aside)}")
        remote = self.tool_registry.remote_devices
        tool_defs += self._device_defs(await remote(self.agent) if remote else [])
        # In the turn's definitions, so _may_call lets them run. Once: an MCP
        # tool can be held through a wildcard that `held` does not expand.
        known = {d["id"] for d in tool_defs}
        tool_defs += [d for d in lent_defs if d["id"] not in known]
        # Agent.lazy_tools: the CONNECTION stays eager (ensure_mcp above runs on
        # the whole grant — a server that is down must be known now, not
        # halfway through the turn), only the VISIBILITY is deferred. Inert
        # unless the agent asked for it.
        self._lazy_begin_turn(tool_defs)
        # Never behind the gate: the user has just switched them on, and they
        # are few. A chosen tool neither held nor lent is not in the turn.
        self._lazy_tools.update(self._device_tools, (d["id"] for d in chosen))
        for skill in (invoked.skills if invoked else ()):
            # Its text is this turn's message: offered again, a small model
            # would spend a round loading it.
            self._turn_skills.pop(skill.id, None)
            added = self._lazy_activate_tools(skill.tools)
            if added:
                trace.log(f"  LAZY /{skill.id} switched on: {', '.join(added)}")
        await self._lazy_restore(tool_defs, recent_tools)
        return self._lazy_filter(tool_defs)

    async def _lend_chat_tools(self) -> tuple[list[dict], list[dict]]:
        """The tools the user switched on in this chat, and those of them the
        agent does not hold: lent for this turn, named in ``self._lent``."""
        # Never from outside: whoever writes to a bot is not necessarily the
        # owner.
        chat_tools = [] if self.external else self.chat_tools
        await self.tool_registry.ensure_mcp(chat_tools)
        chosen = self.tool_registry.get_definitions_for_agent(chat_tools)
        held = set(self.tool_registry.expand_tool_ids(self.agent.tools))
        lent_defs = [d for d in chosen if d["id"] not in held and lendable(d)]
        self._lent = {d["id"] for d in lent_defs}
        if self._lent:
            trace.log(f"  LENT by the user: {', '.join(sorted(self._lent))}")
        return chosen, lent_defs

    def _device_defs(self, remote: list) -> list[dict]:
        """The device tools this turn offers: those of the device the message
        came from and of the pages that lend theirs to it
        (Agent.device_tools), then those of the always-reachable
        devices in ``remote``, which offer them to this agent already.

        A tool of the server wins a name collision, then the first device. A
        tool that answers with a picture is offered only to a model that can
        see it, and one declared ``attended`` (it acts on a screen) only to a
        turn someone is watching."""
        self._device_tools, self._device_of = {}, {}
        vision = getattr(self.model_config, "supports_vision", True)
        own = self.devices if self.agent.device_tools else []
        defs = []
        for device in own + remote:
            for d in device.definitions():
                if (d["id"] in self._device_of
                        or self.tool_registry.get_definition(d["id"]) is not None
                        or (not vision and d["returns"] == "image")
                        or (self.unattended and d["attended"])):
                    continue
                self._device_of[d["id"]] = device
                self._device_tools[d["id"]] = d["returns"]
                defs.append(d)
        return defs

    def _lazy_begin_turn(self, full_defs: list[dict]) -> None:
        """Reset the per-turn activation state and build the catalogue.

        Called once per turn, before the first payload. Leaves the catalogue
        empty — which every other method reads as "the flag is off" — when the
        agent did not ask for it, when it holds no tools, or when the gate tool
        itself is missing from the registry."""
        self._full_tool_defs = list(full_defs)
        self._lazy_active = set()
        self._lazy_tools = set()
        self._lazy_catalogue = []
        self._lazy_dirty = False
        self._turn_skills = self.offered_skills()
        if not getattr(self.agent, "lazy_tools", False) or not full_defs:
            return
        if self.tool_registry.get_definition(ACTIVATE_TOOLS) is None:
            log.warning(
                "Agent '%s' asks for lazy tools but '%s' is not installed — "
                "sending every schema instead", self.agent.id, ACTIVATE_TOOLS)
            return
        known = {d["id"] for d in full_defs}
        catalogue = []
        for entry in self.tool_registry.activation_catalogue(self.agent.tools):
            # A skill named like a category would make one gate key mean two
            # things: the category wins, and the skill is not offered.
            self._turn_skills.pop(entry["key"], None)
            # A catalogue entry that promises a tool this turn cannot serve (an
            # MCP server that failed to connect, a disabled tool) would be a
            # dead switch, so it is dropped rather than advertised.
            ids = [t for t in entry["tool_ids"] if t in known]
            if ids:
                catalogue.append({**entry, "tool_ids": ids})
        self._lazy_catalogue = catalogue
        # Switch on whatever holds a preloaded tool, before the first payload.
        # Whole categories, because that is the only unit the filter has: asking
        # for notify_user brings its two neighbours, which is the price of the
        # guarantee and still a fraction of the full set.
        for entry in catalogue:
            if any(t in self.preload_tools for t in entry["tool_ids"]):
                self._lazy_active.add(entry["key"])

    async def _lazy_restore(self, full_defs: list[dict],
                            recent_tools: list[str] | None) -> None:
        """Switch back on the categories this chat was just using, within
        ``Agent.sticky_tools_share`` of the room the model has for messages.

        ``recent_tools`` are the tool ids of the last few turns, most recent
        first (storage.sessions.recent_tools) — handed in by whoever owns the
        session, like the two histories. Measured on the Orin, 2026-12-03: a
        Telegram chat about one subject switched `web` on at every turn, and
        each time that was a whole round with the prompt re-processed from the
        top, because the schemas sit before everything else in it.

        The budget is a SHARE, so the rule scales by itself: on a 20k window
        10 % holds `web` and `autonomy` but not the ten file tools, on 8k it
        holds one light category, on a large window all of them. Most recent
        first; a category that does not fit is skipped and an older, lighter
        one may still enter. Whatever is left out is one ``activate_tools``
        away, exactly as before — this only ever saves a round."""
        share = getattr(self.agent, "sticky_tools_share", 0)
        if not self._lazy_catalogue or not recent_tools or not share:
            return
        sent = self._lazy_filter(full_defs)
        fit = (await self.provider.context_state(
            [], ToolRegistry.to_openai_format(sent) if sent else None))["fit"]
        budget = fit * share // 100
        by_id = {d["id"]: d for d in full_defs}
        restored = []
        for tool_id in recent_tools:
            entry = next((e for e in self._lazy_catalogue
                          if e["key"] not in self._lazy_active
                          and tool_id in e["tool_ids"]), None)
            if entry is None:
                continue
            cost = self._estimate_text_tokens(json.dumps(ToolRegistry.to_openai_format(
                [by_id[t] for t in entry["tool_ids"]])))
            if cost > budget:
                continue
            budget -= cost
            self._lazy_active.add(entry["key"])
            restored.append(f"{entry['key']} ({cost})")
        if restored:
            trace.log(f"  LAZY restored from recent turns: {', '.join(restored)}"
                      f" — {budget} tokens of the share left")

    def _lazy_gate_def(self) -> dict | None:
        """The ``activate_tools`` definition for right now, or None when there
        is nothing left to switch on (at which point the payload is simply the
        full set, exactly as without the flag).

        The catalogue rides in the ``category`` parameter: the keys as an
        ``enum`` so the model cannot invent one, the descriptions in the
        parameter's own description. That placement is what makes the text
        protocol work for free — _build_tools_prompt already renders an enum as
        ``(one of: …)``. Deep-copied, like every other schema rewrite here: the
        definitions live in the registry's cache, and an enum written in place
        would follow another agent into its turn."""
        remaining = [e for e in self._lazy_catalogue
                     if e["key"] not in self._lazy_active]
        offered = list(self._turn_skills.values())
        if not remaining and not offered:
            return None
        base = self.tool_registry.get_definition(ACTIVATE_TOOLS)
        if base is None:
            return None
        td = copy.deepcopy(base)
        props = td.setdefault("parameters", {}).setdefault("properties", {})
        prop = props.get("category")
        if not isinstance(prop, dict):
            prop = {"type": "string"}
            props["category"] = prop
        prop["enum"] = [e["key"] for e in remaining] + [sk.id for sk in offered]
        # Each line leads with the tools it would switch on, and the group's
        # prose follows labelled as PURPOSE — not as a second member list. A
        # group's own description ("read, write, edit… files") tells a small
        # model nothing about WHERE write_pdf lives, and guessing a category
        # wrong costs a whole round — reported on the Orin, 2026-11-27. Ids
        # first, because the prose reads like a second, slightly different
        # enumeration; "for:" says which one is the list. The cost is about
        # fifty tokens across the whole catalogue.
        lines = [
            f"{e['key']} — tools: {', '.join(e['tool_ids'])}"
            + (f". For: {e['description']}" if e["description"] else "")
            for e in remaining
        ]
        parts = []
        if lines:
            parts.append("A category of tools, picked by what you need to DO:\n"
                         + "\n".join(lines))
        # Skills sit in the same enum, so there is ONE tool to learn. Their
        # wording asks for a match, not for a first call: the dedicated
        # use_skill tool said "call this FIRST" and Qwen3.5-4B loaded the
        # web-page skill for a Python script in 4 runs out of 4 (2026-12-03).
        if offered:
            parts.append("Or a skill: the instructions for one kind of job, "
                         "with its tools ready. Only when the request IS that "
                         "job:\n" + "\n".join(f"{sk.id} — {sk.description}"
                                               for sk in offered))
        prop["description"] = "\n".join(parts)
        return td

    def _lazy_filter(self, full_defs: list[dict]) -> list[dict]:
        """What to actually SEND: the gate plus the schemas already switched on.

        With the flag off it only adds the gate when the agent has skills. The
        gate goes first because on the first
        iteration it is the only thing the model can do."""
        if not self._lazy_catalogue:
            gate = self._lazy_gate_def()  # skills only, for an eager agent
            return [gate] + full_defs if gate is not None else full_defs
        visible: set[str] = set(self._lazy_tools)
        for entry in self._lazy_catalogue:
            if entry["key"] in self._lazy_active:
                visible.update(entry["tool_ids"])
        out = [d for d in full_defs if d["id"] in visible]
        gate = self._lazy_gate_def()
        return [gate] + out if gate is not None else out

    def _lazy_callable_defs(self, tool_defs: list[dict]) -> list[dict]:
        """Everything the model may INVOKE right now — wider than what is sent.

        The text-protocol parser and looks_like_tool_call must work off this:
        scoped to the sent list, a local model that names a tool its agent holds
        but has not loaded would have its call silently read as prose, and the
        turn would end with an apology instead of the work."""
        if not self._lazy_catalogue:
            return tool_defs
        out = list(self._full_tool_defs)
        known = {d["id"] for d in out}
        out += [d for d in tool_defs if d["id"] not in known]
        return out

    def _is_gate_call(self, tool_call: dict) -> bool:
        """True for a call to the activation gate — the one tool that is free.

        It buys the model nothing on its own, so charging it against
        max_tool_calls (5 by default) would let the flag halve an agent's real
        work."""
        if not self._lazy_catalogue and not self._turn_skills:
            return False
        return (tool_call.get("function") or {}).get("name") == ACTIVATE_TOOLS

    def activate_tool_categories(self, keys: list[str]) -> tuple[list[str], list[str]]:
        """Switch categories on for the rest of this turn.

        Returns (newly activated keys, unknown keys). Public because the
        ``activate_tools`` handler is the caller — internal handlers receive
        ``executor=self`` and this is the state they mutate."""
        activated: list[str] = []
        unknown: list[str] = []
        by_key = {e["key"]: e for e in self._lazy_catalogue}
        for key in keys:
            key = (key or "").strip()
            if not key:
                continue
            if key not in by_key:
                unknown.append(key)
                continue
            if key in self._lazy_active:
                continue
            self._lazy_active.add(key)
            activated.append(key)
        if activated:
            self._lazy_dirty = True
        return activated, unknown

    def _lazy_activate_tools(self, tool_ids) -> list[str]:
        """Switch single tools on for the rest of this turn, without the rest
        of their category: a skill names the three file tools it needs, and
        the other seven (2k tokens with make_chart and write_pdf) would only
        weigh on every following request. Returns the ids that were not
        visible yet; a tool in no category (or already on) is skipped."""
        visible = {d["id"] for d in self._lazy_filter(self._full_tool_defs)}
        held = {t for e in self._lazy_catalogue for t in e["tool_ids"]}
        added = [t for t in dict.fromkeys(tool_ids) if t in held and t not in visible]
        if added:
            self._lazy_tools.update(added)
            self._lazy_dirty = True
        return added

    def lazy_tool_names(self, keys: list[str]) -> list[str]:
        """The tool ids the given catalogue keys make callable."""
        by_key = {e["key"]: e for e in self._lazy_catalogue}
        out: list[str] = []
        for key in keys:
            for tid in (by_key.get(key) or {}).get("tool_ids", []):
                if tid not in out:
                    out.append(tid)
        return out

    def lazy_catalogue_keys(self) -> list[str]:
        """Every key the gate accepts, activated or not (for an error
        message): the categories, then the skills."""
        return [e["key"] for e in self._lazy_catalogue] + list(self._turn_skills)

    def delegation_target(self, key: str) -> str | None:
        """``key`` when it is the id of an agent this one may delegate to and
        call_agent is one gate key away, else None. A model told to send
        code to 'coder' asked the gate for 'coder' in 4 runs out of 4 on
        Qwen3.5-4B (2026-12-03), then answered without delegating."""
        if key not in self.lazy_catalogue_keys() and any(
                e["key"] == "call_agent" for e in self._lazy_catalogue) and any(
                a.get("id") == key for a in self._delegation_targets()):
            return key
        return None

    def turn_skill(self, key: str) -> skills.Skill | None:
        """The skill a gate key names, or None when it is a category."""
        return self._turn_skills.get(key)

    def _lazy_autoload(self, tool_id: str) -> list[str]:
        """Safety net: switch on whatever a tool needs to be visible.

        Called on the way into every execution. A model that names a tool it
        holds gets it run, activated or not — this is what keeps a missed
        activation a round trip rather than a failure, and it is REQUIRED in
        text mode, where _parse_text_tool_calls works off the full grant.
        Returns the keys it had to turn on (empty when nothing was needed)."""
        if not self._lazy_catalogue or tool_id in self._lazy_tools:
            return []
        needed = [e["key"] for e in self._lazy_catalogue
                  if e["key"] not in self._lazy_active and tool_id in e["tool_ids"]]
        if needed:
            self.activate_tool_categories(needed)
            trace.log(f"  LAZY autoload for {tool_id}: {', '.join(needed)}")
        return needed

    def _load_activated_tools(self, turn: TurnState, tool_calls: list[dict]) -> None:
        """After a round that switched tools on, the payload carries their
        schemas."""
        # Something was switched on this round: rebuild the payload so the
        # next call carries the schemas that just became visible.
        # _prepare_turn is called whole (by _retool) rather than reproduced:
        # it is the single place where the enum rewrites, the system suffix
        # and to_openai_format compose, and a second copy of that order
        # would drift. Its other arguments are turn constants, so the
        # rebuilt prompt differs from the first one only in its tool list.
        if not self._lazy_dirty:
            return
        self._lazy_dirty = False
        rebuilt = self._lazy_filter(self._full_tool_defs)
        if turn.delivery_round:
            rebuilt = self._delivery_defs(rebuilt, turn.delivery_tool)
        self._retool(turn, rebuilt)
        trace.log(
            f"  LAZY activated: {', '.join(sorted(self._lazy_active | self._lazy_tools))}"
            f" -> {len(turn.tool_defs)} schema(s) now visible")
        # A round spent only on switching tools on did no work, so it is
        # not charged. Bounded by construction: the active set only
        # grows, so this can happen at most once per catalogue entry.
        if all(self._is_gate_call(tc) for tc in tool_calls):
            turn.iterations -= 1

    def offered_skills(self) -> dict[str, skills.Skill]:
        """The skills this agent may load through the activate_tools gate:
        those whose tools it holds (the full grant, so lazy tools change
        nothing), minus the pinned ones, which are already in its prompt, and
        those only the user starts. A skill's ``agent`` does not count here:
        it says where the USER's invocation runs, and an agent the owner gave
        the same tools finds the same instructions."""
        pinned = set(getattr(self.agent, "skills", None) or [])
        return {s.id: s for s in skills.skills_for(self._granted_tools())
                if s.id not in pinned and s.model_invocable}

    def load_skill(self, skill: skills.Skill) -> str | None:
        """What the gate returns for ``skill``: its instructions and the tools
        now ready, or None when its file cannot be read. With lazy tools it
        switches those tools on one by one, not their whole categories, so the
        next payload carries just those schemas."""
        body = skills.body(skill)
        if body is None:
            return None
        added = self._lazy_activate_tools(skill.tools)
        if added:
            trace.log(f"  LAZY skill '{skill.id}' switched on: {', '.join(added)}")
        ready = prompts.SKILL_TOOLS_NOTE.format(tools=", ".join(skill.tools)) \
            if skill.tools else ""
        return body + self._skill_files_note(skill) + ready

    @staticmethod
    def _skill_files_note(skill: skills.Skill) -> str:
        files = skills.extra_files(skill)
        if not files:
            return ""
        return prompts.SKILL_FILES_NOTE.format(dir=skill.dir, files=", ".join(files))
