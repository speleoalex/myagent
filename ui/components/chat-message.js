'use strict';
/* One chat message, and what an answer holds: reasoning, tool calls with
 * the sub-agents they started, the files the tools delivered.
 *
 * The data comes from lib/chat-turn.js. An answer that is still streaming
 * changes many times a second, so ChatMessage redraws only when its own
 * `rev` (or the props around it) moved: the rest of a long chat stays put.
 */

/** Preact's memo: skip the render while `same(before, after)` holds.
 *  @template P
 *  @param {(props: P) => Child} component
 *  @param {(before: P, after: P) => boolean} same */
function memo(component, same) {
    /** @this {{ props: P, shouldComponentUpdate: (next: P) => boolean }}
     *  @param {P} props */
    return function Memo(props) {
        this.shouldComponentUpdate = next => !same(this.props, next);
        return html`<${component} ...${props} />`;
    };
}

/* Greying out what the model did not see. The values are the exact written
 * forms (app.engine.masking gives each its own placeholder), so a plain match
 * finds them; the longest first, so "Mario Rossi" wins over "Rossi". */
const maskedPatterns = new WeakMap();

/** @param {readonly string[]} values */
function maskedPattern(values) {
    let pattern = maskedPatterns.get(values);
    if (!pattern) {
        const branches = values.filter(Boolean).sort((a, b) => b.length - a.length)
            .map(value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
        pattern = new RegExp(branches.join('|'), 'g');
        maskedPatterns.set(values, pattern);
    }
    return pattern;
}

/** `text` cut at the masked values, as [piece, masked] pairs; empty when
 *  none is there (the text stays as it is).
 *  @param {string} text
 *  @param {readonly string[]} values
 *  @returns {[string, boolean][]} */
function maskedSplit(text, values) {
    /** @type {[string, boolean][]} */
    const out = [];
    if (!values.length || !text) return out;
    let last = 0;
    for (const match of text.matchAll(maskedPattern(values))) {
        out.push([text.slice(last, match.index), false], [match[0], true]);
        last = match.index + match[0].length;
    }
    if (out.length) out.push([text.slice(last), false]);
    return out;
}

/** A user's text with the masked values greyed out.
 *  @param {string} text
 *  @param {readonly string[]} values */
function greyText(text, values) {
    const parts = maskedSplit(text, values);
    return parts.length ? parts.map(([piece, masked]) => masked
        ? html`<span class="masked-value" title=${i18n('chat.maskedValue')}>${piece}</span>` : piece) : text;
}

/** The same in rendered HTML: only text nodes change, never a tag or an
 *  attribute (a link keeps its address). MathML is left alone.
 *  @param {string} rendered
 *  @param {readonly string[]} values */
function greyHtml(rendered, values) {
    if (!values.length) return rendered;
    const box = document.createElement('template');
    box.innerHTML = rendered;
    const walker = document.createTreeWalker(box.content, NodeFilter.SHOW_TEXT);
    /** @type {Text[]} */
    const nodes = [];
    while (walker.nextNode()) nodes.push(/** @type {Text} */ (walker.currentNode));
    for (const node of nodes) {
        const parts = node.parentElement?.closest('math') ? [] : maskedSplit(node.nodeValue, values);
        if (!parts.length) continue;
        node.replaceWith(...parts.map(([piece, masked]) => masked
            ? Object.assign(document.createElement('span'), { className: 'masked-value', title: i18n('chat.maskedValue'), textContent: piece })
            : piece));
    }
    return box.innerHTML;
}

/** Markdown of `text`, cached on `holder` (a text part, a sub-agent) and
 *  rendered again only when the text, the masked values, or the presence of
 *  KaTeX changed (a formula drawn as source before the file arrived stays
 *  source otherwise).
 *  @param {{ text?: string, rendered?: string, renderedFrom?: string, maskedFrom?: readonly string[],
 *            mathEpoch?: number }} holder
 *  @param {string} [text]
 *  @param {readonly string[]} [masked] */
function markdownOf(holder, text = holder.text, masked = NO_MASKED) {
    if (holder.renderedFrom !== text || holder.maskedFrom !== masked
        || holder.mathEpoch !== Markdown.mathEpoch) {
        holder.rendered = greyHtml(Markdown.render(text), masked);
        holder.renderedFrom = text;
        holder.maskedFrom = masked;
        holder.mathEpoch = Markdown.mathEpoch;
    }
    return holder.rendered;
}

/** Resolves to whether the text reached the clipboard.
 *  @param {string} text */
async function copyText(text) {
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text);
            return true;
        }
    } catch { /* the old way below */ }
    // Plain http on the LAN is not a secure context: no async clipboard.
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.cssText = 'position:fixed;top:0;left:-9999px';
    App.topLayer().appendChild(area);
    area.select();
    let copied = false;
    try { copied = document.execCommand('copy'); } catch { copied = false; }
    area.remove();
    return copied;
}

/** @param {{ ts?: string }} props */
const Time = ({ ts }) => html`<div class="msg-time" title=${ts ? String(ts).replace('T', ' ') : ''}>${formatClock(ts)}</div>`;

/** Plain text folded under a label that pulses while it grows.
 *  @param {{ text: string, live?: boolean, icon: string, label: string, className?: string }} props */
const Folded = ({ text, live, icon, label, className = '' }) => text && html`
    <details class=${'msg-reasoning ' + className + (live ? ' reasoning-live' : '')}>
        <summary><i class=${'bi bi-' + icon}></i> <span class="rs-label">${label}</span></summary>
        <div class="reasoning-body">${text}</div>
    </details>`;

/** The model's chain of thought, above the answer.
 *  @param {{ text: string, live?: boolean }} props */
const Reasoning = ({ text, live }) => html`<${Folded} text=${text} live=${live} icon="lightbulb"
    label=${i18n(live ? 'chat.reasoningLive' : 'chat.reasoning')} />`;

/* Where a tool call the model writes as text begins: a line opening a JSON
 * object keyed "name" or "function" (bare, fenced or in a list), or call
 * markup (<tool_call>, Claude's <function_calls> and <invoke>). The server
 * knows it for a call only once the reply is complete (toolcall_parser.py),
 * then takes the text back with clear_tokens; until then its unclosed fence,
 * drawn as Markdown, spilled the whole JSON into the answer. A final answer
 * that only looks like one is folded just while it streams. */
const CALL_START = /^[ \t]*(?:```\w*\s*)?\[?\s*\{\s*"(?:name|function)"\s*:|<tool_call>|<(?:[\w-]+:)?(?:function_calls|invoke)\b/m;
// A last line that may still become one ("```json", '{"na'): held back until
// it is known, or the fence flashes as text before it folds.
const CALL_MAYBE = /^[ \t]*(?:`{1,3}\w*\s*)?\[?\s*(?:\{\s*(?:"\w*"?\s*)?)?(?![\s\S])/m;

/** A text of an answer, or a sub-agent's reply: Markdown, and while it is
 *  written a tool call in it is folded from where it starts.
 *  @param {{ holder: Parameters<typeof markdownOf>[0], text: string, live?: boolean,
 *            masked?: readonly string[], className?: string }} props */
function AnswerText({ holder, text, live, masked = NO_MASKED, className = 'msg-content' }) {
    const start = live ? text.search(CALL_START) : -1;
    const end = start >= 0 ? start : live ? text.search(CALL_MAYBE) : -1;
    const prose = end < 0 ? text : text.slice(0, end);
    return html`
        ${prose.trim() && html`<div class=${className} dangerouslySetInnerHTML=${{ __html: markdownOf(holder, prose, masked) }} />`}
        ${start >= 0 && html`<${Folded} text=${text.slice(start)} live icon="braces" label=${i18n('chat.drafting')} className="msg-draft" />`}`;
}

/** One of the small buttons under a message.
 *  @param {{ icon: string, title: string, onClick: () => void }} props */
const Act = ({ icon, title, onClick }) => html`
    <button type="button" class="btn msg-act" title=${title} aria-label=${title} onClick=${onClick}><i class=${'bi bi-' + icon}></i></button>`;

/* ---- Tool calls ---------------------------------------------------------- */

/** @param {ToolCallData} call */
const isDelegation = call => call.tool === 'call_agent' && !!call.arguments.agent_id;

/** @param {ToolCallData} call
 *  @param {(id: string) => string} name */
const callLabel = (call, name) => isDelegation(call)
    ? i18n('chat.askedAgent', { name: name(call.arguments.agent_id) }) : call.tool || 'tool';

/** @param {{ call: ToolCallData, name: (id: string) => string }} props */
function ToolCall({ call, name }) {
    const [, redraw] = useState(0);
    // Controlled: the code opens a running delegation, and only the user's
    // own click keeps it open once the turn ends.
    const toggle = event => {
        event.preventDefault();
        call.open = !call.open;
        call.userToggled = true;
        redraw(n => n + 1);
    };
    const failed = callFailed(call);
    const detached = callDetached(call);
    const icon = failed ? 'bi-x-circle text-danger' : detached ? 'bi-hourglass-split' : isDelegation(call) ? 'bi-diagram-3' : 'bi-gear-wide-connected';
    const steps = call.sub && !call.sub.live && call.sub.items.length;
    return html`<details class=${'tool-call' + (call.running ? ' running' : '') + (failed ? ' failed' : detached ? ' detached' : '')} open=${call.open}>
        <summary onClick=${toggle}>
            <span class="tc-name"><i class=${'bi ' + icon}></i> ${callLabel(call, name)}</span>
            ${steps > 0 && html` <span class="tc-meta">· ${steps === 1 ? i18n('chat.toolCountOne') : i18n('chat.toolCountMany', { n: steps })}</span>`}
            ${detached && html` <span class="tc-meta">· ${i18n('chat.toolDetached')}</span>`}
            ${call.running && html` <span class="spinner-border spinner-border-sm ms-1"></span>`}
        </summary>
        ${call.open && html`<div class="tool-call-body">
            <div class="tc-args">${JSON.stringify(call.arguments)}</div>
            ${call.sub ? html`<${SubAgent} sub=${call.sub} name=${name} />`
                : !call.running && html`<pre class="tc-result">${call.result}</pre>`}
        </div>`}
    </details>`;
}

/** @param {{ sub: SubAgentData, name: (id: string) => string }} props */
function SubAgent({ sub, name }) {
    return html`<div class=${'sub-agent' + (sub.live ? ' sub-agent-live' : '')}>
        <div class="sub-agent-head"><i class="bi bi-robot"></i> ${i18n(sub.live ? 'chat.subAgentLive' : 'chat.subAgent', { name: name(sub.agentId) })}</div>
        <${Reasoning} text=${sub.reasoning} />
        <${ToolRound} items=${sub.items} name=${name} />
        ${sub.reply && html`<${AnswerText} holder=${sub} text=${sub.reply} live=${sub.live} className="sub-agent-reply msg-content" />`}
    </div>`;
}

/** The calls of one round, a sub-agent's errors among them. Two or more
 *  fold into one row that counts what ran, so a long turn does not push
 *  the answer out of sight. Open while one of its calls is (a running
 *  delegation opens its own); once the user clicks in it, the click decides.
 *  @param {{ items: (ToolCallData | { error: string })[], name: (id: string) => string }} props */
function ToolRound({ items, name }) {
    const [chosen, setChosen] = useState(/** @type {boolean | null} */ (null));
    const rows = items.map((item, index) => 'error' in item
        ? html`<div class="text-danger small" key=${index}>${item.error}</div>`
        : html`<${ToolCall} key=${index} call=${item} name=${name} />`);
    const calls = /** @type {ToolCallData[]} */ (items.filter(item => !('error' in item)));
    if (calls.length < 2) return rows;
    const open = chosen ?? calls.some(call => call.open);
    const tally = new Map();
    for (const call of calls) {
        const label = callLabel(call, name);
        tally.set(label, (tally.get(label) || 0) + 1);
    }
    const failed = calls.filter(callFailed).length;
    const toggle = event => {
        event.preventDefault();
        setChosen(!open);
    };
    return html`<details class="tool-round" open=${open}>
        <summary onClick=${toggle}>
            <span class="tc-name"><i class="bi bi-tools"></i> ${i18n('chat.toolCountMany', { n: calls.length })}</span>
            ${failed > 0 && html`<span class="tr-failed"><i class="bi bi-x-circle"></i> ${i18n('chat.toolRoundFailed', { n: failed })}</span>`}
            <span class="tr-tally">${[...tally].map(([label, n]) => n > 1 ? `${label} ×${n}` : label).join(', ')}</span>
            ${calls.some(call => call.running) && html`<span class="spinner-border spinner-border-sm ms-1"></span>`}
        </summary>
        ${open && html`<div class="tool-calls tool-round-body" onClick=${() => chosen === null && setChosen(true)}>${rows}</div>`}
    </details>`;
}

/* ---- Delivered files ----------------------------------------------------- */

/** `url` when it is http(s), else null. Checked although the server did: the
 *  entry may come from a session file, and a javascript: href must never be
 *  drawn.
 *  @param {string} url */
function webUrl(url) {
    try {
        const parsed = new URL(url);
        return ['http:', 'https:'].includes(parsed.protocol) ? parsed : null;
    } catch {
        return null;
    }
}

/** @param {Delivered} item */
const deliveredTitle = item => item.title || (item.path ? String(item.path).split('/').pop() : String(item.url || ''));

/** An HTML page short enough to be shown in the answer: a heavy one inline in
 *  every reload would drag the whole chat.
 *  @param {Delivered} resource */
const isInlinePage = resource => !resource.url && resource.mime === 'text/html' && (resource.size || 0) <= 512 * 1024;

/** The source of a delivered page. Fetched with the Bearer header, so no URL
 *  carries the key.
 *  @param {string} path */
async function fetchPage(path) {
    const response = await fetch(App.apiUrl('/files/' + path.split('/').map(encodeURIComponent).join('/')),
        { headers: App.authHeaders() });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.text();
}

/** @param {{ title: string }} props */
const Missing = ({ title }) => html`<span class="res-missing">${title} — ${i18n('chat.resourceMissing')}</span>`;

/** @param {{ resource: Delivered, title: string }} props */
function Thumb({ resource, title }) {
    const [broken, setBroken] = useState(false);
    if (broken) return html`<${Missing} title=${title} />`;
    // A real link, so middle-click opens a tab; a plain click is the viewer's
    // (components/image-viewer.js, by delegation on .res-thumb).
    return html`<a class="res-thumb" data-path=${resource.path} href=${App.fileUrl(resource.path)} target="_blank" rel="noopener" title=${title}>
        <img src=${App.fileUrl(resource.path)} alt=${title} loading="lazy" onError=${() => setBroken(true)} />
    </a>`;
}

// Every preview posts its height from inside its sandbox: one listener for
// all of them. Only a number is taken from the (untrusted) page.
const previewFrames = new Map();
window.addEventListener('message', event => {
    const height = event.data && event.data.myagentResourceHeight;
    if (typeof height !== 'number' || !isFinite(height) || height <= 0) return;
    for (const [frame, onHeight] of previewFrames) {
        if (frame.contentWindow === event.source) return onHeight(height);
    }
});

// Appended to a previewed page: report the height on load and on resize
// (charts and images arrive late). targetOrigin '*': the page sits in an
// opaque origin and cannot know who embeds it.
const HEIGHT_PROBE = '<script>(function(){var p=function(){try{parent.postMessage({myagentResourceHeight:'
    + 'document.documentElement.scrollHeight},"*")}catch(e){}};'
    + 'addEventListener("load",p);setTimeout(p,50);setTimeout(p,500);'
    + 'if(window.ResizeObserver)new ResizeObserver(p).observe(document.documentElement)})()'
    + '<' + '/script>';

/** An HTML file the agent made, shown inline. sandbox="allow-scripts"
 *  without allow-same-origin, fed through srcdoc: its scripts run in an
 *  opaque origin, away from localStorage and the api key. Open while it is
 *  short; a page taller than the room it would get starts folded.
 *  @param {{ resource: Delivered, title: string }} props */
function HtmlPreview({ resource, title }) {
    const [page, setPage] = useState(undefined);
    const [open, setOpen] = useState(true);
    const touched = useRef(false);
    const frame = useRef();
    useEffect(() => {
        fetchPage(resource.path).then(setPage, () => setPage(null));
    }, [resource.path]);
    useEffect(() => {
        const element = frame.current;
        if (!element) return;
        previewFrames.set(element, height => {
            const room = Math.round(window.innerHeight * 0.65);
            element.style.height = Math.max(120, Math.min(Math.ceil(height) + 4, room)) + 'px';
            if (height > room && !touched.current) {
                touched.current = true;
                setOpen(false);
            }
        });
        return () => previewFrames.delete(element);
    }, [page]);
    const viewer = `viewer.html?path=${encodeURIComponent(resource.path)}&title=${encodeURIComponent(title)}`;
    const toggle = event => {
        event.preventDefault();
        touched.current = true;
        setOpen(!open);
    };
    return html`<details class="res-html" open=${open}>
        <summary onClick=${toggle}>
            <i class="bi bi-window-fullscreen"></i><span class="res-title">${title}</span>
            <a class="res-open" href=${viewer} target="_blank" rel="noopener" onClick=${event => event.stopPropagation()}>${i18n('chat.resourceOpen')}</a>
        </summary>
        <div class="res-html-body">
            ${page === undefined ? '…' : page === null ? html`<${Missing} title=${title} />`
                : html`<iframe ref=${frame} class="res-iframe" sandbox="allow-scripts" srcdoc=${page + HEIGHT_PROBE}></iframe>`}
        </div>
    </details>`;
}

/** @param {{ href: string, icon: string, title: string, hint: string, rel?: string }} props */
const Card = ({ href, icon, title, hint, rel = 'noopener' }) => html`
    <a class="res-card" href=${href} target="_blank" rel=${rel}>
        <i class=${'bi ' + icon}></i><span class="res-title">${title}</span><span class="res-hint">${hint}</span>
    </a>`;

/** @param {{ resource: Delivered }} props */
function Resource({ resource }) {
    if (resource.url) {
        const url = webUrl(resource.url);
        if (!url) return html`<span class="res-missing">${deliveredTitle(resource)}</span>`;
        return html`<${Card} href=${url.href} icon="bi-box-arrow-up-right" rel="noopener noreferrer"
                            title=${resource.title || url.href} hint=${`${i18n('chat.resourceLink')} · ${url.host}`} />`;
    }
    const mime = String(resource.mime || '');
    const title = deliveredTitle(resource);
    if (isImage(resource)) return html`<${Thumb} resource=${resource} title=${title} />`;
    if (isInlinePage(resource)) return html`<${HtmlPreview} resource=${resource} title=${title} />`;
    if (mime === 'text/html') {
        return html`<${Card} href=${`viewer.html?path=${encodeURIComponent(resource.path)}&title=${encodeURIComponent(title)}`}
                            icon="bi-window-fullscreen" title=${title} hint=${i18n('chat.resourceOpen')} />`;
    }
    return html`<${Card} href=${App.fileUrl(resource.path, true)} icon="bi-file-earmark-arrow-down" title=${title}
                        hint=${i18n('chat.resourceDownload') + (resource.size ? ' · ' + formatBytes(resource.size) : '')} />`;
}

/** @param {Delivered} resource */
const isImage = resource => !resource.url && String(resource.mime || '').startsWith('image/');

/** Files and links on one row, images on their own row below: mixed in one
 *  strip, a file's previews wrapped next to its card wherever the width ran out.
 *  @param {{ resources: Delivered[] }} props */
const Resources = ({ resources }) => [resources.filter(resource => !isImage(resource)), resources.filter(isImage)]
    .map((group, index) => group.length > 0 && html`<div class="msg-resources" key=${index}>${group.map(resource =>
        html`<${Resource} key=${resource.path || resource.url} resource=${resource} />`)}</div>`);

/* ---- Sources ------------------------------------------------------------- */

// The first few stay in sight; a turn that read many documents shows the rest
// on request. Not a cap: every source the turn read is reachable.
const SOURCES_SHOWN = 5;

/** Where a source opens: an HTML page in the sandboxed viewer (the api key
 *  stays out of its URL), text inline, anything else (PDF, Office) as the
 *  file, which the browser or the OS opens. Null for a URL that is not http(s).
 *  @param {Delivered} source */
function sourceHref(source) {
    if (source.url) return webUrl(source.url)?.href || null;
    const mime = String(source.mime || '');
    if (mime === 'text/html') {
        return `viewer.html?path=${encodeURIComponent(source.path)}&title=${encodeURIComponent(source.title || '')}`;
    }
    return App.fileUrl(source.path, !mime.startsWith('text/'));
}

/** The documents the turn READ, not the ones the answer used: the server
 *  cannot tell the two apart, hence the label. Each one carries the images
 *  its reading delivered, minus those the answer already shows inline.
 *  @param {{ sources: ReadSource[], text: string }} props */
function Sources({ sources, text }) {
    const [all, setAll] = useState(false);
    const shown = all ? sources : sources.slice(0, SOURCES_SHOWN);
    return html`<div class="msg-sources">
        <div class="msg-sources-title">${i18n('chat.sources')}</div>
        <ol>${shown.map(source => {
            const href = sourceHref(source);
            const title = deliveredTitle(source);
            const images = source.images.filter(image => !text.includes(image.path));
            return html`<li key=${source.path || source.url}>
                ${href ? html`<a href=${href} target="_blank" rel=${source.url ? 'noopener noreferrer' : 'noopener'}>${title}</a>`
                       : html`<span>${title}</span>`}
                ${images.length > 0 && html`<div class="msg-source-images">${images.map(image =>
                    html`<${Thumb} key=${image.path} resource=${image} title=${image.title || title} />`)}</div>`}
            </li>`;
        })}</ol>
        ${sources.length > shown.length && html`<button type="button" class="btn btn-sm btn-link msg-sources-more" onClick=${() => setAll(true)}>
            ${i18n('chat.sourcesMore', { n: sources.length - shown.length })}</button>`}
    </div>`;
}

/* ---- Messages ------------------------------------------------------------ */

/** @typedef {Object} ChatMessageProps
 *  @property {Message} msg
 *  @property {number} [rev] msg.rev, so a streamed change redraws
 *  @property {(id: string) => string} name an agent's name
 *  @property {(id: string) => string} avatar an agent's picture: a URL, the default icon included
 *  @property {InjectSkill[]} skills the skills a message may open with, from GET /chat/inject
 *  @property {boolean} [actions] false while a turn runs
 *  @property {boolean} [canEdit]
 *  @property {boolean} [followed] other messages come after this one: editing it drops them
 *  @property {(text: string) => void} [onEdit]
 *  @property {boolean} [canRegenerate]
 *  @property {() => void} [onRegenerate]
 *  @property {boolean} [canListen]
 *  @property {boolean} [reading] this answer is being read aloud
 *  @property {readonly string[]} [masked] the values the model did not see, greyed out (maskedByMessage)
 */

/** The report of a background job (app.engine.jobs): stored as the user turn
 *  that started the caller's answer, so the turns keep their count for edit
 *  and regenerate, but nobody typed it. Its first line is
 *  "JOB DONE|FAILED|STOPPED <id> (agent '<id>')", or "(tool '<id>')" for a
 *  tool call that went on in the background. */
const JOB_LINE = /^JOB (DONE|FAILED|STOPPED) \S+ \((agent|tool) '([^']+)'\)/;

/** How a job ended, and the sentence that says so.
 *  @param {UserMessageData} msg
 *  @param {(id: string) => string} name */
function jobOutcome(msg, name) {
    const [, outcome = 'DONE', kind = 'agent', id = ''] = JOB_LINE.exec(msg.text || '') || [];
    const key = (kind === 'tool' ? 'chat.toolJob' : 'chat.job') + outcome[0] + outcome.slice(1).toLowerCase();
    return { outcome, text: i18n(key, { agent: name(id) || id, tool: id }) };
}

/** @param {{ msg: UserMessageData, name: (id: string) => string }} props */
function JobReport({ msg, name }) {
    const { outcome, text } = jobOutcome(msg, name);
    const icon = { DONE: 'bi-check2-circle', FAILED: 'bi-x-circle', STOPPED: 'bi-pause-circle' }[outcome];
    return html`<div class="msg msg-notice msg-job"><i class=${'bi ' + icon}></i>
        ${text}<${Time} ts=${msg.ts} /></div>`;
}

/** A user's message as text, the skill it opens with as a label (and the
 *  microphone of a transcribed one): the queue shows it the same way.
 *  @param {{ text: string, skills: InjectSkill[], transcribed?: boolean, masked?: readonly string[] }} props */
function UserText({ text, skills, transcribed, masked = NO_MASKED }) {
    const invoked = skillOf(text, skills);
    return html`<div class="msg-text">${transcribed && html`<i class="bi bi-mic-fill msg-voice me-1" title=${i18n('chat.voiceTranscribed')}
        aria-label=${i18n('chat.voiceTranscribed')}></i>`}${invoked && html`<${SkillChip} skill=${invoked.skill} />`}${greyText(invoked ? invoked.rest : text, masked)}</div>`;
}

/** @param {ChatMessageProps & { msg: UserMessageData }} props */
function UserMessage({ msg, skills, canEdit, followed, onEdit, masked }) {
    const [editing, setEditing] = useState(false);
    const [draft, setDraft] = useState('');
    // The skill the message opens with is a label while it is edited, as
    // in the box: the text area holds what follows it.
    const [skill, setSkill] = useState(/** @type {InjectSkill | null} */ (null));
    const area = useRef();
    useEffect(() => {
        if (!editing || !area.current) return;
        area.current.focus();
        area.current.setSelectionRange(draft.length, draft.length);
    }, [editing]);
    const start = () => {
        const invoked = skillOf(msg.text, skills);
        setSkill(invoked && invoked.skill);
        setDraft(invoked ? invoked.rest : msg.text);
        setEditing(true);
    };
    const submit = () => {
        if (!draft.trim() && !skill && !msg.attachments.length) return;
        setEditing(false);
        onEdit(withSkill(skill, draft.trim()));
    };
    const keys = event => {
        if (event.key === 'Enter' && !event.shiftKey && !isTouch()) {
            event.preventDefault();
            submit();
        } else if (event.key === 'Escape') {
            event.preventDefault();
            setEditing(false);
        }
    };
    // Editing a voice message turns it into typed text: its recording stays
    // behind (rewind in pages/chat.js), so it is not counted as resent.
    const resent = msg.transcribed ? msg.attachments.filter(attachment => attachment.kind !== 'audio') : msg.attachments;
    if (editing) {
        return html`<div class="msg msg-user editing">
            ${skill && html`<div class="mb-1"><${SkillChip} skill=${skill} onRemove=${() => setSkill(null)} /></div>`}
            <textarea ref=${area} class="form-control form-control-sm msg-edit" value=${draft}
                      rows=${Math.min(12, Math.max(2, draft.split('\n').length))}
                      onInput=${event => setDraft(event.target.value)} onKeyDown=${keys}></textarea>
            ${resent.length > 0 && html`<div class="msg-edit-note">${i18n('chat.editAttachments', { n: resent.length })}</div>`}
            ${followed && html`<div class="msg-edit-note">${i18n('chat.editWarning')}</div>`}
            <div class="msg-actions">
                <button type="button" class="btn btn-sm btn-primary" onClick=${submit}>${i18n('chat.editSend')}</button>
                <button type="button" class="btn btn-sm btn-outline-secondary" onClick=${() => setEditing(false)}>${i18n('common.cancel')}</button>
            </div>
        </div>`;
    }
    return html`<div class="msg msg-user">
        ${msg.attachments.length > 0 && html`<div class="d-flex flex-wrap gap-2 mb-1">
            ${msg.attachments.map((attachment, index) => attachment.kind === 'image'
                ? html`<span key=${index} class="msg-attachment-wrap">
                    <img class="msg-attachment" src=${attachment.data} alt=${attachment.name} />
                    ${attachment.data && masked.length > 0 && html`<button type="button" class="btn btn-sm msg-attachment-see"
                        title=${i18n('chat.showMasked')} aria-label=${i18n('chat.showMasked')}
                        onClick=${() => showMaskedFile(attachment.data, attachment.name)}>
                        <i class="bi bi-incognito"></i></button>`}
                </span>`
                : attachment.kind === 'audio' && attachment.data
                ? html`<audio key=${index} class="msg-audio" controls preload="none" src=${attachment.data} aria-label=${attachment.name}></audio>`
                : html`<span key=${index} class="badge text-bg-secondary"><i class="bi bi-file-earmark-text"></i> ${attachment.name}</span>`)}
        </div>`}
        ${msg.text && html`<${UserText} text=${msg.text} skills=${skills} transcribed=${msg.transcribed} masked=${masked} />`}
        <${Time} ts=${msg.ts} />
        ${canEdit && html`<div class="msg-actions"><${Act} icon="pencil" title=${i18n('chat.editPrompt')} onClick=${start} /></div>`}
    </div>`;
}

/** @param {ChatMessageProps & { msg: Answer }} props */
function AssistantMessage({ msg, name, avatar, actions, canRegenerate, onRegenerate, canListen, reading, masked = NO_MASKED }) {
    const [source, setSource] = useState(false);
    const [copied, setCopied] = useState(false);
    const copy = async () => {
        if (!await copyText(answerText(msg))) return App.toast(i18n('chat.copyFailed'), 'danger');
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
    };
    const finished = !msg.waiting && msg.ts;
    return html`<div class="msg msg-assistant">
        ${msg.agentId && html`<div class="msg-agent"><img class="agent-avatar agent-avatar-xs me-1" src=${avatar(msg.agentId)} alt="" />${i18n('chat.viaAgent', { name: name(msg.agentId) })}</div>`}
        <${Reasoning} text=${msg.reasoning} live=${msg.reasoningLive} />
        <div class="msg-flow">
            ${msg.flow.map((part, index) => part.type === 'tools'
                ? html`<div class="tool-calls" key=${index}><${ToolRound} items=${part.calls} name=${name} /></div>`
                : !source && html`<${AnswerText} key=${index} holder=${part} text=${part.text} live=${part.live} masked=${masked} />`)}
            ${source && html`<pre class="md-source">${answerText(msg)}</pre>`}
            ${msg.empty && html`<div class="msg-content"><em class="text-secondary">${i18n('chat.noResponse')}</em></div>`}
            ${msg.stopped && html`<div class="text-secondary small fst-italic mt-1">${i18n('chat.stopped')}</div>`}
            ${msg.waiting && html`<div class="typing-indicator"><span></span><span></span><span></span></div>`}
        </div>
        <${Resources} resources=${msg.resources} />
        ${msg.sources.length > 0 && html`<${Sources} sources=${msg.sources} text=${answerText(msg)} />`}
        ${msg.context?.demoted > 0 && html`<div class="msg-compacted" title=${i18n('chat.contextCompactedTitle')}>
            <i class="bi bi-scissors"></i> ${i18n('chat.contextCompacted', { n: msg.context.demoted })}</div>`}
        ${(masked.length > 0 || msg.context?.mask_degraded || msg.context?.pictures_withheld) && html`<div class="msg-compacted msg-masked" title=${i18n('chat.maskedTitle')}>
            <i class="bi bi-incognito"></i> ${i18n('chat.masked', { n: masked.length })}
            ${msg.context?.mask_degraded && html`<span class="text-warning-emphasis">
                <i class="bi bi-exclamation-triangle"></i> ${i18n('chat.maskDegraded')}</span>`}
            ${msg.context?.pictures_withheld && html`<span class="text-warning-emphasis">
                <i class="bi bi-exclamation-triangle"></i> ${i18n('chat.maskPicturesWithheld', { n: msg.context.pictures_withheld })}</span>`}</div>`}
        ${finished && html`<${Time} ts=${msg.ts} />`}
        ${actions && finished && html`<div class="msg-actions">
            <${Act} icon=${copied ? 'check-lg' : 'clipboard'} title=${i18n(copied ? 'chat.copied' : 'chat.copyMarkdown')} onClick=${copy} />
            <${Act} icon=${source ? 'eye' : 'markdown'} title=${i18n(source ? 'chat.viewRendered' : 'chat.viewMarkdown')} onClick=${() => setSource(!source)} />
            ${canRegenerate && html`<${Act} icon="arrow-clockwise" title=${i18n('chat.regenerate')} onClick=${onRegenerate} />`}
            ${canListen && html`<${Act} icon=${reading ? 'stop-fill' : 'volume-up'} title=${i18n(reading ? 'chat.listenStop' : 'chat.listen')}
                                        onClick=${() => Voice.read(msg.key, answerText(msg), msg.language)} />`}
        </div>`}
    </div>`;
}

/** @param {ChatMessageProps} props */
function MessageView(props) {
    const { msg } = props;
    if (msg.role === 'user') return msg.job ? html`<${JobReport} ...${props} />` : html`<${UserMessage} ...${props} />`;
    if (msg.role === 'assistant') return msg.hidden ? null : html`<${AssistantMessage} ...${props} />`;
    // Errors and notices: server text, drawn as text.
    return html`<div class=${'msg msg-' + msg.role}>${msg.text}<${Time} ts=${msg.ts} /></div>`;
}

const ChatMessage = memo(MessageView, (before, after) =>
    before.msg === after.msg && before.rev === after.rev && before.actions === after.actions
    && before.canEdit === after.canEdit && before.canRegenerate === after.canRegenerate
    && before.followed === after.followed && before.name === after.name && before.skills === after.skills
    && before.avatar === after.avatar && before.canListen === after.canListen
    && before.reading === after.reading && before.masked === after.masked);
