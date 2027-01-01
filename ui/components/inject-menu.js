'use strict';
/* The chat's "+": what can be added to a message or to the chat. Files; the
 * path of a file or folder on the server, as text; a skill, for the message (it
 * is sent as `/id arguments`); tools, for the chat (switched on past the activate_tools gate, or lent to an agent that lacks
 * them); this device's own tools.
 *
 * The rows come from GET /chat/inject, which applies the rules of the turn:
 * a row says what picking it will do (the agent it moves the chat to, the
 * tools it lends), the page only does it.
 *
 * The first page is short enough for a phone: the file, this device's
 * tools, and one row each for the skills and the tools, which open their own
 * page. The search looks through all of them at once.
 */

/** The rows of GET /chat/inject, and a tool of this device as the page
 *  gives it.
 *  @typedef {{ id: string, description: string, argument_hint?: string, argument_path?: PathKind | '',
 *              agent?: string, runs_on?: string, lend: string[], missing: string[] }} InjectSkill
 *  @typedef {{ id: string, name: string, description: string, group: string, tokens: number,
 *              state: 'on' | 'gate' | 'lend' | 'locked' | null }} InjectTool
 *  @typedef {{ name: string, icon: string, label: string, on: boolean }} DeviceToggle */

// Up to this many tools are one list; more are reached by category.
const FLAT_TOOLS = 8;

/** The skills matching `query` ("" = all): by id, `_` read as `-` as the
 *  server does, and with `described` by description too.
 *  @param {InjectSkill[]} skills
 *  @param {string} query
 *  @param {boolean} [described] */
function matchSkills(skills, query, described = false) {
    const q = query.toLowerCase();
    const id = q.replace(/_/g, '-');
    return skills.filter(skill => !q || skill.id.includes(id)
        || (described && skill.description.toLowerCase().includes(q)));
}

/** The skill `text` opens with, read as the server reads it (`invocation` in
 *  server/app/skills.py): `/id`, then a space or the end, with `_` read as
 *  `-`. `rest` is the text after it. Null when it names none of `skills`:
 *  the message is ordinary text.
 *  @param {string} text
 *  @param {InjectSkill[]} skills
 *  @returns {{ skill: InjectSkill, rest: string } | null} */
function skillOf(text, skills) {
    const match = /^\s*\/([A-Za-z0-9][A-Za-z0-9_-]*)(?:\s+|$)/.exec(text || '');
    if (!match) return null;
    const id = match[1].toLowerCase();
    const skill = skills.find(each => each.id === id) || skills.find(each => each.id === id.replace(/_/g, '-'));
    return skill ? { skill, rest: text.slice(match[0].length).trim() } : null;
}

/** `text` with `skill` in front, as written by hand: the server reads it.
 *  @param {InjectSkill | null} skill
 *  @param {string} text */
const withSkill = (skill, text) => skill ? `/${skill.id}${text ? ' ' + text : ''}` : text;

/** A skill as a label: above the box (`agent` = the agent it moves the chat
 *  to, `onPath` chooses the path the skill asks for, `onRemove` drops it)
 *  and in a sent message.
 *  @param {{ skill: InjectSkill, agent?: string, onPath?: () => void, onRemove?: () => void }} props */
function SkillChip({ skill, agent, onPath, onRemove }) {
    return html`<${AttachChip} icon="bi-lightning-charge" tone="primary" title=${skill.description}
        label=${'/' + skill.id + (agent ? ' → ' + agent : '')}
        action=${onPath && skill.argument_path ? { icon: 'bi-folder2-open', label: i18n('pathPicker.title_' + skill.argument_path), onClick: onPath } : undefined}
        onRemove=${onRemove} />`;
}

/** One button per skill: `/id [hint]`, what it does, and what picking it
 *  brings. `active` is the row the keyboard is on. A skill no agent can run
 *  is shown, disabled, with the tools it lacks.
 *  @param {{ skills: InjectSkill[], active?: number, name: (id: string) => string, onPick: (skill: InjectSkill) => void }} props */
function SkillList({ skills, active = -1, name, onPick }) {
    if (!skills.length) return html`<div class="dropdown-item-text small text-secondary">${i18n('chat.injectNone')}</div>`;
    return skills.map((skill, index) => html`<button type="button" key=${skill.id}
            class=${'dropdown-item inject-item' + (index === active ? ' active' : '')}
            disabled=${skill.missing.length > 0}
            onMouseDown=${event => event.preventDefault()} onClick=${() => onPick(skill)}>
        <div><code>/${skill.id}</code>${skill.argument_hint && html` <span class="small text-secondary">${skill.argument_hint}</span>`}</div>
        <div class="small text-secondary inject-desc">${skill.description}</div>
        ${skill.runs_on && html`<div class="small text-primary-emphasis"><i class="bi bi-arrow-right"></i> ${i18n('chat.skillRunsOn', { agent: name(skill.runs_on) })}</div>`}
        ${skill.lend.length > 0 && html`<div class="small text-warning-emphasis"><i class="bi bi-box-arrow-in-right"></i> ${i18n('chat.skillLends', { tools: skill.lend.join(', ') })}</div>`}
        ${skill.missing.length > 0 && html`<div class="small text-danger">${i18n('chat.skillMissing', { tools: skill.missing.join(', ') })}</div>`}
    </button>`);
}

/** A tool the turn always has, or that only the agent's page can grant: it
 *  is shown and not picked.
 *  @param {InjectTool} tool */
const isFixed = tool => tool.state === 'on' || tool.state === 'locked';

/** A tool of the menu. `on` = switched on for this chat. The text has the
 *  whole width but the switch: on a phone a column more wraps every name.
 *  @param {{ tool: InjectTool, on: boolean, onToggle: () => void }} props */
function ToolItem({ tool, on, onToggle }) {
    const fixed = isFixed(tool);
    return html`<button type="button" class="dropdown-item inject-item d-flex align-items-start gap-2" title=${tool.id}
            role="menuitemcheckbox" aria-checked=${on || tool.state === 'on'} disabled=${fixed} onClick=${onToggle}>
        <div class="me-auto">
            <span>${tool.name}</span>
            ${tool.state === 'lend' && html` <span class="badge text-bg-warning">${i18n('chat.toolLent')}</span>`}
            <small class="text-secondary"> ${i18n('chat.toolTokens', { n: tool.tokens })}${
                tool.state === 'on' ? ' · ' + i18n('chat.toolAlways') : tool.state === 'locked' ? ' · ' + i18n('chat.toolLocked') : ''}</small>
            <div class="small text-secondary inject-desc">${tool.description}</div>
        </div>
        ${!fixed && html`<i class=${'bi ' + (on ? 'bi-toggle-on text-primary' : 'bi-toggle-off text-secondary')}></i>`}
    </button>`;
}

/** A tool of this device.
 *  @param {{ tool: DeviceToggle, onToggle: () => void }} props */
function DeviceItem({ tool, onToggle }) {
    return html`<button type="button" class="dropdown-item inject-item d-flex align-items-center gap-2"
            role="menuitemcheckbox" aria-checked=${tool.on} onClick=${onToggle}>
        <i class=${'bi ' + tool.icon}></i><span class="me-auto">${i18n(tool.label)}</span>
        <i class=${'bi ' + (tool.on ? 'bi-toggle-on text-primary' : 'bi-toggle-off text-secondary')}></i>
    </button>`;
}

/** A row that opens a page of the menu, or (`back`) the one it came from.
 *  `count` is how many rows the page holds, `on` how many are switched on.
 *  @param {{ icon?: string, label: string, count?: number, on?: number, back?: boolean, onClick: () => void }} props */
function NavItem({ icon, label, count, on = 0, back, onClick }) {
    return html`<button type="button" class="dropdown-item inject-item d-flex align-items-center gap-2" onClick=${onClick}>
        <i class=${'bi ' + (back ? 'bi-chevron-left' : icon)}></i><span class="me-auto">${label}</span>
        ${on > 0 && html`<span class="badge text-bg-primary">${on}</span>`}
        ${count != null && html`<small class="text-secondary">${count}</small>`}
        ${!back && html`<i class="bi bi-chevron-right text-secondary"></i>`}
    </button>`;
}

/** @typedef {Object} InjectMenuProps
 *  @property {'menu' | 'slash' | null} open 'menu' is the button; 'slash' is `/` typed at the start of the
 *      message: the skills matching `query`, `active` the highlighted one, driven by the page's keys
 *  @property {{ skills: InjectSkill[], tools: InjectTool[] }} [data] GET /chat/inject
 *  @property {string} [query]
 *  @property {number} [active]
 *  @property {string[]} chatTools the ids switched on for the chat
 *  @property {DeviceToggle[]} device this browser's tools
 *  @property {boolean} [cloud] the answering model is remote: say so beside the device's tools
 *  @property {boolean} [disabled]
 *  @property {(id: string) => string} name an agent's name
 *  @property {{ toggle: () => void, close: () => void, attach: () => void, pickPath: () => void, pickSkill: (skill: InjectSkill) => void,
 *               toggleTool: (id: string) => void, toggleDevice: (tool: DeviceToggle) => void }} on the page's actions
 */

/** The "+" button and its panel, drawn inside the composer.
 *  @param {InjectMenuProps} props */
function InjectMenu({ open, data, query = '', active = 0, chatTools, device, cloud, disabled, name, on }) {
    const [search, setSearch] = useState('');
    // What the menu shows without a search: null (the first page), 'skills'
    // or 'tools', and of the tools the category `group` (null = all of them).
    const [page, setPage] = useState(null);
    const [group, setGroup] = useState(null);
    const panel = useRef();
    const button = useRef();
    const field = useRef();
    useEffect(() => {
        if (open !== 'menu') return;
        setSearch('');
        setPage(null);
        setGroup(null);
        // On a phone the focus raises the keyboard over the panel.
        if (!isTouch()) field.current?.focus();
        const outside = event => {
            if (!panel.current?.contains(event.target) && !button.current?.contains(event.target)) on.close();
        };
        // Bootstrap takes Escape and the arrows inside any .dropdown-menu, in
        // the capture phase on document, for its own dropdowns, and throws on
        // this one: the window sees them first.
        const keys = event => {
            if (!panel.current?.contains(event.target) || !['Escape', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
            event.stopPropagation();
            if (event.key === 'Escape') on.close();
        };
        document.addEventListener('mousedown', outside);
        window.addEventListener('keydown', keys, true);
        return () => {
            document.removeEventListener('mousedown', outside);
            window.removeEventListener('keydown', keys, true);
        };
    }, [open]);
    const moved = useRef(false);
    const go = (nextPage, nextGroup = null) => {
        moved.current = true;
        setPage(nextPage);
        setGroup(nextGroup);
    };
    useEffect(() => {
        if (!panel.current) return;
        // A page starts from its top, wherever the one before was scrolled to.
        panel.current.scrollTop = 0;
        // The row that was pressed is gone, and the keyboard's focus with it.
        if (moved.current && !isTouch()) panel.current.querySelector('.inject-item')?.focus();
        moved.current = false;
    }, [page, group]);

    const q = search.trim().toLowerCase();
    const has = (...texts) => !q || texts.some(text => text.toLowerCase().includes(q));
    const skills = open === 'slash' ? matchSkills(data?.skills || [], query) : matchSkills(data?.skills || [], q, true);
    const tools = (data?.tools || []).filter(tool => has(tool.id, tool.name, tool.description));
    const devices = device.filter(tool => has(tool.name, i18n(tool.label), i18n('chat.injectDevice')));
    /** @type {Record<string, InjectTool[]>} */
    const groups = {};
    tools.forEach(tool => (groups[tool.group || ''] ||= []).push(tool));
    const groupNames = Object.keys(groups).sort((a, b) => +(a === '') - +(b === '') || a.localeCompare(b));
    const groupLabel = key => key || i18n('chat.injectOther');
    const switchedOn = (/** @type {InjectTool[]} */ list) => list.filter(tool => chatTools.includes(tool.id)).length;

    const header = key => html`<div class="dropdown-header">${i18n(key)}</div>`;
    const none = html`<div class="dropdown-item-text small text-secondary">${i18n('chat.injectNone')}</div>`;
    const skillList = html`<${SkillList} skills=${skills} active=${open === 'slash' ? active : -1} name=${name} onPick=${on.pickSkill} />`;
    // Those that can be picked first (the others only say why they cannot),
    // then by name: the order of the registry changes with a restart.
    const toolList = (/** @type {InjectTool[]} */ list) => [...list].sort((a, b) => +isFixed(a) - +isFixed(b) || a.name.localeCompare(b.name)).map(tool => html`<${ToolItem} key=${tool.id}
        tool=${tool} on=${chatTools.includes(tool.id)} onToggle=${() => on.toggleTool(tool.id)} />`);
    const deviceList = devices.map(tool => html`<${DeviceItem} key=${tool.name} tool=${tool} onToggle=${() => on.toggleDevice(tool)} />`);

    let body;
    if (open === 'slash') {
        body = html`${header('chat.injectSkills')}${skillList}`;
    } else if (q) {
        body = !(devices.length + skills.length + tools.length) ? none : html`
            ${devices.length > 0 && html`${header('chat.injectDevice')}${deviceList}`}
            ${skills.length > 0 && html`${header('chat.injectSkills')}${skillList}`}
            ${tools.length > 0 && html`${header('chat.injectTools')}${toolList(tools)}`}`;
    } else if (page === 'skills') {
        body = html`<${NavItem} back label=${i18n('chat.injectSkills')} onClick=${() => go(null)} />${skillList}`;
    } else if (page === 'tools' && group !== null) {
        body = html`<${NavItem} back label=${groupLabel(group)} onClick=${() => go('tools')} />${toolList(groups[group] || [])}`;
    } else if (page === 'tools') {
        body = html`<${NavItem} back label=${i18n('chat.injectTools')} onClick=${() => go(null)} />
            ${!tools.length ? none : tools.length <= FLAT_TOOLS ? toolList(tools) : groupNames.map(key => html`<${NavItem} key=${key}
                icon="bi-folder2" label=${groupLabel(key)} count=${groups[key].length} on=${switchedOn(groups[key])}
                onClick=${() => go('tools', key)} />`)}`;
    } else {
        body = html`
            <button type="button" class="dropdown-item inject-item d-flex align-items-center gap-2" onClick=${on.attach}>
                <i class="bi bi-paperclip"></i>${i18n('chat.attachTitle')}</button>
            <button type="button" class="dropdown-item inject-item d-flex align-items-center gap-2" onClick=${on.pickPath}>
                <i class="bi bi-folder2-open"></i>${i18n('chat.injectPath')}</button>
            <${NavItem} icon="bi-lightning-charge" label=${i18n('chat.injectSkills')} count=${skills.length} onClick=${() => go('skills')} />
            <${NavItem} icon="bi-tools" label=${i18n('chat.injectTools')} count=${tools.length} on=${switchedOn(tools)}
                onClick=${() => go('tools')} />
            ${devices.length > 0 && html`${header('chat.injectDevice')}${deviceList}
                ${cloud && html`<div class="dropdown-item-text small text-warning-emphasis">
                    <i class="bi bi-cloud"></i> ${i18n('chat.deviceCloud')}</div>`}`}`;
    }
    return html`
        <button type="button" ref=${button} class=${'btn ' + (open === 'menu' ? 'btn-outline-primary active' : 'btn-outline-secondary')}
                title=${i18n('chat.injectTitle')} aria-label=${i18n('chat.injectTitle')} aria-expanded=${open === 'menu'}
                disabled=${disabled} onClick=${on.toggle}><i class="bi bi-plus-lg"></i></button>
        ${open && html`<div class="dropdown-menu show inject-menu" ref=${panel}>
            ${open === 'menu' && html`<div class="px-2 pb-2"><input type="search" ref=${field} class="form-control form-control-sm" value=${search}
                placeholder=${i18n('chat.injectSearch')} aria-label=${i18n('chat.injectSearch')}
                onInput=${event => setSearch(event.target.value)} /></div>`}
            ${body}
        </div>`}`;
}
