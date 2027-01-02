"""Every string the engine injects into a model's context, in one place.

Two different kinds of thing live here, for two different reasons.

**Section headers** (``## Available Tools``, ``## Memory``, …). The system prompt
is assembled from the agent's own text plus up to four generated blocks, built by
different methods in different files. Keeping the headers together is what makes
the resulting prompt reviewable as a whole (the assembly order lives in the
executor: _system_prompt_with_tools, then _prepare_turn).

**Scaffolding markers** — and these are load-bearing, not cosmetic. Text-protocol
turns are stitched with literal markers (``TOOL RESULTS:``, ``(used tool: …)``)
that are WRITTEN in one place and MATCHED in two others: history injection drops
them so the model stops mimicking the format, and the session-rewind endpoint
counts real user turns around them. They used to be duplicated string literals at
six sites; editing one and missing a matcher silently poisons every later turn's
history and mis-cuts a rewind, with no error anywhere. So: one definition, and the
matchers import it.

``LEGACY_*`` entries are wordings no longer produced. They stay because sessions
stored before the change are still on disk and must keep filtering cleanly —
append here when you reword a marker, never edit in place.
"""

# --- Scaffolding markers -------------------------------------------------
# Written by the executor's text-protocol path, matched by
# is_scaffolding_message() and by _is_marker_only().

TOOL_RESULTS_PREFIX = "TOOL RESULTS:"
USED_TOOL_PREFIX = "(used tool:"
UNPARSED_CALL_PREFIX = "(tool call:"
MALFORMED_PREFIX = "MALFORMED TOOL CALL"

#: Assistant-turn prefixes that mark plumbing rather than a reply.
ASSISTANT_MARKER_PREFIXES = (USED_TOOL_PREFIX, UNPARSED_CALL_PREFIX)

#: Written by LLMProvider._sanitize_messages when an endpoint rejects `tools`
#: and the in-flight payload must be flattened to plain text. Not "legacy":
#: still produced today — but only inside a single request's payload, so the
#: history matcher treats it like the legacy wordings below. It marks the CALL
#: only: the sanitizer puts the RESULT in the user message that follows, under
#: TOOL_RESULTS_PREFIX, because a run of consecutive assistant messages is
#: rejected by llama.cpp (and read as a prefill to continue when there is one).
SANITIZED_TOOL_PREFIX = "[Called tool"

#: Earlier assistant wordings, kept so already-stored sessions stay clean
#: (SANITIZED_TOOL_PREFIX doubles as one: old versions did store it).
LEGACY_ASSISTANT_PREFIXES = (SANITIZED_TOOL_PREFIX,)

#: Earlier user-turn wordings, matched as substrings rather than prefixes.
LEGACY_USER_SUBSTRINGS = (
    "Do NOT call any more tools",
    "reply with ONLY the next tool-call JSON",
)


# --- Turn stitching (text protocol only) ---------------------------------

#: Handed back as a user turn after tools ran, when the provider has no native
#: tool calling. Ends with a decision, because the alternative — a bare results
#: dump — makes small models restate the results as their answer.
TOOL_RESULTS_NUDGE = (
    "\n\nNow decide: if these results do NOT fully cover the user's request, "
    "reply with ONLY the next tool call's JSON; if they do, write the final "
    "answer in the user's language using them. Never repeat these lines."
)

#: Forced final-answer pass: some local models keep re-emitting the same tool
#: call after a result instead of answering, which would leave the turn with the
#: bare "(used tool: …)" marker as its reply.
FORCE_ANSWER = (
    "Now write the final answer to the user's request using ONLY the information "
    "from the tool results above. Reply in the user's language as normal prose. "
    "Do NOT output JSON and do NOT call any tool."
)

#: Every tool call in a round was one already made this turn, and the model
#: offered no prose beside them. The dedup drops those calls, so without this the
#: turn ends with an EMPTY assistant message and the forced synthesis writes an
#: apology instead of an answer — punishing the model for a decision we made.
#: Named separately from FORCE_ANSWER because it must also license a DIFFERENT
#: call: repeating is the wrong move, but so is giving up.
REPEATED_CALLS = (
    "Those tool calls were already made earlier in this turn and their results "
    "are above — running them again would return the same thing. Either write the "
    "final answer from what you already have, or call something DIFFERENT (other "
    "search terms, another document). Do not repeat a call you have already made."
)

#: Heads the user turn that carries the pictures this round's tools returned:
#: a `tool` message cannot hold one.
TOOL_IMAGES = "Picture returned by the tool:"

#: Appended to a tool result once the same tool has been called this many times
#: in one turn. Not a block — the tool still runs — because "keep paging" is
#: sometimes right; it is the model's own count that it cannot otherwise see.
REPEATED_TOOL_NOTE = (
    "\n\n[you have called {tool} {n} times in this turn. If the answer is not in "
    "what came back, change approach — different search terms or a different "
    "document — rather than continuing.]"
)

#: REPEATED_TOOL_NOTE for a search whose results are opened by another tool
#: (`read_with` in its tool.json) when none has been opened yet. Measured on the
#: 4B, 2026-12-19: told "different search terms" at the third local_search, it
#: searched 12 and 15 times with ever longer queries and never opened a result,
#: although the right articles were in the first one.
UNREAD_RESULTS_NOTE = (
    "\n\n[you have called {tool} {n} times in this turn and opened none of its "
    "results. Open the most relevant one with {reader} before searching again.]"
)

#: On a FAILED call that passed an id listed this turn by a `read_with` tool,
#: or a piece of one. Measured on the 4B, 2026-12-20: ids shaped like paths
#: (`p/library-speleo/guide.pdf#5`) went to a file reader as a file in 4 of
#: 8 runs, and to local_search as its folder, and the document was never read.
LISTED_ID_NOTE = (
    "\n\n[{value} is from a {tool} result, not a path. Open it with {reader}, "
    "id \"{id}\".]"
)

#: Shown to the USER (not the model) the first time a turn has to compress its
#: older tool results to stay inside the window. Every cap in this codebase
#: declares itself, and this one explains something the reader can otherwise only
#: guess at: why the answer got thinner as the turn went on.
CONTEXT_COMPACTED_NOTICE = (
    "The context window ({window} tokens) filled up: the oldest tool results of "
    "this turn were shortened to make room. The agent can re-read them if it "
    "needs to. A larger window, or a more specific question, avoids it."
)

#: Text-protocol recovery: the reply meant to be a tool call but did not parse.
MALFORMED_CALL = (
    "MALFORMED TOOL CALL: that JSON did not parse, so nothing ran. Send the call "
    "again as ONE JSON object and nothing else, and do NOT use any double quote "
    "inside a value — drop them or use 'single quotes': "
    "{\"name\": \"<tool>\", \"arguments\": {...}}. "
    "If you meant to answer the user, write plain prose with no JSON at all."
)

#: Unattended turn that spent its whole tool budget before delivering. The
#: reply of a wake is only logged, so a forced answer here would reach nobody;
#: this buys one more round with notify_user as the only tool. The two
#: instructions that matter: deliver what there IS (a partial report beats
#: none), and say what is missing rather than pretend.
#:
#: The opening is deliberately NEUTRAL — "this turn is over", not "the budget is
#: exhausted" — because the same round is opened by two different cuts (calls
#: spent, or the last iteration reached) and the instruction is identical for
#: both. Naming the wrong one is not harmless: an agent told "budget" reported
#: that to its user while the actual limit was the iteration cap.
DELIVERY_ROUND = (
    "THIS TURN IS OVER: that call was not run and no other tool will run in it, "
    "with ONE exception: notify_user. Nobody reads this reply, so "
    "deliver NOW, with notify_user, what you have gathered so far — the findings "
    "or the partial report, plus one line naming what could not be completed and "
    "why (the tool budget ran out). One call per recipient. Do not call anything "
    "else. If everything was already delivered, just summarise what you did."
)

#: Attended turn of an agent holding write_pdf, out of budget. The forced reply
#: reaches the user either way; what it cannot be is the document they asked
#: for. A model that was not asked for one just answers, and the turn ends
#: exactly as a forced answer would.
DOCUMENT_ROUND = (
    "THIS TURN IS OVER: that call was not run and no other tool will run in it, "
    "with ONE exception: write_pdf. Answer NOW with what you have "
    "gathered so far. If the user asked for a PDF, a report or a document, do "
    "not answer in prose: call write_pdf with the whole document in Markdown, "
    "stating in it what is missing rather than inventing it. Otherwise just "
    "write your answer. Do not call anything else."
)

#: Attended turn of an agent holding a write tool that is NOT write_pdf, out of
#: budget. Same reserved round as DOCUMENT_ROUND, different artifact: the file
#: the user asked for. Observed on the Orin, 2026-11-27 (agent
#: `assistente-alessandro`, deepseek-v4.1-flash): a turn spent its 20 calls
#: reading medical records, had the whole `todo.md` in its head, and could not
#: write it — the round existed, but only for two hardcoded tools.
#:
#: "If the target path is already known" and not "if the work belongs in a
#: file": with the budget at zero the model cannot go looking for the path, and
#: a turn that guesses one writes the file where nobody will find it. The model
#: that reported the bug said it had no criterion for "belongs in a file" and
#: stalled on it when asked to review this wording.
SAVE_ROUND = (
    "THIS TURN IS OVER: that call was not run and no other tool will run in it, "
    "with ONE exception: {tool}. Answer NOW with what you have "
    "gathered so far. If the target path is already known from earlier in this "
    "chat, write the file NOW with {tool}, stating in it what is missing rather "
    "than inventing it. Otherwise answer in chat. Use {tool} at most once — do "
    "not call anything else."
)

#: The countdown a turn never sees by itself: how many calls are left. Emitted
#: on the last tool result of a round once few remain, because finding out at
#: zero is how a turn spends its whole budget exploring and arrives at the
#: delivery with nothing left. The reserve clause NAMES the tool: the agent that
#: reported the bug (deepseek-v4.1-flash on the Orin, 2026-11-27) said that
#: reading "keep one for the delivery" without knowing which tool it is makes it
#: spend a call asking itself. The older wording also said "keep one" and "at
#: zero it still runs", which cancel each other out.
BUDGET_WARNING = "\n\n[tool budget: {left} of {total} tool calls left in this turn."
BUDGET_WARNING_RESERVE = (
    " At zero only {tool} still runs, to deliver. Spend these on what the "
    "answer still needs.]"
)
BUDGET_WARNING_NO_RESERVE = (
    " At zero the turn is cut and further calls are refused. Spend them on "
    "what the answer still needs.]"
)

#: Where the notes about the TURN start in a stored result: the calls repeated,
#: the budget left. True of the turn that got them and of no later one.
TURN_NOTE_STARTS = tuple(note.split("{")[0] for note in (REPEATED_TOOL_NOTE, BUDGET_WARNING))

#: Attended turn that runs out of budget and holds NO delivery tool, so there is
#: no reserved round to offer. Until this existed the refused calls were dropped
#: in silence and the model was forced to answer without knowing why — and an
#: answer that does not know the turn is over promises the work for "next time",
#: which the user reads as done. One extra no-tool round buys an honest reply.
#:
#: "in a single sentence, then give the rest of your answer normally" and not
#: "say so in one line": the agent reported that a small model reads the second
#: as "the whole answer is one line" and throws away the work it already did
#: (Orin, 2026-11-27 — the reporter runs deepseek-v4.1-flash, the target is the
#: 4B, so the wording is aimed at the weaker reader).
BUDGET_EXHAUSTED = (
    "TOOL BUDGET EXHAUSTED: those calls were not run and no tool will run in "
    "this turn. Answer NOW with what you have gathered so far, in your normal "
    "prose — the user reads this reply. Do NOT promise to do the work later and "
    "do NOT describe the call you were about to make. If part of the request "
    "could not be completed, say so and why (the tool budget ran out) in a "
    "single sentence, then give the rest of your answer normally."
)

#: The result a call refused by the budget is paired with, when the refused
#: call is kept in the conversation instead of dropped. The refused turn used to
#: be removed outright, and with it the arguments the model had just composed —
#: measured on Qwen3-VL-4B: offered the reserved round but missing its own
#: arguments, it answers in prose instead of writing the file it had already
#: written. The pairing is the protocol's own shape (an assistant turn with
#: tool_calls needs its results) and keeps a long document whole.
#:
#: Three things this text must NOT do: open with ERROR (a small model reads it
#: as "something failed, apologise", which is the opposite of what the reserved
#: round wants), say the budget "ran out" flatly (inside that round this one
#: tool is still callable, so it would be false where it is read), or leave the
#: model without an action. Hence the closing sentence naming the exception.
NOT_EXECUTED = (
    "NOT RUN: the turn's tool budget was already spent when you asked for this, "
    "so nothing was written or sent. If your answer still needs it, call it "
    "again now — for this one tool the round is still open."
)

#: Attended turn cut by `max_iterations` rather than by the tool budget: the
#: rounds are gone, the calls are not. Same job as BUDGET_EXHAUSTED — the reply
#: must know why it is shorter than the work — with the one difference that
#: matters to the model: it cannot fix this by spending differently.
TURN_CUT = (
    "THIS TURN IS OVER: it reached its iteration limit, so no tool will run "
    "again. Answer NOW with what you have gathered so far, in your normal "
    "prose — the user reads this reply. Do NOT promise to do the work later. If "
    "part of the request could not be completed, say so and why in a single "
    "sentence, then give the rest of your answer normally."
)

# --- Background jobs (app.engine.jobs) -------------------------------------

#: call_agent's result when the delegation was sent to the background. The
#: caller's turn goes on; the result comes back as a later turn of this session.
JOB_STARTED = ("OK: job {job_id} started on agent '{agent_id}'. Its result "
               "arrives in this chat in a later turn.")
JOB_REFUSED = "ERROR: job not started: {why}. Call without background, or answer yourself."

#: A tool call still running at its timeout, handed to the job runner. RUNNING
#: and not OK: told OK, a small model tells the user the work is done. "This
#: call" and not a passive "moved": the 4B read that as a message of some other
#: process and told the user its command had run (2026-12-17).
TOOL_DETACHED = ("RUNNING: this call has not finished after {timeout} s and goes on "
                 "in the background (job {job_id}, pid {pid}). Its output arrives in "
                 "this chat in a later turn.")

#: The first line of a report turn, and the only part of it the session's
#: history keeps: the body is the delegation step, recalled like any other.
#: {outcome} is DONE, FAILED or STOPPED.
JOB_REPORT = "JOB {outcome} {job_id} (agent '{agent_id}')"
#: The same for a tool call gone to the background (the UI matches both).
TOOL_JOB_REPORT = "JOB {outcome} {job_id} (tool '{tool_id}')"

#: A job turn cut by its budget while another turn will continue it (B5). It
#: replaces BUDGET_EXHAUSTED / TURN_CUT, whose "do not promise to do it later"
#: would be false here: the note IS what the next turn works from.
JOB_CUT = (
    "TOOL BUDGET EXHAUSTED for this turn: those calls were not run. Another "
    "turn will continue this job. Write a note for it, nothing else:\n"
    "DONE: what is finished, with file names and results found.\n"
    "NEXT: what is left to do, in order."
)

#: The message of every job turn after the first.
JOB_CONTINUE = ("CONTINUE (turn {turn} of {total}). Do NEXT from your note above. "
                "When nothing is left, reply with the complete result of the whole job.")

#: Shown as the reply when the loop ran out of iterations without answering.
NO_FINAL_RESPONSE = "[Agent reached maximum iterations without a final response]"

#: Shown in the chat when the model wrote no answer and nothing failed: a small
#: model can spend its whole output cap thinking, and the reply was just blank.
EMPTY_REPLY_NOTICE = ("The model ended without writing an answer. "
                      "Try again, or choose another model.")

#: Marks a turn cut short by the autonomy wake timeout (also matched by the UI).
INTERRUPTED = "_[interrotto]_"


# --- System-prompt sections ----------------------------------------------
# Header text only; each block's body is built by its own method, because the
# bodies depend on live state (tool schemas, the agent registry, attachments,
# the memory store) that does not belong in a string module.

# The model sees them in this order: agents, tools, memory, attachments.
# `agents`/`tools` are part of the base prompt (fixed capabilities, built in
# _system_prompt_with_tools); `memory`/`attachments` are turn-scoped and are
# re-appended by _prepare_turn after any mid-loop rebuild of the base —
# dropping them there was a real bug once. The order lives in those two
# methods; a constant here pretending to drive it would just go stale.
SECTION_TOOLS = "\n\n## Available Tools\n"
SECTION_AGENTS = "\n\n## Available Agents\n"
SECTION_ATTACHMENTS = "\n\n## Attachments (this turn)"
SECTION_FINDINGS = "\n\n## Agent findings (earlier in this chat)\n"

#: Closing lines of the findings section. The first is the load-bearing half:
#: without it a small model reads the block as background and still answers "I
#: have no data" (the bug this section exists for). The second is only added
#: when recall_delegation is granted — the same rule the memory section
#: follows for memory_search/memory_read.
FINDINGS_NOTE = (
    "These are facts YOU already obtained in this chat: answer from them when they "
    "cover the question, instead of saying you have no information."
)
FINDINGS_RECALL_NOTE = (
    "For the full text of one, call recall_delegation with its id."
)

SECTION_TOOL_RESULTS = "\n\n## What your tools returned earlier in this chat\n"

#: Closing line of the tool-results section. Same load-bearing job as
#: FINDINGS_NOTE — without it the block reads as background — plus the half
#: that differs: it tells the model to RE-RUN the tool rather than offering a
#: recall tool. Re-running a search is cheap, which is exactly why this section
#: needs no recall_* companion the way delegations do.
TOOL_RESULTS_NOTE = (
    "These are facts YOU obtained in this chat with your own tools. Answer from "
    "them when they cover the question. When they do not, or when they were cut "
    "short, call the tool AGAIN now — never answer from what you said in an "
    "earlier reply, and never promise a document you have not opened."
)

#: Turn-scoped note for a message that arrived as SPEECH (voice satellite,
#: Telegram voice note) and was machine-transcribed. Whisper does not fail on a
#: bad capture, it produces plausible wrong words — and a model that answers a
#: garbled transcript with its best guess turns one mis-hearing into a wrong
#: action. English like every other system section: the language-flip hazard is
#: the first line of the USER turn, not the system prompt, and the instruction
#: itself demands the reply in the user's language. The ask-to-repeat must be
#: SHORT because on a satellite it is spoken into the room.
SECTION_VOICE = (
    "\n\n## Voice input\n"
    "This message was dictated by voice and transcribed automatically, so it may "
    "contain recognition errors (wrong, fused or missing words). If the request "
    "is understandable, answer it normally and do not mention the transcription. "
    "If it is garbled or makes no sense, do not guess: reply only with a brief "
    "request, in the user's language, to repeat."
)
#: Turn-scoped note for a reply that will be READ ALOUD (the chat's "read
#: replies" switch, a voice satellite). The markup is stripped before the
#: synthesizer anyway, so a model that ignores this still sounds right; what
#: the note adds is the shape (a table read aloud is a list of cells even
#: without its pipes) and the fact itself. "Already" and "no tool" are there
#: because a first wording ("will be read aloud by a speech synthesizer") did
#: not say where: asked to "send an audio reply", a cloud model ran espeak
#: from the shell (3 runs of 3) and another went looking for a satellite with
#: notify_user, while the reply was being read to the user all along.
SECTION_SPOKEN = (
    "\n\n## Voice output\n"
    "You are speaking: the user hears this reply, its text is read aloud to "
    "them automatically. If asked to speak or to send audio, say that you "
    "already are. Never use a tool for it. Write plain spoken sentences: no "
    "tables, lists, headings, links, code or emoji."
)
#: Appended to SECTION_VOICE when the recording itself travels with the message
#: (the chat's microphone, to a model with supports_audio). The transcript stays
#: the message because history, title and memory live on text; the recording is
#: what was really said, so it wins where whisper misheard.
VOICE_RECORDING_NOTE = (
    " The original recording is attached: where it and the transcription "
    "differ, trust the recording."
)

#: A pinned skill (Agent.skills): its body, whole, every turn.
SECTION_PINNED_SKILL = "\n\n## Skill: {id}\n"
PINNED_SKILL_NOTE = (
    "Follow these instructions whenever the request is this kind of job.\n\n"
)
#: Appended to a skill loaded through the activate_tools gate: the model just
#: asked for instructions, and has to know it may act on them at once.
SKILL_TOOLS_NOTE = "\n\n[Ready to call now: {tools}.]"
#: Appended to a skill's body (pinned or loaded) only when its
#: folder holds other files. Never otherwise: given a directory it did not
#: need, a 4B model mixed it up with the paths the skill tells it to write.
SKILL_FILES_NOTE = "\n\nOther files of this skill are in {dir}: {files}."

#: Turn-scoped statement of what day it is. Opt-in per agent
#: (Agent.date_in_prompt), because a model that is never asked about "today"
#: pays tokens for nothing — and because it is NOT free in a second way: the
#: system prompt is the cached PREFIX of every request, so whatever goes here
#: must stay identical as long as possible. That is why the date and the clock
#: are two switches, not one: the date changes once a day, the time changes
#: every turn and throws the prompt cache away with it (llama.cpp's
#: --cache-reuse included). Date alone is the cheap, usually sufficient answer.
#:
#: The date IS the heading, and nothing else: one line the model cannot read
#: as decoration. The rule that used to follow it ("count relative dates from
#: this day") and a list of the next days were noise, removed 2026-12-04.
SECTION_NOW = "\n\n## "

#: ISO first, weekday second: the ISO form is what tools take, and putting it
#: first is what makes the model copy THAT rather than reformat the prose.
NOW_DATE = "Today is {date} ({weekday})."
NOW_TIME = "The local time is {time} ({tz})."


#: Preamble of the text-protocol tool block. Only sent when the provider has no
#: native tool calling: in native mode the `tools` payload IS the documentation,
#: and sending both made models emit JSON as prose at ~650 tokens per turn.
TOOLS_PROTOCOL = (
    "When you need to use a tool, respond ONLY with a JSON object (no other text):\n"
    "```json\n"
    '{"name": "TOOL_NAME", "arguments": {"PARAM_NAME": "value"}}\n'
    "```\n\n"
    "Use the tool's EXACT name and EXACT parameter names shown below "
    "(do NOT use the literal words TOOL_NAME or PARAM_NAME).\n"
    "Available tools:"
)

AGENTS_PREAMBLE = ("Delegate with call_agent; an agent can only act through the "
                   "tools listed for it.")

#: Turn-scoped section for a turn routed by the chat's Auto agent selector
#: when the conversation contains turns answered by OTHER agents. Those turns
#: are MOVED here (quoted transcript in the system prompt) instead of riding
#: the message list: the recorded history strips tool scaffolding, so as
#: assistant-role messages they read as "the assistant answers directly from
#: its own knowledge" and a small model imitates the transcript over its
#: instructions. Measured (Qwen3-VL-4B via llama.cpp, 2026-08-25):
#: librarian-l300 answered its canned "not found" with ZERO tool calls behind
#: a chit-chat + weather history, searched correctly with a clean one, and a
#: warning note alone did NOT fix it — only removing the foreign turns from
#: the few-shot channel does. Quoting them here (instead of dropping them)
#: keeps cross-agent references ("the pump we talked about") answerable.
#: English like every other system section (the language-flip hazard is the
#: first line of the USER turn, see SECTION_VOICE).
SECTION_FOREIGN_HISTORY = (
    "\n\n## Conversation context\n"
    "Earlier turns of this conversation were answered by OTHER assistants with "
    "different instructions and tools. They are quoted below for reference "
    "only — do not imitate how they answered; handle the user's message by "
    "following your own instructions and using your own tools.\n{transcript}"
)

#: System prompt of the auto-route classifier (engine.agent_router): one bare
#: LLM call that maps a user message to the id of the agent best suited to
#: answer it. The directory lines come from executor.directory_entry — the same
#: format the delegation directory uses. The contract is deliberately rigid
#: ("EXACTLY one agent id ... nothing else"); the parser stays forgiving anyway
#: (parse_pick scans prose for known ids), because small local models decorate.
AUTO_ROUTE_INSTRUCTION = (
    "You dispatch a user's message to the agent best suited to answer it.\n"
    "Agents (id: description [tools]):\n{directory}\n{last_agent}\n"
    "Reply with EXACTLY one agent id from the list above and nothing else — "
    "no punctuation, no explanation. If no agent clearly fits, reply exactly: "
    "unknown"
)

#: Extra line for AUTO_ROUTE_INSTRUCTION's {last_agent} slot when the chat has
#: a previous turn. A follow-up ("riprova", "e la coppia di serraggio?", "più
#: dettagli") names no topic at all, so without this hint the classifier can
#: only guess — and the sticky default is exactly what the user means by a
#: retry. When the slot is empty, {last_agent} is replaced by "" and the blank
#: line collapses.
AUTO_ROUTE_LAST_AGENT = (
    "\nThe previous message in this conversation was answered by: {agent_id}. "
    "If this message is a follow-up, a retry or a correction that continues "
    "the same request, pick that same agent.\n"
)

#: What the self-check wake asks when its task has no prompt of its own
#: (Task.kind "introspection", the "Autonomous" switch). Read at every wake and
#: never copied into the task, so improving it here reaches every agent. Kept
#: short: the state it acts on follows it (autonomy.introspection_state), and
#: NOOP must read as the normal answer, because most rounds have nothing to do.
INTROSPECTION = (
    "Look at your state below. If a task failed or was not delivered, find out "
    "why and fix it or tell the user. If the user should know something, tell "
    "them. If work is missing, schedule it. Otherwise reply exactly: NOOP"
)

#: The local model that finds personal data for the privacy masking
#: (engine/pii_detect.py). One line: the answer is also held to a JSON schema
#: where the server takes one, and checked against the text either way. The
#: empty answer is spelled out: without it the 4B on the Orin, given a line of
#: code, listed every word of it as a name (10 wrong values on 12 sentences,
#: 1 with it; on the laptop 2 and 4).
PII_DETECT = (
    "Copy from the user's text every name of a person, street address, place, "
    'organization and document number. JSON only: {"found": [{"text": "...", '
    '"kind": "NAME|ADDRESS|PLACE|ORG|ID"}]} Nothing found: {"found": []}'
)
