'use strict';
/* A chat answer as data, and the stream that fills it in.
 *
 * The page renders a list of messages; an answer is the one kind that grows
 * while it streams. Its body is `flow`: text parts and tool groups in the
 * order they happened, so a turn that writes, calls tools and writes again
 * reads top to bottom as it ran. Nothing here touches the DOM: the stream
 * mutates the answer, bumps `rev`, and the page draws it.
 */

/** A file or a link a tool delivered, and a document it read with the images
 *  that came with the reading. `view` is the slot of a momentary picture (a
 *  screen's frame): the newest replaces the older, so the answer shows where
 *  things ended up rather than a film of the way there.
 *  @typedef {{ path?: string, url?: string, title?: string, mime?: string, size?: number, view?: string }} Delivered
 *  @typedef {Delivered & { images: Delivered[] }} ReadSource */

/** A tool call. `id` is the server's number for a call that is running;
 *  `sub` the sub-agent a delegation started; `open` whether it is unfolded,
 *  `userToggled` once the user's own click decided that.
 *  @typedef {{ id?: number, tool: string, arguments: Record<string, any>, running: boolean, result: string,
 *              sub: SubAgentData | null, open: boolean, userToggled?: boolean }} ToolCallData */

/** A sub-agent at work or done: its items are its calls and the errors it met.
 *  @typedef {{ agentId: string, live: boolean, reasoning: string, reply: string,
 *              items: (ToolCallData | { error: string })[], rendered?: string, renderedFrom?: string }} SubAgentData */

/** One piece of an answer's body. `rendered` is the text's Markdown, kept
 *  until the text changes (components/chat-message.js); `live` while the
 *  model is still writing it.
 *  @typedef {{ type: 'text', text: string, live?: boolean, rendered?: string, renderedFrom?: string }} TextPart
 *  @typedef {{ type: 'tools', calls: ToolCallData[] }} ToolsPart */

/** @typedef {Object} Answer
 *  @property {'assistant'} role
 *  @property {number} key
 *  @property {number} rev bumped at every change: the answers are memoized on it
 *  @property {(TextPart | ToolsPart)[]} flow
 *  @property {string} reasoning
 *  @property {boolean} reasoningLive
 *  @property {{ demoted?: number, masked?: string[], mask_degraded?: boolean, pictures_withheld?: number } | null} context
 *  @property {Delivered[]} resources
 *  @property {ReadSource[]} sources
 *  @property {string | null} ts
 *  @property {string | null} agentId the agent named above the answer (labelAgents)
 *  @property {string | null} [turnAgent] who answered the turn
 *  @property {boolean} [guest] a notification another agent pushed in, signed
 *  @property {string} [language] the language the user spoke to it in: it is read aloud in it
 *  @property {boolean} waiting
 *  @property {boolean} stopped
 *  @property {boolean} empty
 *  @property {boolean} hidden
 */

/** What the user sent. `transcribed`: a voice message; `job`: nobody typed
 *  it, it is the report of a background job.
 *  @typedef {{ role: 'user', key: number, text: string, attachments: { kind: string, name: string, data?: string }[],
 *              transcribed: boolean, ts: string, job?: unknown }} UserMessageData
 *  @typedef {{ role: 'error' | 'notice', key: number, text: string, ts: string }} NoticeData
 *  @typedef {UserMessageData | NoticeData | Answer} Message */

let messageSeq = 0;

/** A key that stays with a message for its whole life on the page. */
const messageKey = () => ++messageSeq;

/* The private values a turn hid from the model (app.engine.privacy): masked
 * in its messages or put back into its answer. One frozen empty list for
 * every turn without them, so the memoized messages see the same one. */
const NO_MASKED = Object.freeze(/** @type {string[]} */ ([]));
/** @param {Answer['context']} context
 *  @returns {readonly string[]} */
const maskedOf = context => Array.isArray(context?.masked) ? context.masked : NO_MASKED;

/** What each message greys out: an answer its own values, a user's message
 *  those of the answer that follows it (the turn it started).
 *  @param {Message[]} messages
 *  @returns {Map<Message, readonly string[]>} */
function maskedByMessage(messages) {
    const out = new Map();
    let next = NO_MASKED;
    for (let i = messages.length - 1; i >= 0; i--) {
        const message = messages[i];
        if (message.role === 'assistant') next = maskedOf(message.context);
        out.set(message, next);
        if (message.role === 'user') next = NO_MASKED;
    }
    return out;
}

/** Now, as the server writes it: local time without a zone. */
function localIso() {
    const now = new Date();
    return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
}

/** @param {Partial<Answer>} [fields]
 *  @returns {Answer} */
function newAnswer(fields) {
    return {
        role: 'assistant', key: messageKey(), rev: 0, flow: [], reasoning: '', reasoningLive: false,
        context: null, resources: [], sources: [], ts: null, agentId: null, waiting: true, stopped: false, empty: false,
        hidden: false, ...fields,
    };
}

/** The answer's text without the tools: what copy and "show source" mean.
 *  @param {Answer} answer */
const answerText = answer => answer.flow.filter(part => part.type === 'text')
    .map(part => part.text).filter(Boolean).join('\n\n');

/** Tool results lead with their outcome (OK / ERROR), so this is the test.
 *  @param {ToolCallData} call */
const callFailed = call => !call.running && /^\s*ERROR\b/.test(call.result || '');

/** Still working at its timeout, the call went on as a background job: not an
 *  error, its output comes in a later turn (TOOL_DETACHED in
 *  app/engine/prompts.py). True of the stored call after the job ended too.
 *  @param {ToolCallData} call */
const callDetached = call => /^RUNNING: this call has not finished\b/.test(call.result || '');

function callFromStep(step) {
    return {
        tool: step.tool, arguments: step.arguments || {}, running: false,
        result: step.result != null ? step.result : (step.result_preview || ''),
        sub: step.sub_trace ? subFromTrace(step.sub_trace) : null, open: false,
    };
}

function subFromTrace(trace) {
    return { agentId: trace.agent_id || '', live: false, reasoning: '', reply: trace.reply || '',
             items: (trace.steps || []).map(callFromStep) };
}

/** What the tools delivered, sub-agents' included, once each: `resources`
 *  (files and links for the user) and `sources` (documents read to answer,
 *  each with the `images` that came with its reading). An image delivered by
 *  the step that read a source belongs to that source: it illustrates the
 *  document, not the answer. A view is once each PER SLOT, the newest: it is
 *  the current state of a thing, not a file it produced. Grows `into` in place
 *  when given (the live path adds one result at a time). */
function collectDelivered(steps, into = { resources: [], sources: [] }) {
    const keyOf = item => item && (item.path || item.url);
    const seen = new Set([...into.resources, ...into.sources,
                          ...into.sources.flatMap(source => source.images)].map(keyOf));
    const add = (list, item) => {
        if (!keyOf(item)) return;
        // A view replaced in place: the picture the answer shows is the newest
        // state, and the server keeps one frame per slot in the trace anyway.
        const at = item.view ? list.findIndex(other => other.view === item.view) : -1;
        if (at >= 0) {
            list[at] = item;
            seen.add(keyOf(item));
            return;
        }
        if (seen.has(keyOf(item))) return;
        seen.add(keyOf(item));
        list.push(item);
    };
    const walk = steps => {
        for (const step of steps || []) {
            for (const source of step.sources || []) add(into.sources, { ...source, images: [] });
            const read = step.sources?.[0];
            const owner = read && into.sources.find(source => keyOf(source) === keyOf(read));
            for (const resource of step.resources || []) {
                const image = String(resource.mime || '').startsWith('image/');
                add(owner && image ? owner.images : into.resources, resource);
            }
            if (step.sub_trace) walk(step.sub_trace.steps);
        }
    };
    walk(steps);
    return into;
}

/** A stored session as the list of messages the page shows. A stored turn
 *  keeps no order between its tools and its text: tools first. */
function messagesFromSession(session) {
    const out = [];
    let tools = [];
    // Auto mode stores the agent that answered on the user message.
    let lastAgent = null;
    for (const message of session.messages || []) {
        if (message.role === 'user') {
            tools = [];
            if (message.agent_id) lastAgent = message.agent_id;
            out.push({ role: 'user', key: messageKey(), text: message.text || '',
                       attachments: message.attachments || [], transcribed: !!message.transcribed, ts: message.ts,
                       job: message.job || null });
        } else if (message.role === 'tool') {
            tools.push(message);
        } else if (message.role === 'assistant') {
            // A notification another agent pushed into this chat is signed,
            // or it reads as something this chat's agent said.
            const owner = lastAgent || session.agent_id;
            const guest = !!(message.notification && message.agent_id && message.agent_id !== owner);
            /** @type {Answer['flow']} */
            const flow = tools.length ? [{ type: 'tools', calls: tools.map(callFromStep) }] : [];
            flow.push({ type: 'text', text: message.text || '' });
            out.push(newAnswer({
                flow, waiting: false, reasoning: message.reasoning || '', context: message.context || null,
                ...collectDelivered(tools), ts: message.ts,
                guest, agentId: guest ? message.agent_id : null, turnAgent: guest ? null : owner || null,
            }));
            tools = [];
        } else if (message.role === 'error' || message.role === 'notice') {
            out.push({ role: message.role, key: messageKey(), text: message.text || '', ts: message.ts });
        }
    }
    labelAgents(out, !!session.agent_auto);
    return out;
}

/** Name the agent above an answer: every answer in auto mode; otherwise
 *  only where the agent changes, and only in a chat more than one agent
 *  answered (with one agent throughout, the card on top already says it).
 *  A change bumps `rev`: the answers are memoized on it. */
function labelAgents(messages, auto) {
    const answers = messages.filter(message => message.role === 'assistant' && !message.guest);
    const mixed = new Set(answers.map(answer => answer.turnAgent).filter(Boolean)).size > 1;
    let previous = null;
    for (const answer of answers) {
        if (!answer.turnAgent) continue;
        const label = auto || (mixed && answer.turnAgent !== previous) ? answer.turnAgent : null;
        previous = answer.turnAgent;
        if (answer.agentId !== label) {
            answer.agentId = label;
            answer.rev++;
        }
    }
}

/** The running call a result or a sub-agent belongs to: the one the server
 *  numbered (delegations of one round run together), else the last started. */
const runningCall = (calls, id) =>
    (id != null && calls.find(call => call.running && call.id === id))
    || [...calls].reverse().find(call => call.running);

/** A call as it starts, from its tool_start. */
const startedCall = data => ({ id: data.call, tool: data.tool, arguments: data.arguments || {},
                               running: true, result: '', sub: null, open: false });

function finishCall(calls, data) {
    const call = runningCall(calls, data.call);
    if (!call) {
        calls.push({ tool: data.tool, arguments: data.arguments || {}, running: false,
                     result: data.result_preview || '', sub: null, open: false });
        return;
    }
    call.running = false;
    // A delegation that streamed live already shows the sub-agent's reply.
    if (call.sub) call.sub.live = false;
    else call.result = data.result_preview || '';
}

/** The live sub-agent at a delegation path ("A" or "A/B"), created inside
 *  the running call_agent that started it. `ids` are the numbers of the calls
 *  along the path: they name it, since one agent can be called twice at once. */
function subAgent(state, path, ids) {
    const key = ids.join('/');
    if (state.subs.has(key)) return state.subs.get(key);
    const calls = path.length === 1 ? state.lastTools?.calls
        : subAgent(state, path.slice(0, -1), ids.slice(0, -1))?.items;
    const host = calls && runningCall(calls, ids[ids.length - 1]);
    if (!host) return null;
    host.sub = { agentId: path[path.length - 1], live: true, reasoning: '', reply: '', items: [] };
    // Open while it works: watching it is the point. Closed again when the
    // turn settles, unless the user opened it.
    if (!host.userToggled) host.open = true;
    state.subs.set(key, host.sub);
    return host.sub;
}

/** The stream is over: a call still marked running never got its result
 *  (Stop pressed while a tool worked), and would spin for good. */
function endCalls(calls) {
    for (const call of calls) {
        call.running = false;
        if (call.sub) {
            call.sub.live = false;
            endCalls(call.sub.items.filter(item => !('error' in item)));
        }
    }
}

/** @param {Answer} answer
 *  @param {any} state
 *  @param {{ path?: string[], calls?: any[], event?: { type?: string, data?: any } }} [update] */
function applySubEvent(answer, state, { path = [], calls: ids = path, event = {} } = {}) {
    const sub = path.length && subAgent(state, path, ids);
    if (!sub) return;
    const data = event.data;
    switch (event.type) {
        case 'token': sub.reply += data || ''; break;
        case 'clear_tokens': sub.reply = ''; break;
        case 'reasoning': sub.reasoning += data || ''; break;
        case 'tool_start':
            sub.items.push(startedCall(data));
            break;
        case 'tool_result':
            finishCall(sub.items, data || {});
            collectDelivered([data || {}], answer);
            break;
        case 'error': sub.items.push({ error: String(data || '') }); break;
    }
}

/** The trace that arrives with `done` is the full record: each live entry is
 *  replaced by its step, in place, so the order streaming built survives.
 *  The executor emits one tool_start per step, so they pair up in order. */
function settleCalls(answer, steps) {
    const groups = answer.flow.filter(part => part.type === 'tools');
    const slots = groups.flatMap(group => group.calls.map((call, index) => [group, index]));
    steps.forEach((step, n) => {
        const settled = callFromStep(step);
        if (slots[n]) {
            const [group, index] = slots[n];
            const live = group.calls[index];
            settled.userToggled = live.userToggled;
            settled.open = !!live.userToggled && live.open;
            group.calls[index] = settled;
            return;
        }
        // A step with no live entry (an attach that raced the event buffer).
        if (!groups.length) {
            groups.push({ type: 'tools', calls: [] });
            answer.flow.push(groups[0]);
        }
        groups[groups.length - 1].calls.push(settled);
    });
}

function applyEvent(answer, state, event, on) {
    // Text and tools alternate: opening one closes the other. A text part
    // never spans two model calls, since a call only continues after tools.
    const text = () => {
        if (!state.text) {
            state.text = { type: 'text', text: '', live: true };
            answer.flow.push(state.text);
            state.tools = null;
        }
        return state.text;
    };
    const tools = () => {
        if (!state.tools) {
            state.tools = state.lastTools = { type: 'tools', calls: [] };
            answer.flow.push(state.tools);
            if (state.text) state.text.live = false;
            state.text = null;
        }
        return state.tools;
    };
    const data = event.data;
    if (event.type !== 'reasoning' && event.type !== 'notice' && event.type !== 'agent') answer.waiting = false;
    if (event.type !== 'reasoning') answer.reasoningLive = false;
    switch (event.type) {
        case 'token':
            text().text += data;
            break;
        case 'reasoning':
            answer.reasoning += data;
            answer.reasoningLive = true;
            break;
        case 'clear_tokens':
            // What streamed as answer was thought. The open part is exactly
            // the current call's text; earlier parts belong to earlier calls.
            if (state.text) {
                answer.flow.splice(answer.flow.indexOf(state.text), 1);
                state.text = null;
                state.tools = state.lastTools;
            }
            break;
        case 'tool_start':
            tools().calls.push(startedCall(data));
            break;
        case 'agent_event':
            applySubEvent(answer, state, data);
            break;
        case 'tool_result':
            finishCall((state.lastTools || tools()).calls, data || {});
            collectDelivered([data || {}], answer);
            break;
        case 'done': {
            if (state.errored) break;
            if (!answerText(answer) && data?.reply) text().text = data.reply;
            const trace = data?.trace;
            if (trace?.steps?.length) {
                settleCalls(answer, trace.steps);
                Object.assign(answer, collectDelivered(trace.steps));
            }
            answer.context = data?.context || null;
            answer.ts = localIso();
            if (trace?.agent_id) answer.turnAgent = answer.turnAgent || trace.agent_id;
            if (on.auto() && trace?.agent_id) answer.agentId = answer.agentId || trace.agent_id;
            break;
        }
        case 'stopped':
            answer.stopped = true;
            answer.ts = localIso();
            break;
        case 'error':
            state.errored = true;
            // Nothing was said yet: the error message alone tells it.
            if (!answerText(answer) && !answer.flow.some(part => part.type === 'tools')) answer.hidden = true;
            on.error(String(data));
            break;
        case 'agent':
            // Auto mode, or a skill run on another agent, names the agent
            // before the first token.
            answer.agentId = answer.turnAgent = data;
            break;
        case 'notice':
            on.notice(data);
            break;
        case 'idle':
            state.idle = true;
            break;
    }
}

/** Read the server-sent events of `response` into `answer`. `on.changed()`
 *  after each chunk, `on.error(text)` and `on.notice(text)` for the messages
 *  that sit beside the answer, `on.auto()` true when the agent is picked per
 *  message, `on.event(event)` (optional) for every top-level event as it
 *  arrives. Resolves to 'idle' when an attach found nothing running; a read
 *  that fails throws marked `lost` (App.markLost). */
async function readAnswerStream(response, answer, on) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    const state = { text: null, tools: null, lastTools: null, subs: new Map(), errored: false, idle: false };
    let buffer = '';
    for (;;) {
        const { done, value } = await reader.read().catch(App.markLost);
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const line of lines) {
            if (!line.startsWith('data: ')) continue;
            let event;
            try { event = JSON.parse(line.slice(6)); } catch { continue; }
            applyEvent(answer, state, event, on);
            on.event?.(event);
        }
        answer.rev++;
        on.changed();
    }
    answer.waiting = false;
    answer.reasoningLive = false;
    for (const part of answer.flow) {
        if (part.type === 'tools') endCalls(part.calls);
        else part.live = false;
    }
    if (state.idle) answer.hidden = true;
    else if (!state.errored && !answer.stopped && !answerText(answer)) answer.empty = true;
    answer.rev++;
    on.changed();
    return state.idle ? 'idle' : 'done';
}
