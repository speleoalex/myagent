'use strict';

{
/* #/chat                 the current chat
 * #/chat?slot=<name>     the chat OF THAT CLIENT: the side panel of the browser
 *                        extension keeps one of its own, so opening it never
 *                        takes the conversation in a MyAgent tab with it.
 *                        `&fresh=1` starts it empty, once: a new browser tab.
 *                        `&guest=1`: this page visits the chat of another
 *                        device, and #/chat goes back to its own
 * #/chat/<agent>         the chat with that agent: the current one when it is
 *                        theirs, a new one otherwise
 * #/chat/session/<id>    a stored chat, or a live one another channel writes
 *
 * The address says what is shown, so a chat can be linked and back/forward
 * move between chats. Streams outlive the page: leaving it drops only this
 * side of a running answer, and coming back attaches to it again.
 *
 * The state is one object and `redraw()`: sends, attaches and watches are
 * long async flows, and each must read what is true now, not what was true
 * when it started.
 */
// Past this, pasted text goes in as a file: a wall of text in the box hides
// the question, and a file keeps its own name in the turn.
const PASTE_AS_FILE = 4000;
// The skills before GET /chat/inject answers: one list, so the messages
// (memoized on their props) are not redrawn for a new empty one.
const NO_SKILLS = [];
// Where a tab remembers the slot it was opened with: this page's address is
// the only place a client is named, and the navbar's own "Chat" link in that
// tab must land on the same chat (server side: routers/chat_scope.py). Kept in
// the frame's own name, which outlives a reload: two chats framed in one
// window (the tabs of VS Code) share its sessionStorage.
const SLOT_NAME = 'myagent-slot:';
const rememberedSlot = () => (window.name.startsWith(SLOT_NAME) ? window.name.slice(SLOT_NAME.length) : '');

/* Messages written while an answer is still coming: {key, text, attachments, transcribed, language},
 * sent one by one as each answer ends. Outside the component, so leaving the
 * page and coming back keeps them; one list per slot, and `chat` in each says
 * which chat it was written for. */
const queues = {};

/* Which chat this page drives: "" is the web UI's, a name is a client's own.
 * Every call that talks about the chat's own state goes through `api`/`apiUrl`
 * so the slot rides along, and a client that named one never reads or writes
 * another chat. Set once by Chat() below, for the page's life. */
let slot = '';
const ownUrl = path => path + (path.includes('?') ? '&' : '?') + 'page=' + PAGE_ID
    + (slot ? '&slot=' + encodeURIComponent(slot) : '');
const api = (method, path, body) => App.api(method, ownUrl(path), body);
const apiUrl = path => App.apiUrl(ownUrl(path));

/** Only the fields the API takes. An uploaded file travels as its path:
 *  `data` is then the picture's preview or nothing. */
const forSend = attachment => ({ name: attachment.name, kind: attachment.kind, data: attachment.data || '',
    mime: attachment.mime || null, path: attachment.path || null });

/** Any file, uploaded as it is before the message: tools then find the
 *  original (not the preview a vision model sees), and the chat never carries
 *  its bytes. The server says whether it is text; a picture the browser can
 *  draw also gets a preview, one it cannot (HEIC) is just a file. */
async function uploadAttachment(file) {
    const stored = await api('POST', '/chat/attachments?name=' + encodeURIComponent(file.name), file);
    const picture = file.type.startsWith('image/') || PICTURE_NAME.test(file.name);
    const preview = picture ? await downscale(file, 1280).catch(() => null) : null;
    return preview
        ? { name: file.name, kind: 'image', data: preview, mime: 'image/jpeg', path: stored.path }
        : { name: file.name, kind: stored.kind, mime: file.type || null, path: stored.path };
}

/** How full the model's context was on the last answer. On a small local
 *  window the executor shortens old tool results to fit: amber when close,
 *  red once it did, so a vague answer has its explanation in sight. */
function ContextGauge({ context }) {
    if (!context || !context.window) return null;
    const used = Math.max(0, context.peak_used || context.used || 0);
    const percent = Math.min(100, Math.round(used / context.window * 100));
    const title = i18n('chat.contextTitle', { window: context.window, used, reserve: context.reserve || 0, source: context.source || '?' });
    return html`<div class=${'msg-context chat-context' + (percent >= 75 ? ' ctx-warn' : '') + (context.demoted ? ' ctx-cut' : '')} title=${title}>
        <span class="ctx-bar"><i style=${{ width: percent + '%' }}></i></span>
        <span class="ctx-text">${i18n('chat.context')} ${formatTokens(used)} / ${formatTokens(context.window)}</span>
    </div>`;
}

/** Which chat this page drives: a slot's own when the address names one
 *  (the extension's side panel opens such a URL), the web UI's otherwise.
 *  Remembered for the tab, so the navbar's "Chat" link here keeps it
 *  instead of jumping to the web UI's chat: a second client in the same
 *  window would be exactly the interference the slot exists to avoid. A guest
 *  is only visiting: nothing is remembered, and that link leads home.
 *  Another slot is another page: nothing of the old one may follow.
 *  @param {{ args: string[], query: Record<string, string> }} props */
function ChatPage({ args, query }) {
    const guest = !!(query.slot && query.guest);
    if (query.slot && !guest) window.name = SLOT_NAME + query.slot;
    const own = query.slot || rememberedSlot();
    return html`<${Chat} key=${own + (guest ? ' guest' : '')} args=${args} query=${query} own=${own} guest=${guest} />`;
}

function Chat({ args, query, own, guest }) {
    slot = own;
    const queue = queues[own] ||= [];
    const currentUrl = guest ? `#/chat?slot=${encodeURIComponent(own)}&guest=1` : '#/chat';
    const [, setTick] = useState(0);
    const redraw = () => setTick(n => n + 1);
    const store = useRef(null);
    if (!store.current) {
        store.current = {
            agents: undefined, models: [], sessions: undefined, current: null,
            agentId: 'auto', urlAgentApplied: null, modelOverride: null, reasoning: null, mask: null, caps: null,
            messages: [], sessionId: null, storedAgent: '', live: false, sending: false,
            // The stored chat shown is being answered; the chats being
            // answered anywhere; the page is gone.
            running: false, busy: [], closed: false, presence: null, onPresence: null,
            // The tools other pages lend to the turns of this one; this page's
            // are being used by another's (a timer, until it goes quiet).
            lent: [], usedBy: 0,
            attachments: [], pasted: 0, text: '', historyOpen: false, dragging: false, voice: null, handsFree: null,
            turn: null, watch: null, stick: true, view: null, loaded: false, offline: null,
            // The "+": the tools switched on for the chat, the skill picked
            // for the next message, GET /chat/inject, which panel is open,
            // and the `/` list's highlighted row and the text it was closed at.
            tools: [], skill: null, skillPath: '', inject: null, menu: null, slashActive: 0, slashClosed: null,
            // In VS Code: the chat begun by this page, the one that was given
            // the editor's project, and the agent `inject` is about.
            begun: null, projectFor: null, injectFor: null,
        };
        // One function for the page's life: the messages are memoized, and a
        // new one each render would redraw every message on every token.
        store.current.name = id => {
            const agent = (store.current.agents || []).find(agent => agent.id === id);
            return agent ? App.agentName(agent) : id || '';
        };
        // Same contract as name(): one stable function for the page's life,
        // because the messages are memoized on it. No agent (the Auto
        // sentinel) or no picture at all gives the bundled default icon.
        store.current.avatar = id => App.avatarUrl((store.current.agents || []).find(agent => agent.id === id));
    }
    const chat = store.current;
    const name = chat.name;
    const avatar = chat.avatar;
    const box = useRef();
    const input = useRef();
    const fileInput = useRef();
    const shownId = args[0] === 'session' ? args[1] || '' : '';
    const urlAgent = args[0] === 'session' ? null : args[0] || null;
    const [reloads, setReloads] = useState(0);

    const viewing = () => !!chat.sessionId;

    const loadSessions = async () => {
        // Unreachable keeps the list shown: an empty one would say the chats are gone.
        chat.sessions = await api('GET', '/sessions').catch(() => chat.sessions || []);
        redraw();
    };
    const setCurrentMeta = session => {
        chat.current = { id: session.id, title: session.title, agent_id: session.agent_id, count: (session.messages || []).length,
                         temporary: !!session.temporary, updated_at: session.updated_at };
    };

    /* ---- streams ------------------------------------------------------- */

    /** Stop reading what is streaming here; the server goes on. */
    const dropStreams = () => {
        clearTimeout(chat.jobsTimer);
        chat.jobsTimer = null;
        Voice.stop();
        chat.turn?.abort();
        chat.turn = null;
        chat.watch?.abort();
        chat.watch = null;
        chat.sending = false;
        chat.running = false;
    };
    const pushMessage = (message, before) => {
        const at = before ? chat.messages.indexOf(before) : -1;
        if (at >= 0) chat.messages.splice(at, 0, message);
        else chat.messages.push(message);
    };
    /* The server stores an error or notice in the session the moment it is
     * emitted, and an attach replays the run's events from the start: a page
     * opened mid-turn would draw it once from the session and once from the
     * replay. Already in this turn (after the last user message) = skip. */
    const inThisTurn = (role, texts) => {
        for (let i = chat.messages.length - 1; i >= 0 && chat.messages[i].role !== 'user'; i--) {
            if (chat.messages[i].role === role && texts.includes(chat.messages[i].text)) return true;
        }
        return false;
    };
    const hooks = answer => ({
        changed: redraw,
        error: text => {
            const shown = i18n('chat.errorPrefix', { msg: text });
            // The session keeps the bare text, the live line the prefixed one.
            if (!inThisTurn('error', [text, shown])) pushMessage({ role: 'error', key: messageKey(), text: shown, ts: localIso() });
        },
        // Above the answer it explains (e.g. the default model was down).
        notice: text => {
            if (!inThisTurn('notice', [text || ''])) pushMessage({ role: 'notice', key: messageKey(), text: text || '', ts: localIso() }, answer);
        },
        auto: () => chat.agentId === 'auto',
        // Read aloud while it streams, when this page started the turn with
        // "read replies" on (an attach replays from the start: never read).
        event: event => {
            if (event.type === 'device_call') DeviceTools.answer(event.data || {});
            // A skill the server sent to the agent it runs on: the chat stays
            // with that agent for the next messages, as if picked by hand.
            if (event.type === 'agent' && chat.agentId !== 'auto' && !viewing()) {
                chat.agentId = event.data;
                chat.reasoning = null;
            }
            if (Voice.current !== answer.key) return;
            if (event.type === 'token') Voice.feed(event.data || '');
            else if (event.type === 'clear_tokens') Voice.discard();
            else if (event.type === 'stopped') Voice.stop();
        },
    });
    /** Stream one answer from `request()` (a fetch promise) into the chat. */
    const runAnswer = async (request, controller, speak = false, language = '') => {
        const answer = newAnswer();
        // The language the user spoke: the listen button reads in it too.
        if (language) answer.language = language;
        pushMessage(answer);
        // A chat of this page: the agent picked answers, unless auto picks
        // it (then the stream names it). A watched session is labelled when
        // it is read back.
        if (!viewing()) {
            if (chat.agentId !== 'auto') answer.turnAgent = chat.agentId;
            labelAgents(chat.messages, chat.agentId === 'auto');
        }
        if (speak) Voice.begin(answer.key, language);
        chat.stick = true;
        redraw();
        let response = null;
        try {
            response = await request.catch(App.markLost);
            if (!response.ok) {
                throw Object.assign(new Error(App.errorText(await response.text()) || `HTTP ${response.status}`), { status: response.status });
            }
            controller.settled?.();
            await readAnswerStream(response, answer, hooks(answer));
        } catch (error) {
            answer.waiting = false;
            if (!answerText(answer) && !answer.flow.length) answer.hidden = true;
            // No response at all: the message may never have reached the server.
            if (error.lost) lostConnection(response ? null : controller.draft);
            else if (error.status === 409 && controller.draft) chatBusy(controller.draft);
            else if (error.status === 410 && controller.draft) chatGone(controller.draft);
            else if (error.name !== 'AbortError' && !controller.attach) hooks(answer).error(error.message);
            answer.rev++;
            controller.settled?.();
        }
        if (Voice.current === answer.key) Voice.end();
        return answer;
    };
    /** The lightbulb as sent: the chat's choice, else off while hands-free,
     *  where a reply is heard only once the thinking is over. null = the
     *  model's default. */
    const reasoningChoice = () => chat.reasoning ?? (chat.handsFree && chat.caps?.reasoning ? false : null);
    /** `language` is the one a voice message was spoken in: the reply is
     *  read in it. */
    const send = async (message, attachments = [], transcribed = false, language = '') => {
        if (chat.sending || !chat.loaded || viewing() || (!message && !attachments.length)) return;
        const asked = { role: 'user', key: messageKey(), text: message, attachments, transcribed, ts: localIso() };
        pushMessage(asked);
        chat.sending = true;
        // What goes back to the queue if the connection takes it (lostConnection).
        // `taken` resolves once the server said yes or no to it (follow).
        let settled;
        const taken = new Promise(resolve => { settled = resolve; });
        const controller = chat.turn = Object.assign(new AbortController(),
            { taken, settled, draft: { key: asked.key, text: message, attachments, transcribed, language, chat: chat.current?.id } });
        const speak = (Voice.enabled || !!chat.handsFree) && Voice.available(language || I18n.locale);
        await runAnswer(VSCode.save().then(() => fetch(apiUrl('/chat/stream'), {
            method: 'POST', signal: controller.signal,
            headers: { 'Content-Type': 'application/json', ...App.authHeaders() },
            body: JSON.stringify({
                agent_id: chat.agentId, chat_id: chat.current?.id, message, attachments: attachments.map(forSend), transcribed,
                model_override: chat.modelOverride, reasoning: reasoningChoice(), mask: chat.mask, spoken: speak,
                device: chat.caps?.device_tools ? DeviceTools.declaration() : null, tools: chat.tools,
            }),
        })), controller, speak, language);
        finishTurn(controller);
    };
    /** A turn still running for the current chat: replay it, follow the tail. */
    const attach = async () => {
        chat.sending = true;
        const controller = chat.turn = Object.assign(new AbortController(), { attach: true });
        await runAnswer(fetch(apiUrl('/chat/stream/attach'), { signal: controller.signal, headers: App.authHeaders() }), controller);
        finishTurn(controller);
    };
    const finishTurn = async controller => {
        // An older stream ending must not flip Stop back under a newer one.
        if (chat.turn !== controller) return;
        chat.turn = null;
        chat.sending = false;
        if (chat.usedBy) toolsFree();
        if (!viewing()) labelAgents(chat.messages, chat.agentId === 'auto');
        redraw();
        sendQueued();
        const session = await api('GET', '/sessions/current').catch(() => null);
        if (session && !viewing() && !chat.sending) {
            if (session.id !== chat.current?.id) return showCurrent();
            setCurrentMeta(session);
            // The report of a job: its own row is written when its turn ends.
            const asked = messages => messages.filter(message => message.role === 'user').length;
            if (controller.attach && asked(session.messages || []) !== asked(chat.messages)) {
                chat.messages = messagesFromSession(session);
            }
        }
        loadSessions();
        watchJobs();
    };
    /** Something happened in this slot that this page did not do: a turn
     *  started, or `id` is another chat. Read it again, as on a load. A
     *  message of this page on its way is settled first: the server takes it
     *  or hands it back, and dropping its stream before would lose it. */
    const follow = async id => {
        if (viewing() || !chat.loaded) return loadSessions();
        const turn = chat.turn;
        if (turn?.draft) {
            if (id === chat.current?.id) return;    // busy: the 409 deals with it
            await turn.taken;
        }
        if (chat.closed || chat.offline || viewing() || !chat.loaded) return;
        dropStreams();
        showCurrent();
        loadSessions();
    };
    /** The turn of another device is over, or has left this one alone. */
    const toolsFree = () => {
        clearTimeout(chat.usedBy);
        chat.usedBy = 0;
        redraw();
    };
    // The latest render's: showCurrent reads the address it was made with.
    chat.onPresence = event => {
        if (event.type === 'changed') return follow(event.chat);
        if (event.type === 'slots') return loadSessions();
        if (event.type === 'device_call') {
            clearTimeout(chat.usedBy);
            chat.usedBy = setTimeout(toolsFree, 60000);
            redraw();
            return DeviceTools.answerLent(event.data);
        }
        chat.lent = event.lent || chat.lent;
        redraw();
        if (event.type === 'lent') return;
        // `state`, when the line opens: what was missed while it was down.
        const current = chat.current;
        if (!current || viewing()) return;
        if (event.chat !== current.id || (!chat.sending && (event.active || event.updated_at !== current.updated_at))) follow(event.chat);
    };
    /** Every job not yet reported; the current chat's are shown above the
     *  composer. One that ended for another chat left it an unread result:
     *  the history is reloaded to show it. */
    const loadJobs = async () => {
        const all = await api('GET', '/chat/jobs').catch(() => null);
        if (!all) return chat.jobIds || [];   // unreachable for now: keep looking
        if ((chat.jobIds || []).some(id => !all.some(job => job.id === id))) loadSessions();
        chat.jobIds = all.map(job => job.id);
        chat.jobs = viewing() ? [] : all.filter(job => job.reply_to === chat.current?.id);
        redraw();
        return all;
    };
    /** While there are jobs, look every few seconds which are still running.
     *  The turn that reports one is started by the server with nobody asking:
     *  the presence line says so (follow), and is stood in for here while it
     *  is down. */
    const watchJobs = () => {
        if (chat.jobsTimer) return;
        const view = chat.view;
        const poll = async () => {
            chat.jobsTimer = null;
            if (chat.view !== view) return;
            const all = await loadJobs();
            if (chat.view !== view) return;
            if (!viewing() && !chat.sending && !chat.presence?.open) {
                const live = await api('GET', '/chat/live').catch(() => null);
                if (chat.view !== view) return;
                if (live?.active) await attach();
            }
            if (all.length && chat.view === view && !chat.jobsTimer) chat.jobsTimer = setTimeout(poll, 4000);
        };
        chat.jobsTimer = setTimeout(poll, 0);
    };
    const markSeen = id => api('POST', '/sessions/' + encodeURIComponent(id) + '/seen').then(loadSessions).catch(() => null);
    const stopJob = async job => {
        await api('POST', '/chat/stop?session_id=' + encodeURIComponent(job.session_id)).catch(() => null);
        await loadJobs();
    };
    /** Follow, read only, the stored chat shown. One something else drives (an
     *  autonomous agent's wakes, a messaging bot) has its file written when a
     *  run ends: a running one streams in here, and between runs this polls.
     *  One of this page left mid-answer is followed until the answer ends. */
    const watchLive = async id => {
        const token = chat.watch = Object.assign(new AbortController(), { attach: true });
        const query = `session_id=${encodeURIComponent(id)}`;
        while (chat.watch === token) {
            const live = await api('GET', `/chat/live?${query}`).catch(() => null);
            if (chat.watch !== token) return;
            chat.running = !!live?.active;
            if (!live?.active) {
                if (!chat.live) return redraw();
                await new Promise(resolve => setTimeout(resolve, 4000));
                continue;
            }
            await runAnswer(fetch(apiUrl(`/chat/stream/attach?${query}`), { signal: token.signal, headers: App.authHeaders() }), token);
            // Lost: the page starts watching again once it is back.
            if (chat.watch !== token || chat.offline) return;
            const session = await api('GET', '/sessions/' + encodeURIComponent(id)).catch(() => null);
            if (chat.watch !== token) return;
            if (session) chat.messages = messagesFromSession(session);
            chat.running = false;
            redraw();
            if (!chat.live) markSeen(id);
        }
    };

    /** Another window or device has a turn running in this chat. The message
     *  goes back to the queue and the page loads the chat again, to follow
     *  that turn and send when it ends. After a moment: a turn still being
     *  prepared cannot be attached to, and asking at once would spin. */
    const chatBusy = draft => {
        chat.messages = chat.messages.filter(message => message.key !== draft.key);
        queue.unshift(draft);
        chat.loaded = false;
        const view = chat.view;
        setTimeout(() => { if (chat.view === view && !chat.closed && !chat.offline) showCurrent(); }, 1000);
    };

    /** Messages back in the box, to be read again before they go: the chat
     *  they were written for is no longer the one here. */
    const backToBox = drafts => {
        chat.text = [chat.text.trim(), ...drafts.map(draft => draft.text)].filter(Boolean).join('\n\n');
        chat.attachments = [...chat.attachments, ...drafts.flatMap(draft => draft.attachments)];
        App.toast(i18n('chat.movedOn'), 'warning');
    };
    /** The message was refused: another device opened another chat here. */
    const chatGone = draft => {
        backToBox([draft]);
        showCurrent();
    };

    /* ---- connection ----------------------------------------------------
     * The network goes (wifi, a laptop asleep, the server restarting) and the
     * server goes on with the turn. The page waits until the server answers
     * again, then loads again in place: a turn still running is attached to,
     * one that ended is read from the chat. A message the connection took
     * before the server answered goes back to the queue. */

    /** `draft`: the message of a request that got no response. */
    const lostConnection = (draft = null) => {
        if (draft) {
            chat.messages = chat.messages.filter(message => message.key !== draft.key);
            // The server may have stored it all the same: showCurrent looks.
            queue.unshift({ ...draft, unsure: true });
        }
        // Until the page has loaded again, what is sent waits in the queue.
        chat.loaded = false;
        if (!chat.offline) {
            const offline = chat.offline = { delay: 1000, timer: null, retry: null };
            offline.retry = async () => {
                clearTimeout(offline.timer);
                // Below 500 is the server itself; a proxy says 502 while it is away.
                const reached = await fetch(apiUrl('/chat/live'), { headers: App.authHeaders() })
                    .then(response => response.status < 500, () => false);
                if (chat.offline !== offline) return;
                if (!reached) {
                    clearTimeout(offline.timer);
                    offline.delay = Math.min(offline.delay * 2, 15000);
                    offline.timer = setTimeout(offline.retry, offline.delay);
                    return;
                }
                endOffline();
                loadPage();
            };
            // Not `online` alone: it knows nothing of a VPN or of the server restarting.
            addEventListener('online', offline.retry);
            offline.timer = setTimeout(offline.retry, offline.delay);
        }
        redraw();
    };
    const endOffline = () => {
        if (!chat.offline) return;
        clearTimeout(chat.offline.timer);
        removeEventListener('online', chat.offline.retry);
        chat.offline = null;
    };
    /** A load that failed: null, and when the connection is what failed,
     *  the page waits for it. */
    const failed = error => {
        if (error.lost) lostConnection();
        return null;
    };

    /* ---- views --------------------------------------------------------- */

    // Two views loading at once (a quick click through the history): only
    // the last one asked for may draw. Until it has, a message sent goes to
    // the queue: sent at once, the load would replace the list under the
    // answer being streamed, which then wrote to a message no longer shown.
    const newView = () => {
        chat.loaded = false;
        return chat.view = {};
    };
    /** Whether the current chat may give way to another. An ordinary one goes
     *  on answering in the history; asked only when something would be lost:
     *  the answer of a temporary chat, or the messages still in the queue. */
    const mayLeave = async () => {
        const current = chat.current || await api('GET', '/sessions/current').catch(() => null);
        // On a stored chat nothing streams here: the server knows.
        const answering = current?.temporary && (chat.sending || chat.jobs?.length > 0
            || (await api('GET', '/chat/live').catch(() => null))?.active);
        const lost = answering ? 'chat.leaveTemporary' : queue.length ? 'chat.leaveQueued' : '';
        return !lost || confirmDialog({ text: i18n(lost), action: i18n('chat.leave'), danger: true });
    };
    /** Archive the current chat and start an empty one with `agentId`. What
     *  was written for the old chat does not follow. A temporary chat is
     *  deleted instead of archived, by the server. */
    const startChat = async (agentId, temporary = false) => {
        const session = await api('POST', '/sessions/new', { agent_id: agentId, temporary }).catch(() => null);
        chat.attachments = [];
        chat.skill = null;
        queue.length = 0;
        chat.begun = session?.id;
        loadSessions();
        return session;
    };
    const showCurrent = async () => {
        const view = newView();
        chat.sessionId = null;
        chat.live = false;
        let session = await api('GET', '/sessions/current').catch(failed);
        // Unreachable: what is shown stays until the page loads again.
        if (chat.view !== view || chat.offline) return;
        session ||= { messages: [] };
        // Read from the address, not from `query`: it leaves the address here,
        // so a reload cannot put away the chat that has begun since.
        if (/[?&]fresh=1\b/.test(location.hash)) {
            // "New chat" of a guest comes here with no slot in the address.
            const named = /[?&]slot=/.test(location.hash);
            const temporary = /[?&]temporary=1\b/.test(location.hash);
            history.replaceState(null, '', '#/chat' + (named ? '?slot=' + encodeURIComponent(slot) : ''));
            // A tab of VS Code takes a slot an earlier one left: with that chat
            // open on the phone, it is given another.
            if (named && VSCode.origin) {
                const left = await api('POST', '/sessions/new', { agent_id: session.agent_auto ? 'auto' : session.agent_id || '', if_unvisited: true })
                    .catch(error => (error.status === 409 ? 'visited' : null));
                if (chat.view !== view) return;
                if (left === 'visited') return VSCode.leaveSlot();
                session = left || session;
                chat.begun = left?.id;
            } else if (session.messages?.length || temporary) {
                setCurrentMeta(session);
                const leave = named || await mayLeave();
                if (chat.view !== view) return;
                if (leave) session = await startChat(session.agent_auto ? 'auto' : session.agent_id, temporary) || session;
                if (chat.view !== view) return;
            }
        }
        // An agent in the address asks for the chat with it, once per arrival:
        // afterwards the session's agent wins again, so a new chat or another
        // agent picked on the same address stays. A chat in auto mode is
        // nobody's, whoever answered last.
        const picked = urlAgent && urlAgent !== chat.urlAgentApplied && chat.agents.some(agent => agent.id === urlAgent);
        chat.urlAgentApplied = urlAgent;
        if (picked && (session.agent_auto || session.agent_id !== urlAgent)) {
            setCurrentMeta(session);
            const leave = await mayLeave();
            if (chat.view !== view) return;
            if (!leave) return location.replace('#/chat');
            session = await startChat(urlAgent) || session;
            if (chat.view !== view) return;
        }
        if (picked) chat.agentId = urlAgent;
        // "auto" has its own flag: agent_id holds who answered the last turn.
        else if (session.agent_auto) chat.agentId = 'auto';
        else if (chat.agents.some(agent => agent.id === session.agent_id)) chat.agentId = session.agent_id;
        // A deleted model falls back to the default instead of failing every send.
        chat.modelOverride = chat.models.some(model => model.id === session.model_override) ? session.model_override : null;
        // `false` is a real choice here: test presence, not truth.
        chat.reasoning = session.reasoning !== undefined ? session.reasoning : null;
        chat.mask = session.mask !== undefined ? session.mask : null;
        chat.tools = session.tools_on || [];
        chat.messages = messagesFromSession(session);
        // A message the connection took on its way: not sent twice when the
        // server did store it (it stores a message before answering).
        const head = queue[0];
        if (head?.unsure) {
            head.unsure = false;
            const asked = [...(session.messages || [])].reverse().find(message => message.role === 'user');
            if (asked?.text === head.text) queue.shift();
        }
        const strays = queue.filter(draft => draft.chat && session.id && draft.chat !== session.id);
        if (strays.length) {
            queue.splice(0, queue.length, ...queue.filter(draft => !strays.includes(draft)));
            backToBox(strays);
        }
        chat.loaded = true;
        setCurrentMeta(session);
        // Opened on a chat already read: `state` tells what came after.
        chat.presence ||= chatPresence(own, event => chat.onPresence(event));
        chat.stick = true;
        redraw();
        const live = await api('GET', '/chat/live').catch(() => null);
        if (chat.view !== view) return;
        // The answer may have ended while the page was away: then what was
        // queued goes now, otherwise when the attached answer ends.
        // Not the turn this page has begun itself in the meantime.
        if (live?.active && !chat.sending) attach();
        else sendQueued();
        watchJobs();
    };
    const showStored = async id => {
        const view = newView();
        const session = await api('GET', '/sessions/' + encodeURIComponent(id)).catch(failed);
        if (chat.view !== view || chat.offline) return;
        // A link to a chat that is gone lands on the current one, and the
        // address says so.
        if (!session) return location.replace('#/chat');
        chat.sessionId = id;
        chat.storedAgent = session.agent_auto ? 'auto' : session.agent_id || '';
        // A live channel session is read only because its channel is still
        // writing it: there is nothing to resume, and it is watched instead.
        const row = (chat.sessions || []).find(entry => entry.id === id);
        chat.live = !!row?.live;
        chat.jobs = [];
        if (row?.unread) markSeen(id);
        chat.messages = messagesFromSession(session);
        chat.loaded = true;
        chat.stick = true;
        redraw();
        watchLive(id);
        watchJobs();
    };

    /** What the page needs first. A new agent list shows the chat again (the
     *  effects below follow it): also how the page comes back after the
     *  connection. */
    const loadPage = () => Promise.all([
        api('GET', '/agents?selectable=true').catch(failed),
        // Image generators and embedders share the store and cannot chat.
        api('GET', '/models').catch(() => []),
        loadSessions(),
    ]).then(([agents, models]) => {
        if (chat.offline) return;
        chat.agents = agents || [];
        chat.models = models.filter(model => (model.kind || 'chat') === 'chat');
        redraw();
    });

    useEffect(() => {
        Voice.onchange = redraw;
        DeviceTools.onchange = () => {
            redraw();
            chat.presence?.hello();
        };
        // KaTeX is not in index.html (265 KB for a rare formula): it arrives
        // here, and redraw is what draws a formula that was shown as source.
        Markdown.preload(redraw);
        loadPage();
        return () => {
            chat.closed = true;
            chat.view = null;
            chat.presence?.close();
            mic.stopHandsFree();
            dropStreams();
            endOffline();
            mic.stopVoice(true);
            Voice.onchange = DeviceTools.onchange = null;
        };
    }, []);

    useEffect(() => {
        if (!chat.agents?.length) return;
        // Another chat ends hands-free and closes the history; the same chat
        // loaded again (a new agent list, after the connection) keeps them.
        const shown = `${shownId}/${urlAgent}/${reloads}`;
        if (chat.shown !== shown) {
            mic.stopHandsFree();
            chat.historyOpen = false;
        }
        chat.shown = shown;
        dropStreams();
        if (shownId) {
            // Coming back from a stored chat is a new arrival for the agent
            // in the address.
            chat.urlAgentApplied = null;
            showStored(shownId);
        } else showCurrent();
    }, [chat.agents, shownId, urlAgent, reloads]);

    // Something shared from another app on the phone: the address carries the
    // id of what sw.js parked (#/chat?share=...), and the files become
    // attachments of the box, not a message: what the file is for is the
    // user's to say. The id leaves the address first, so a reload cannot
    // attach the same share twice.
    useEffect(() => {
        const id = (query && query.share) || '';
        if (!id) return;
        history.replaceState(null, '', '#/chat');
        ShareTarget.take(id).then(shared => {
            if (!shared) return;
            // A shared link arrives as the page's text (often just its title)
            // plus the URL: both belong in the box, the URL only once.
            const parts = [];
            for (const part of [shared.text, shared.url]) {
                const clean = (part || '').trim();
                if (clean && !parts.some(have => have.includes(clean))) parts.push(clean);
            }
            // Something that carries a title only: that is all there is.
            const said = parts.join('\n') || (shared.title || '').trim();
            if (said) chat.text = chat.text.trimEnd() ? chat.text.trimEnd() + '\n' + said : said;
            if (shared.files.length) addFiles(shared.files);
            redraw();
        }).catch(() => { /* nothing to attach: the chat is just empty */ });
    }, [query && query.share]);

    // Which model will answer, and whether it can be told not to reason, is
    // the server's to say: it knows the agent's pin, the settings and which
    // backends are up. Unreachable means no switch, which is the truth.
    useEffect(() => {
        if (!chat.agents?.length) return;
        const query = `agent_id=${encodeURIComponent(chat.agentId)}&model_override=${encodeURIComponent(chat.modelOverride || '')}`;
        api('GET', '/chat/capabilities?' + query).catch(() => null).then(caps => {
            chat.caps = caps;
            Voice.serverLanguages = caps?.speak || [];
            // A model with no switch: stop sending a stale preference to it.
            if (!caps?.reasoning) chat.reasoning = null;
            redraw();
        });
    }, [chat.agents, chat.agentId, chat.modelOverride]);

    // What the "+" offers depends on the agent: its grant says what is on,
    // what would be lent, which skills take the chat to another agent.
    useEffect(() => {
        if (!chat.agents?.length) return;
        const agentId = chat.agentId;
        api('GET', '/chat/inject?agent_id=' + encodeURIComponent(agentId)).catch(() => null).then(data => {
            if (chat.agentId !== agentId) return;
            chat.inject = data;
            chat.injectFor = agentId;
            redraw();
        });
    }, [chat.agents, chat.agentId]);

    // Answers start and end in other tabs and channels too. What is running is
    // cheap to ask, the history is not: read again only when they disagree.
    useInterval(async () => {
        if (document.hidden || chat.offline) return;
        const turns = await App.api('GET', '/system/activity').catch(() => null);
        if (!turns || chat.closed) return;
        const busy = turns.map(turn => turn.session_id).sort();
        const changed = busy.join() !== chat.busy.join();
        chat.busy = busy;
        if (changed || (chat.sessions || []).some(session => session.running !== busy.includes(session.id))) loadSessions();
    }, 4000);

    // Follow the bottom while the reader is there; leave them where they
    // scrolled to otherwise.
    useLayoutEffect(() => {
        if (chat.stick && box.current) box.current.scrollTop = box.current.scrollHeight;
    });
    useLayoutEffect(() => {
        const area = input.current;
        if (!area) return;
        area.style.height = 'auto';
        area.style.height = Math.min(area.scrollHeight + 2, 200) + 'px';
    }, [chat.text]);

    /* ---- actions ------------------------------------------------------- */

    const newChat = async (temporary = false) => {
        // A guest leaves the other device's chat where it is.
        if (guest) {
            location.hash = '#/chat?fresh=1' + (temporary ? '&temporary=1' : '');
            return;
        }
        if (!await mayLeave()) return;
        await startChat(chat.agentId, temporary);
        if (location.hash.startsWith('#/chat/session/')) location.hash = '#/chat';
        else setReloads(n => n + 1);
    };
    const exportShown = () => {
        const shown = viewing() ? (chat.sessions || []).find(row => row.id === chat.sessionId) : chat.current;
        const agentId = viewing() ? chat.storedAgent : chat.agentId;
        return exportChat({
            title: shown?.title || i18n('chat.untitled'), agent: agentId === 'auto' ? i18n('chat.agentAuto') : name(agentId),
            messages: chat.messages.filter(message => !message.hidden), name,
        }).catch(error => App.toast(error.message, 'danger'));
    };
    /** "Keep this chat": the temporary chat becomes an ordinary one. Refused
     *  while an answer is being written (the server says so). */
    const keepChat = async () => {
        const session = await api('POST', '/sessions/current/keep').catch(error => { App.toast(error.message, 'danger'); });
        if (!session) return;
        setCurrentMeta(session);
        App.toast(i18n('chat.temporaryKept'), 'success');
        redraw();
    };
    const remove = async session => {
        const title = session.title || i18n('chat.untitled');
        if (!await confirmDialog({ text: i18n('chat.deleteConfirm', { title }), action: i18n('common.delete'), danger: true })) return;
        await api('DELETE', '/sessions/' + encodeURIComponent(session.id)).catch(error => App.toast(error.message, 'danger'));
        await loadSessions();
        if (session.id === chat.sessionId) location.hash = '#/chat';
    };
    /** Put chats away from the history, or bring them back; Undo does the
     *  opposite on the ones that changed.
     *  @param {string[]} ids @param {boolean} archived @param {boolean} [undoing] */
    const archive = async (ids, archived, undoing) => {
        const done = await api('POST', '/sessions/archive', { ids, archived }).catch(error => { App.toast(error.message, 'danger'); });
        await loadSessions();
        const n = done?.changed.length;
        if (!n || undoing) return;
        App.toast(!archived ? i18n('chat.unarchivedDone') : n === 1 ? i18n('chat.archivedOne') : i18n('chat.archivedMany', { n }), 'success',
                  { label: i18n('common.undo'), onClick: () => archive(done.changed, !archived, true) });
    };
    const resume = async () => {
        if (!await mayLeave()) return;
        await api('POST', `/sessions/${encodeURIComponent(chat.sessionId)}/resume`).catch(error => App.toast(error.message, 'danger'));
        chat.attachments = [];
        queue.length = 0;
        loadSessions();
        location.hash = '#/chat';
    };
    /** The message with the picked skill in front, as written by hand: the
     *  server reads it. Typed or spoken, the skill is used up by sending. */
    const skillText = text => withSkill(chat.skill, text);
    const uploading = () => chat.attachments.some(attachment => attachment.uploading);
    /** What the box holds, taken out of it; null when it is empty or a file
     *  is still on its way (the message would go without it). */
    const takeDraft = () => {
        const text = skillText(chat.text.trim());
        if (viewing() || uploading() || (!text && !chat.attachments.length)) return null;
        const draft = { key: messageKey(), text, attachments: chat.attachments, chat: chat.current?.id };
        chat.text = '';
        chat.attachments = [];
        chat.skill = null;
        chat.skillPath = '';
        return draft;
    };
    /** While an answer is coming, or the chat is still loading, sending
     *  means queueing: it goes when the answer ends, or the chat is shown. */
    const submit = () => {
        const draft = takeDraft();
        if (!draft) return;
        if (!chat.sending && chat.loaded) return send(draft.text, draft.attachments);
        queue.push(draft);
        chat.stick = true;
        redraw();
    };
    const sendQueued = () => {
        if (chat.sending || !chat.loaded || viewing() || !queue.length) return;
        const next = queue.shift();
        send(next.text, next.attachments, next.transcribed, next.language);
    };
    /** Stop the answer and send `draft` at once: first in the queue, then
     *  Stop, and the answer's end sends it. The part already written stays,
     *  in the chat and in what the model reads next (the server keeps it). */
    const interrupt = draft => {
        if (!draft) return;
        const at = queue.indexOf(draft);
        if (at >= 0) queue.splice(at, 1);
        queue.unshift(draft);
        if (!chat.sending) return sendQueued();
        redraw();
        api('POST', '/chat/stop').catch(() => null);
    };
    /** Stop the answer on screen: the current chat's, or a stored one's. */
    const stopAnswer = () => {
        Voice.stop();
        api('POST', '/chat/stop' + (viewing() ? '?session_id=' + encodeURIComponent(chat.sessionId) : '')).catch(() => null);
    };
    /** Regenerate and edit both rewind the stored chat to a user turn, then
     *  send again through the normal path: the server never re-runs alone. */
    const rewind = async (turn, text) => {
        if (chat.sending || viewing()) return;
        const result = await api('POST', '/sessions/current/rewind', { user_turn: turn, chat_id: chat.current?.id })
            .catch(error => { App.toast(i18n('chat.errorPrefix', { msg: error.message }), 'danger'); });
        if (!result) return;
        chat.messages = messagesFromSession(result.session);
        // An edited voice message is typed text now: its recording no longer
        // says the same thing, so it stays behind. Regenerating keeps both.
        const original = result.message;
        const wasVoice = !!original.transcribed && text === undefined;
        const attachments = (original.attachments || [])
            .filter(attachment => wasVoice || !original.transcribed || attachment.kind !== 'audio');
        send(text ?? original.text, attachments.map(forSend), wasVoice);
    };

    /* ---- voice and hands-free ------------------------------------------
     * A spoken message, and the conversation with the microphone open:
     * lib/chat-voice.js. It works on this page's chat, and a spoken message
     * leaves the way a typed one does. */

    const mic = voiceControl({ chat, redraw, viewing, skillText, send, interrupt, queue, api });

    const addFiles = async files => {
        for (const file of files) {
            if (file.size > MAX_FILE) {
                pushMessage({ role: 'error', key: messageKey(), text: i18n('chat.fileTooLarge', { name: file.name }), ts: localIso() });
                continue;
            }
            // Its chip shows at once and becomes the attachment when the
            // upload ends; removed meanwhile, it stays removed.
            const pending = { name: file.name, uploading: true };
            chat.attachments = [...chat.attachments, pending];
            redraw();
            try {
                const done = await uploadAttachment(file);
                chat.attachments = chat.attachments.map(attachment => attachment === pending ? done : attachment);
            } catch (error) {
                chat.attachments = chat.attachments.filter(attachment => attachment !== pending);
                pushMessage({ role: 'error', key: messageKey(), text: i18n('chat.readError', { name: file.name, error: error.message }), ts: localIso() });
            }
            redraw();
        }
    };
    const paste = event => {
        if (viewing()) return;
        const data = event.clipboardData;
        if (!data) return;
        // Clipboard pictures often come without a name: give each its own.
        const images = [...data.items].filter(item => item.kind === 'file' && item.type.startsWith('image/'))
            .map(item => {
                const blob = item.getAsFile();
                if (!blob || blob.name) return blob;
                const extension = item.type.split('/')[1].split(';')[0] || 'png';
                return new File([blob], `${i18n('chat.pastedImage')}-${++chat.pasted}.${extension}`, { type: item.type });
            }).filter(Boolean);
        const text = data.getData('text/plain');
        if (images.length) {
            event.preventDefault();
            addFiles(images);
        } else if (text.length > PASTE_AS_FILE) {
            event.preventDefault();
            chat.attachments = [...chat.attachments, { name: `${i18n('chat.pastedText')}-${++chat.pasted}.txt`, kind: 'text', data: text, mime: 'text/plain' }];
            redraw();
        }
    };
    const drop = event => {
        event.preventDefault();
        chat.dragging = false;
        if (!viewing() && event.dataTransfer?.files?.length) addFiles(event.dataTransfer.files);
        else redraw();
    };
    const dragOver = event => {
        if (viewing() || ![...(event.dataTransfer?.types || [])].includes('Files')) return;
        event.preventDefault();
        if (!chat.dragging) {
            chat.dragging = true;
            redraw();
        }
    };
    const toggleDevice = async tool => {
        if (tool.name === 'shared') return DeviceTools.share(!DeviceTools.shared);
        if (!await DeviceTools.toggle(tool.name)) App.toast(i18n('chat.deviceRefused', { tool: i18n(tool.label) }), 'warning');
    };
    const toggleTool = id => {
        chat.tools = chat.tools.includes(id) ? chat.tools.filter(each => each !== id) : [...chat.tools, id];
        redraw();
    };
    /** A skill for the next message, from the "+" or the `/` list: what was
     *  typed as `/name` becomes its label. It may take the chat to the agent
     *  that runs it, or lend the chat the tools it lacks. `path`: the one it
     *  asks for, when it is known already. */
    const pickSkill = (skill, path = '') => {
        dropSkill();
        chat.skill = skill;
        if (/^\/\S*$/.test(chat.text)) chat.text = '';
        if (skill.runs_on) {
            chat.agentId = skill.runs_on;
            chat.reasoning = null;
        }
        chat.tools = [...new Set([...chat.tools, ...skill.lend])];
        chat.menu = null;
        redraw();
        input.current?.focus();
        if (path) setSkillPath(quotedPath(path));
        else if (skill.argument_path) pickSkillPath();
    };
    /** No skill, and not its path either: alone it would be a message. */
    const dropSkill = () => {
        chat.text = textAfterPath();
        chat.skill = null;
        chat.skillPath = '';
        redraw();
    };
    const textAfterPath = () => (chat.skillPath && chat.text.startsWith(chat.skillPath)
        ? chat.text.slice(chat.skillPath.length).trimStart() : chat.text);
    /** Text with a path in it, in the box. A sandboxed agent reads the whole
     *  disk and writes in two folders: said now, not by a failed turn. */
    const showPath = text => {
        chat.text = text;
        redraw();
        input.current?.focus();
        const agent = chat.agents.find(each => each.id === chat.agentId);
        if (agent?.sandbox) App.toast(i18n('pathPicker.sandboxed', { agent: name(agent.id) }), 'warning');
    };
    /** The path the picked skill asks for, first in the message: its first
     *  argument. Chosen again, it replaces the one before. */
    const pickSkillPath = async () => {
        const skill = chat.skill;
        const path = await pickPathText(skill.argument_path);
        if (path === null || chat.skill !== skill) return;
        setSkillPath(path);
    };
    const setSkillPath = path => {
        const rest = textAfterPath();
        chat.skillPath = path;
        showPath(path + ' ' + rest.trimStart());
    };
    /** From the "+": a path where the cursor is. */
    const insertPath = async () => {
        chat.menu = null;
        redraw();
        const at = input.current?.selectionStart ?? chat.text.length;
        const path = await pickPathText('any');
        if (path !== null) insertAt(at, path);
    };
    const insertAt = (at, path) => {
        const before = chat.text.slice(0, at);
        showPath(before + (/\S$/.test(before) ? ' ' : '') + path + ' ' + chat.text.slice(at).trimStart());
    };
    /** In VS Code: a chat begun here opens the editor's project by itself, with
     *  the agent that writes code, or the main one where that is gone. What the
     *  user sends from the editor, or has typed already, waits in the box. */
    const takeFromEditor = () => {
        if (!chat.loaded || viewing()) return;
        if (VSCode.folder && !chat.messages.length && chat.projectFor !== chat.current?.id) {
            const agent = ['coder', 'master'].find(id => chat.agents.some(each => each.id === id));
            if (agent && chat.agentId !== agent) {
                chat.agentId = agent;
                chat.reasoning = null;
                return redraw();
            }
            // What the skill needs is known per agent.
            if (chat.injectFor !== chat.agentId) return;
            chat.projectFor = chat.current?.id;
            const skill = chat.inject?.skills.find(each => each.id === 'project');
            if (skill && !skill.missing.length) openProject(skill);
        }
        for (const text of VSCode.inserts.splice(0)) insertAt(chat.text.length, text);
    };
    const openProject = skill => {
        // Emptied by another device, or brought back with the tab: whoever is
        // there writes the first message.
        if (chat.begun !== chat.current?.id) return pickSkill(skill, VSCode.folder);
        const typed = chat.text;
        chat.text = '';
        pickSkill(skill, VSCode.folder);
        submit();
        chat.text = typed;
        redraw();
    };
    useEffect(takeFromEditor);
    useEffect(() => {
        VSCode.onchange = redraw;
        return () => { VSCode.onchange = null; };
    }, []);
    useEffect(() => {
        if (VSCode.elsewhere) App.toast(i18n('chat.projectElsewhere', { path: VSCode.elsewhere }), 'warning');
    }, [VSCode.elsewhere]);
    const shownTitle = chat.messages.length ? chat.current?.title || '' : '';
    const answering = chat.sending || chat.running;
    useEffect(() => VSCode.status({ title: shownTitle, busy: answering }), [VSCode.origin, shownTitle, answering]);
    /** The skills the `/` at the start of the message lists, while the first
     *  word is still being typed. */
    const slashMatches = () => {
        const typed = /^\/(\S*)$/.exec(chat.text);
        if (!typed || chat.skill || viewing() || !chat.inject || chat.text === chat.slashClosed) return [];
        return matchSkills(chat.inject.skills, typed[1]);
    };
    const keys = event => {
        const matches = slashMatches();
        if (matches.length) {
            const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
            if (step) {
                event.preventDefault();
                chat.slashActive = (chat.slashActive + step + matches.length) % matches.length;
                return redraw();
            }
            if ((event.key === 'Enter' && !event.shiftKey) || event.key === 'Tab') {
                event.preventDefault();
                const skill = matches[Math.min(chat.slashActive, matches.length - 1)];
                if (!skill.missing.length) pickSkill(skill);
                return;
            }
            if (event.key === 'Escape') {
                chat.slashClosed = chat.text;
                return redraw();
            }
        }
        // A touch keyboard has no Shift+Enter: there Enter is a new line.
        if (event.key === 'Enter' && !event.shiftKey && !isTouch()) {
            event.preventDefault();
            submit();
        }
    };

    /* ---- view ---------------------------------------------------------- */

    // The server out of reach, with a way to try now (a server restarting
    // sends no `online` event, and the wait between tries grows).
    const offlineBar = chat.offline && html`<${NoticeBar} icon="bi-wifi-off" text=${i18n('chat.offline')}>
        <button type="button" class="btn btn-sm btn-outline-secondary" onClick=${chat.offline.retry}>${i18n('chat.offlineRetry')}</button>
    <//>`;
    if (chat.agents === undefined) return html`<div class="text-center mt-5">${offlineBar || html`<span class="spinner-border"></span>`}</div>`;
    if (!chat.agents.length) {
        return html`<div class="text-center mt-5">
            <h4>${i18n('chat.noAgents')}</h4>
            <p class="text-secondary">${i18n('chat.createFirst')}</p>
            <a href="#/agents/edit" class="btn btn-primary">${i18n('chat.createAgent')}</a>
        </div>`;
    }

    const caps = chat.caps;
    const readOnly = viewing();
    // Whose chat this is: the agent a stored chat was held with, the one
    // picked to answer otherwise.
    const shownAgentId = readOnly ? chat.storedAgent : chat.agentId;
    const shownAgent = chat.agents.find(agent => agent.id === shownAgentId);
    const shownAgentName = shownAgentId === 'auto' ? i18n('chat.agentAuto') : name(shownAgentId);
    const shownAgentText = shownAgentId === 'auto' ? i18n('chat.agentAutoHint') : I18n.native(shownAgent?.description);
    // A pick wins over the agent's own model too; with no pick, an agent
    // that fixes its model answers with it, and the empty option says so.
    const pinned = !!(caps?.pinned && caps.model_id);
    // The default is down and another model stands in for it.
    const fallback = !chat.modelOverride && caps?.fallback_note;
    const reasoningOn = reasoningChoice() ?? caps?.reasoning_default ?? true;
    // The shield (server/app/engine/privacy.py): the chat's own choice, else
    // the model's flag, and a model set to "always" is not talked out of it.
    // On Auto with no model picked, the model is known only once the message
    // is routed: an untouched shield then follows it (null).
    const modelKnown = chat.agentId !== 'auto' || !!chat.modelOverride;
    const maskAlways = modelKnown && caps?.masking === 'always';
    const maskOn = maskAlways || (chat.mask ?? (modelKnown ? caps?.masking === 'on' : null));
    const maskState = maskAlways ? 'Always' : maskOn ? 'On' : maskOn === null ? 'Follows' : 'Off';
    // Recordings cannot be masked: they go as they are, shield or not. A
    // picture, with the shield on, is covered where its text can be read and
    // is not sent when it cannot; with the shield OFF it goes exactly as it
    // is, which is the case the line under the box has to name — an identity
    // card in a chat that believes it is protected is the one picture nobody
    // should send without knowing.
    const mediaUnmasked = maskOn !== false && chat.attachments.some(attachment => attachment.kind === 'audio');
    const picturesUnmasked = maskOn === false && chat.attachments.some(attachment => attachment.kind === 'image');
    const lastContext = [...chat.messages].reverse().find(message => message.role === 'assistant' && message.context)?.context;
    const visible = chat.messages.filter(message => !message.hidden);
    const masked = maskedByMessage(visible);
    const lastAnswer = [...visible].reverse().find(message => message.role === 'assistant');
    // Regenerating re-sends the last user turn: not a job's report, which
    // nobody typed and which a second run would not reproduce.
    const lastAsked = [...visible].reverse().find(message => message.role === 'user');
    const hasDraft = !!(chat.text.trim() || chat.attachments.length || chat.skill);
    const voice = chat.voice;
    const hands = chat.handsFree;
    const showMic = !readOnly && !!caps?.transcribe && Microphone.available();
    const handsState = !hands?.listener ? null
        : hands.listener.state === 'hearing' ? 'Hearing'
        : hands.transcribing ? 'Transcribing'
        : Voice.current !== null ? 'Speaking' : 'Listening';
    const canListen = Voice.available();
    // The device's own tools, when the agent accepts them. Those that are on
    // are labels above the box: what is being shared must always be in sight.
    const deviceTools = !readOnly && caps?.device_tools ? DeviceTools.available() : [];
    const deviceOn = deviceTools.filter(tool => DeviceTools.isOn(tool.name));
    const lent = caps?.device_tools ? DeviceTools.labels(chat.lent) : [];
    const sharing = { name: 'shared', icon: 'bi-broadcast', label: 'chat.deviceShared', on: DeviceTools.shared };
    const slash = slashMatches();
    const toolRow = id => (chat.inject?.tools || []).find(tool => tool.id === id);
    const skills = chat.inject?.skills || NO_SKILLS;
    const cloudModel = !!chat.models.find(model => model.id === caps?.model_id)?.cloud;
    const elapsed = voice ? Math.floor((Date.now() - voice.started) / 1000) : 0;
    let userTurn = 0;

    // Who answers, and how full its context is: above the messages, or in the
    // box in VS Code, where the height is what lacks.
    const pickers = html`${readOnly
            // A stored chat has nothing to pick: it says who answered.
            ? html`<span class="fw-semibold text-truncate">${shownAgentName}</span>`
            : html`<select class="form-select chat-agent-select" aria-label=${i18n('nav.agents')} value=${chat.agentId}
                onChange=${event => {
                    // The lightbulb starts again from the new agent's own
                    // setting: a choice made for one agent is not one for all.
                    chat.agentId = event.target.value; chat.reasoning = null; redraw();
                }}>
            <option value="auto">${i18n('chat.agentAuto')}</option>
            ${chat.agents.map(agent => html`<option value=${agent.id}>${App.agentName(agent)}</option>`)}
        </select>`}
        ${!readOnly && chat.models.length > 0 && html`<select class=${'form-select chat-model-select' + (chat.modelOverride ? ' border-primary' : fallback ? ' border-warning' : '')}
                aria-label=${i18n('chat.modelTitle')} value=${chat.modelOverride || ''}
                title=${fallback || i18n('chat.modelTitle')}
                onChange=${event => { chat.modelOverride = event.target.value || null; redraw(); }}>
            <option value="">${!chat.modelOverride && caps?.model_name
                ? localityMark(chat.models.find(model => model.id === caps.model_id))
                    + i18n(pinned ? 'chat.modelAgentNamed' : fallback ? 'chat.modelDefaultFallback' : 'chat.modelDefaultNamed', { model: caps.model_name })
                : i18n('chat.modelDefault')}</option>
            ${chat.models.map(model => html`<option value=${model.id}>${localityMark(model)}${model.name || model.id}</option>`)}
        </select>`}
        <${ContextGauge} context=${lastContext} />`;
    const inEditor = ThemeManager.editor;
    VSCode.commands = {
        history: () => { chat.historyOpen = !chat.historyOpen; redraw(); },
        temporaryChat: () => newChat(true),
        exportChat: () => { if (!chat.sending && visible.length) exportShown(); },
    };

    return html`<div class="chat-layout mx-auto">
        <${ChatHistory} sessions=${chat.sessions} currentUrl=${currentUrl} active=${chat.sessionId || ''} name=${name}
                        current=${chat.current && { ...chat.current, running: (chat.sending && !viewing()) || chat.busy.includes(chat.current.id) }}
                        open=${chat.historyOpen} onClose=${() => { chat.historyOpen = false; redraw(); }} onDelete=${remove} onArchive=${archive} />
        <div class=${'d-flex flex-column w-100 chat-wrap' + (chat.dragging ? ' drop-target' : '')}
             onDragOver=${dragOver} onDragLeave=${event => { if (!event.currentTarget.contains(event.relatedTarget)) { chat.dragging = false; redraw(); } }} onDrop=${drop}>
            ${!inEditor && html`<div class="chat-head">
                <button type="button" class="btn btn-outline-secondary history-open" title=${i18n('chat.historyTitle')} aria-label=${i18n('chat.historyTitle')}
                        onClick=${() => { chat.historyOpen = true; redraw(); }}><i class="bi bi-clock-history"></i></button>
                <img class="agent-avatar me-1" src=${App.avatarUrl(shownAgent)} alt="" />
                ${pickers}
                <div class="btn-group flex-shrink-0 ms-auto">
                    <button type="button" class="btn btn-outline-primary text-nowrap" title=${i18n('chat.newChatTitle')} onClick=${() => newChat()}>
                        <i class="bi bi-plus-lg"></i><span class="d-none d-md-inline"> ${i18n('chat.newChat')}</span></button>
                    <button type="button" class="btn btn-outline-primary dropdown-toggle dropdown-toggle-split" data-bs-toggle="dropdown"
                            aria-expanded="false" aria-label=${i18n('common.actions')}></button>
                    <ul class="dropdown-menu dropdown-menu-end">
                        <li><button type="button" class="dropdown-item" onClick=${() => newChat(true)}>
                            <i class="bi bi-incognito"></i> ${i18n('chat.newTemporaryChat')}</button></li>
                        <li><button type="button" class="dropdown-item" disabled=${chat.sending || !visible.length} onClick=${exportShown}>
                            <i class="bi bi-filetype-html"></i> ${i18n('chat.exportHtml')}</button></li>
                    </ul>
                </div>
            </div>`}
            ${guest && html`<${NoticeBar} icon="bi-pc-display" text=${i18n(chat.lent.length ? 'chat.guestBanner' : 'chat.guestBannerNoTools')}>
                <a class="btn btn-sm btn-outline-secondary" href="#/chat">${i18n('chat.guestLeave')}</a>
            <//>`}
            ${!readOnly && chat.current?.temporary && html`<${NoticeBar} icon="bi-incognito" text=${i18n('chat.temporaryBanner')}>
                <button type="button" class="btn btn-sm btn-success" onClick=${keepChat} title=${i18n('chat.temporaryKeep')}>
                    <i class="bi bi-floppy"></i><span class="d-none d-sm-inline"> ${i18n('chat.temporaryKeep')}</span></button>
                <button type="button" class="btn btn-sm btn-outline-danger" onClick=${() => newChat()} title=${i18n('chat.temporaryEnd')}>
                    <i class="bi bi-trash3"></i><span class="d-none d-sm-inline"> ${i18n('chat.temporaryEnd')}</span></button>
            <//>`}
            ${readOnly && html`<div class="alert alert-warning py-1 px-2 mb-2 chat-banner">
                <i class="bi bi-clock-history"></i> ${i18n(chat.live ? 'chat.liveBanner' : 'chat.archivedBanner')}
                ${!chat.live && html` <button type="button" class="btn btn-link btn-sm p-0 align-baseline" onClick=${resume}>${i18n('chat.resume')}</button> ·`}
                <a href="#/chat" class="ms-1">${i18n('chat.backToCurrent')}</a> ·
                <button type="button" class="btn btn-link btn-sm p-0 align-baseline text-danger"
                        onClick=${() => remove({ id: chat.sessionId, title: (chat.sessions || []).find(row => row.id === chat.sessionId)?.title })}>${i18n('common.delete')}</button>
            </div>`}
            <${AskedBar} box=${box} asked=${visible.filter(message => message.role === 'user' && !message.job)} />
            <div class="chat-messages flex-grow-1 overflow-auto mb-2" ref=${box}
                 onScroll=${event => { const el = event.currentTarget; chat.stick = el.scrollHeight - el.scrollTop - el.clientHeight < 80; }}>
                ${shownAgentId && html`<div class="chat-agent-card">
                    <img class="agent-avatar agent-avatar-lg" src=${App.avatarUrl(shownAgent)} alt="" />
                    <div class="agent-card-text">
                        <div class="fw-semibold">${shownAgentName}
                            ${shownAgent?.live && html` <span class="badge text-bg-success ms-1">${i18n('agents.liveBadge')}</span>`}</div>
                        ${shownAgentText && html`<div class="small text-secondary">${shownAgentText}</div>`}
                    </div>
                    ${shownAgent && html`<a class="chat-agent-edit" href=${'#/agents/edit/' + encodeURIComponent(shownAgent.id)}
                        title=${i18n('chat.agentSettings')} aria-label=${i18n('chat.agentSettings')}><i class="bi bi-gear"></i></a>`}
                </div>`}
                ${visible.map((message, index) => {
                    const turn = message.role === 'user' ? userTurn++ : null;
                    return html`<${ChatMessage} key=${message.key} msg=${message} rev=${message.rev} name=${name} avatar=${avatar} skills=${skills}
                        actions=${!chat.sending} canEdit=${!readOnly && !chat.sending} followed=${index < visible.length - 1}
                        onEdit=${text => rewind(turn, text)}
                        canRegenerate=${!readOnly && message === lastAnswer && !lastAsked?.job} onRegenerate=${() => rewind(-1)}
                        canListen=${canListen} reading=${Voice.current === message.key} masked=${masked.get(message)} />`;
                })}
            </div>
            ${!readOnly && queue.length > 0 && html`<div class="chat-queue mb-2">
                ${queue.map(item => html`<div class="msg msg-user msg-queued" key=${'queued-' + item.key}>
                    ${item.attachments.length > 0 && html`<div class="small mb-1">${item.attachments.map(attachment =>
                        html`<span class="me-2"><i class=${'bi ' + (attachment.kind === 'audio' ? 'bi-mic' : 'bi-paperclip')}></i> ${attachment.name}</span>`)}</div>`}
                    ${item.text && html`<${UserText} text=${item.text} skills=${skills} />`}
                    <div class="msg-actions msg-queued-bar">
                        <span class="me-auto"><i class="bi bi-hourglass-split"></i> ${i18n('chat.queued')}</span>
                        <button type="button" class="btn msg-act" title=${i18n('chat.stopAndSend')} aria-label=${i18n('chat.stopAndSend')}
                                onClick=${() => interrupt(item)}><i class="bi bi-skip-forward-fill"></i></button>
                        <button type="button" class="btn msg-act" title=${i18n('chat.unqueue')} aria-label=${i18n('chat.unqueue')}
                                onClick=${() => { queue.splice(queue.indexOf(item), 1); redraw(); }}><i class="bi bi-x-lg"></i></button>
                    </div>
                </div>`)}
            </div>`}
            ${!readOnly && chat.jobs?.length > 0 && html`<div class="chat-jobs mb-2">
                <span class="text-secondary"><i class="bi bi-hourglass-split"></i> ${i18n('chat.jobsRunning')}:</span>
                ${chat.jobs.map(job => html`<span class="chat-job" key=${job.id} title=${job.tool ? job.tool + ': ' + job.prompt : job.prompt}>
                    ${job.tool
                        ? html`<i class="bi bi-terminal"></i><code class="chat-job-command">${job.prompt}</code>`
                        : html`<a href=${'#/chat/session/' + encodeURIComponent(job.session_id)}>${name(job.agent_id)}</a>`}
                    ${job.turns > 0 && html` <span class="text-secondary">${i18n('chat.jobTurn', { n: job.turns + 1 })}</span>`}
                    ${job.phase === 'work' && html`<button type="button" class="btn btn-sm btn-outline-danger chat-job-stop"
                            title=${i18n('chat.jobStop')} aria-label=${i18n('chat.jobStop')} onClick=${() => stopJob(job)}><i class="bi bi-stop-fill"></i></button>`}
                </span>`)}
            </div>`}
            ${!readOnly && (chat.attachments.length > 0 || chat.skill || chat.tools.length > 0 || deviceOn.length > 0 || lent.length > 0) && html`<div class="d-flex flex-wrap gap-2 mb-2">
                ${chat.skill && html`<${SkillChip} skill=${chat.skill} agent=${chat.skill.runs_on && name(chat.skill.runs_on)}
                    onPath=${pickSkillPath} onRemove=${dropSkill} />`}
                ${chat.tools.map(id => {
                    const lent = toolRow(id)?.state === 'lend';
                    return html`<${AttachChip} key=${'tool-' + id} icon="bi-tools" tone=${lent ? 'warning' : 'light'}
                        title=${toolRow(id)?.description || id}
                        label=${(toolRow(id)?.name || id) + (lent ? ' · ' + i18n('chat.toolLent') : '')}
                        onRemove=${() => toggleTool(id)} />`;
                })}
                ${deviceOn.map(tool => html`<${AttachChip} key=${'device-' + tool.name} icon=${tool.icon}
                    label=${i18n(tool.label)} onRemove=${() => toggleDevice(tool)} />`)}
                ${deviceOn.length > 0 && sharing.on && html`<${AttachChip} key="shared" icon=${sharing.icon}
                    label=${i18n(sharing.label)} onRemove=${() => toggleDevice(sharing)} />`}
                ${lent.length > 0 && html`<${AttachChip} key="lent" icon="bi-pc-display"
                    label=${i18n('chat.lentTools', { tools: lent.join(', ') })} />`}
                ${chat.attachments.map((attachment, index) => html`<${AttachChip} key=${index}
                    busy=${attachment.uploading}
                    image=${attachment.kind === 'image' ? attachment.data : undefined}
                    icon=${attachment.kind === 'image' ? undefined : 'bi-file-earmark-text'}
                    label=${attachment.name}
                    onRemove=${() => { chat.attachments = chat.attachments.filter((_, n) => n !== index); redraw(); }} />`)}
            </div>`}
            ${!readOnly && mediaUnmasked && html`<div class="form-text text-warning-emphasis mt-0 mb-2">
                <i class="bi bi-exclamation-triangle"></i> ${i18n('chat.maskMedia')}</div>`}
            ${!readOnly && picturesUnmasked && html`<div class="form-text text-warning-emphasis mt-0 mb-2">
                <i class="bi bi-exclamation-triangle"></i> ${i18n('chat.maskMediaPicture')}</div>`}
            ${offlineBar}
            ${chat.usedBy > 0 && html`<${NoticeBar} icon="bi-broadcast" text=${i18n('chat.toolsUsed')}>
                <button type="button" class="btn btn-sm btn-outline-danger"
                        onClick=${() => { api('POST', '/chat/stop').catch(() => null); toolsFree(); }}>${i18n('chat.stop')}</button>
            <//>`}
            ${handsState && html`<${NoticeBar} icon=${handsState === 'Hearing' ? 'bi-mic-fill voice-recording' : 'bi-headset'}
                    text=${i18n('chat.handsFree' + handsState)}>
                <button type="button" class="btn btn-sm btn-outline-danger" onClick=${mic.stopHandsFree}>${i18n('chat.handsFreeEnd')}</button>
            <//>`}
            <div class="input-group chat-composer">
                <${InjectMenu} open=${slash.length ? 'slash' : chat.menu} data=${chat.inject} query=${chat.text.slice(1)}
                    active=${Math.min(chat.slashActive, slash.length - 1)} chatTools=${chat.tools} disabled=${readOnly} name=${name}
                    device=${deviceTools.length ? [...deviceTools.map(tool => ({ ...tool, on: DeviceTools.isOn(tool.name) })), sharing] : []} cloud=${cloudModel}
                    on=${{
                        toggle: () => { chat.menu = chat.menu ? null : 'menu'; redraw(); },
                        close: () => { chat.menu = null; if (slash.length) chat.slashClosed = chat.text; redraw(); },
                        attach: () => { chat.menu = null; redraw(); fileInput.current.click(); },
                        pickPath: insertPath, pickSkill, toggleTool, toggleDevice,
                    }} />
                ${showMic && Microphone.canListen() && html`<button type="button"
                        class=${'btn ' + (hands ? 'btn-outline-primary active' : 'btn-outline-secondary')} aria-pressed=${!!hands} disabled=${!!voice}
                        title=${i18n('chat.handsFreeTitle')} aria-label=${i18n('chat.handsFree')} onClick=${mic.handsFree}><i class="bi bi-headset"></i></button>`}
                ${showMic && !hands && (!voice
                    ? html`<button class="btn btn-outline-secondary" type="button" title=${i18n('chat.voiceTitle')} aria-label=${i18n('chat.voiceTitle')}
                                   onClick=${mic.record}><i class="bi bi-mic"></i></button>`
                    : voice.state === 'recording'
                    ? html`<button class="btn btn-danger voice-recording" type="button" title=${i18n('chat.voiceStop')} aria-label=${i18n('chat.voiceStop')}
                                   onClick=${() => mic.stopVoice(false)}><i class="bi bi-mic-fill"></i> <span class="voice-time">${Math.floor(elapsed / 60)}:${String(elapsed % 60).padStart(2, '0')}</span></button>
                           <button class="btn btn-outline-secondary" type="button" title=${i18n('chat.voiceCancel')} aria-label=${i18n('chat.voiceCancel')}
                                   onClick=${() => mic.stopVoice(true)}><i class="bi bi-x-lg"></i></button>`
                    : html`<button class="btn btn-outline-secondary" type="button" disabled title=${i18n('chat.voiceTranscribing')} aria-label=${i18n('chat.voiceTranscribing')}>
                                   <span class="spinner-border spinner-border-sm"></span></button>`)}
                ${inEditor && pickers}
                <textarea ref=${input} class="form-control" rows="1" value=${chat.text} disabled=${readOnly}
                          placeholder=${i18n(readOnly ? 'chat.archivedPlaceholder' : 'chat.inputPlaceholder')} aria-label=${i18n('chat.inputPlaceholder')}
                          onInput=${event => { chat.text = event.target.value; chat.slashActive = 0; redraw(); }} onKeyDown=${keys} onPaste=${paste}></textarea>
                ${caps && !readOnly && html`<button type="button" class=${'btn ' + (maskOn ? 'btn-outline-success active' : 'btn-outline-secondary')}
                        aria-pressed=${!!maskOn} title=${i18n('chat.mask' + maskState)} aria-label=${i18n('chat.mask')}
                        onClick=${event => {
                            // Not disabled: a disabled button shows no title, and on a phone the flash is the only way to say why.
                            if (maskAlways) return App.flash(event.currentTarget, i18n('chat.maskAlways'));
                            chat.mask = !maskOn; redraw();
                            App.flash(event.currentTarget, i18n(chat.mask ? 'chat.maskNowOn' : 'chat.maskNowOff'));
                        }}><i class=${'bi ' + { Always: 'bi-shield-lock-fill', On: 'bi-shield-fill-check', Follows: 'bi-shield', Off: 'bi-shield-slash' }[maskState]}></i></button>`}
                ${caps?.reasoning && !readOnly && html`<button type="button" class=${'btn ' + (reasoningOn ? 'btn-outline-warning active' : 'btn-outline-secondary')}
                        aria-pressed=${reasoningOn} title=${i18n('chat.reasoningTitle')} aria-label=${i18n('chat.reasoning')}
                        onClick=${event => {
                            chat.reasoning = !reasoningOn; redraw();
                            App.flash(event.currentTarget, i18n(chat.reasoning ? 'chat.reasoningNowOn' : 'chat.reasoningNowOff'));
                        }}><i class=${'bi ' + (reasoningOn ? 'bi-lightbulb-fill' : 'bi-lightbulb')}></i></button>`}
                ${canListen && !readOnly && html`<button type="button" class=${'btn ' + (Voice.enabled ? 'btn-outline-primary active' : 'btn-outline-secondary')}
                        aria-pressed=${Voice.enabled} title=${i18n('chat.readRepliesTitle')} aria-label=${i18n('chat.readReplies')}
                        onClick=${event => {
                            Voice.setEnabled(!Voice.enabled); redraw();
                            App.flash(event.currentTarget, i18n(Voice.enabled ? 'chat.readRepliesNowOn' : 'chat.readRepliesNowOff'));
                        }}><i class=${'bi ' + (Voice.enabled ? 'bi-volume-up-fill' : 'bi-volume-mute')}></i></button>`}
                ${!chat.sending && (!chat.running || chat.live)
                    ? html`<button type="button" class="btn btn-primary" aria-label=${i18n('chat.send')} disabled=${readOnly || uploading()} onClick=${submit}><i class="bi bi-send"></i></button>`
                    : !hasDraft || readOnly
                    ? html`<button type="button" class="btn btn-danger" title=${i18n('chat.stop')} aria-label=${i18n('chat.stop')}
                                   onClick=${stopAnswer}><i class="bi bi-stop-fill"></i></button>`
                    // Something written while the answer comes: queue it
                    // (Enter does the same), or stop the answer and send it now.
                    : html`<button type="button" class="btn btn-primary" title=${i18n('chat.queue')} aria-label=${i18n('chat.queue')}
                                   onClick=${submit}><i class="bi bi-hourglass-split"></i></button>
                           <button type="button" class="btn btn-danger" title=${i18n('chat.stopAndSend')} aria-label=${i18n('chat.stopAndSend')}
                                   onClick=${() => interrupt(takeDraft())}><i class="bi bi-skip-forward-fill"></i></button>`}
            </div>
            <input type="file" ref=${fileInput} multiple hidden
                   onChange=${event => { addFiles([...event.target.files]); event.target.value = ''; }} />
        </div>
    </div>`;
}

Pages.define(ChatPage);
}
