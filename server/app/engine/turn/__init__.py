"""One agent turn, one module per part of it.

``AgentExecutor`` (``app/engine/executor.py``) runs the turn; what each part of
the turn does lives here:

- ``attachments``: the attachments of a user turn: files in the workspace, the
  user message's content.
- ``context_fit``: in-turn demotion of tool results when the context fills up.
- ``earlier_turns``: the system prompt's sections about earlier turns (memory,
  sub-agents' replies, tool results).
- ``history``: the conversation history, what of it fits and what is
  dialogue.
- ``limits``: the turn's limits: call and iteration budget, delivery round,
  countdown, forced answer.
- ``loop``: the agent loop of a turn: control flow, opening, reply, closing.
- ``offered_tools``: the tools a turn offers: grant, lent, device, skills, and the
  activate_tools gate.
- ``permissions``: who may call what (grants, lending, delegation,
  scheduling, invoked skills).
- ``state``: ``TurnState`` and ``ModelReply``, what one turn carries from phase
  to phase.
- ``system_prompt``: the system prompt: tool instructions, agent directory, targets
  of the scheduling and notification tools, skills, date, attachments.
- ``text_calls``: tool calls written in a reply's text.
- ``tool_calls``: the shape of a tool call, a call that did not
  parse, repeated calls.
- ``tool_round``: running the tool calls of a round: launch, sub-agents, trace
  steps, results handed back, tool environment.
"""
