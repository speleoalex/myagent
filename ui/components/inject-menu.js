'use strict';
/* The chat's "+": what can be added to a message or to the chat. Files; a
 * skill, for the message (it is sent as `/id arguments`); tools, for the chat
 * (switched on past the activate_tools gate, or lent to an agent that lacks
 * them); this device's own tools.
 *
 * The rows come from GET /chat/inject, which applies the rules of the turn:
 * a row says what picking it will do (the agent it moves the chat to, the
 * tools it lends), the page only does it.
 */

/** The skills matching `query` ("" = all): by id, `_` read as `-` as the
 *  server does, and with `described` by description too. */
function matchSkills(skills, query, described = false) {
    const q = query.toLowerCase();
    const id = q.replace(/_/g, '-');
    return skills.filter(skill => !q || skill.id.includes(id)
        || (described && skill.description.toLowerCase().includes(q)));
}

/** One button per skill: `/id [hint]`, what it does, and what picking it
 *  brings. `active` is the row the keyboard is on. A skill no agent can run
 *  is shown, disabled, with the tools it lacks. */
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

/** A tool of the menu. `on` = switched on for this chat. One the turn always
 *  has, or that only the agent's page can grant, is shown and not picked. */
function ToolItem({ tool, on, onToggle }) {
    const fixed = tool.state === 'on' || tool.state === 'locked';
    return html`<button type="button" class="dropdown-item inject-item d-flex align-items-start gap-2"
            role="menuitemcheckbox" aria-checked=${on || tool.state === 'on'} disabled=${fixed} onClick=${onToggle}>
        <div class="me-auto">
            <span>${tool.name}</span>${tool.name !== tool.id && html` <small class="text-secondary">${tool.id}</small>`}
            ${tool.state === 'lend' && html` <span class="badge text-bg-warning">${i18n('chat.toolLent')}</span>`}
            ${tool.state === 'on' && html` <small class="text-secondary">· ${i18n('chat.toolAlways')}</small>`}
            ${tool.state === 'locked' && html` <small class="text-secondary">· ${i18n('chat.toolLocked')}</small>`}
            <div class="small text-secondary inject-desc">${tool.description}</div>
        </div>
        <small class="text-secondary text-nowrap">${i18n('chat.toolTokens', { n: tool.tokens })}</small>
        ${!fixed && html`<i class=${'bi ' + (on ? 'bi-toggle-on text-primary' : 'bi-toggle-off text-secondary')}></i>`}
    </button>`;
}

/** The "+" button and its panel, drawn inside the composer.
 *
 *  `open` is null, 'menu' (the button: every section and a search field) or
 *  'slash' (`/` typed at the start of the message: the skills matching
 *  `query`, `active` the highlighted one, driven by the page's keys).
 *  `data` is GET /chat/inject, `chatTools` the ids switched on for the chat,
 *  `device` this browser's tools as {name, icon, label, on}, `cloud` warns
 *  that the answering model is remote. `on` holds the page's actions:
 *  toggle, close, attach, pickSkill(row), toggleTool(id), toggleDevice(tool). */
function InjectMenu({ open, data, query = '', active = 0, chatTools, device, cloud, disabled, name, on }) {
    const [search, setSearch] = useState('');
    const panel = useRef();
    const button = useRef();
    const field = useRef();
    useEffect(() => {
        if (open !== 'menu') return;
        setSearch('');
        field.current?.focus();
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

    const q = search.trim().toLowerCase();
    const skills = open === 'slash' ? matchSkills(data?.skills || [], query) : matchSkills(data?.skills || [], q, true);
    const tools = (data?.tools || []).filter(tool => !q || tool.id.includes(q)
        || tool.name.toLowerCase().includes(q) || tool.description.toLowerCase().includes(q));
    const groups = {};
    tools.forEach(tool => (groups[tool.group || ''] ||= []).push(tool));
    const keys = Object.keys(groups).sort((a, b) => (a === '') - (b === '') || a.localeCompare(b));
    return html`
        <button type="button" ref=${button} class=${'btn ' + (open === 'menu' ? 'btn-outline-primary active' : 'btn-outline-secondary')}
                title=${i18n('chat.injectTitle')} aria-label=${i18n('chat.injectTitle')} aria-expanded=${open === 'menu'}
                disabled=${disabled} onClick=${on.toggle}><i class="bi bi-plus-lg"></i></button>
        ${open && html`<div class="dropdown-menu show inject-menu" ref=${panel}>
            ${open === 'menu' && html`
                <div class="px-2 pb-2"><input type="search" ref=${field} class="form-control form-control-sm" value=${search}
                    placeholder=${i18n('chat.injectSearch')} aria-label=${i18n('chat.injectSearch')}
                    onInput=${event => setSearch(event.target.value)} /></div>
                ${!q && html`<div class="dropdown-header">${i18n('chat.injectFiles')}</div>
                    <button type="button" class="dropdown-item inject-item" onClick=${on.attach}>
                        <i class="bi bi-paperclip me-2"></i>${i18n('chat.attachTitle')}</button>`}`}
            <div class="dropdown-header">${i18n('chat.injectSkills')}</div>
            <${SkillList} skills=${skills} active=${open === 'slash' ? active : -1} name=${name} onPick=${on.pickSkill} />
            ${open === 'menu' && html`
                <div class="dropdown-header">${i18n('chat.injectTools')}</div>
                ${!tools.length && html`<div class="dropdown-item-text small text-secondary">${i18n('chat.injectNone')}</div>`}
                ${keys.map(key => html`<div key=${key}>
                    <div class="dropdown-header small inject-group">${key || i18n('chat.injectOther')}</div>
                    ${groups[key].map(tool => html`<${ToolItem} key=${tool.id} tool=${tool}
                        on=${chatTools.includes(tool.id)} onToggle=${() => on.toggleTool(tool.id)} />`)}
                </div>`)}
                ${!q && device.length > 0 && html`
                    <div class="dropdown-header">${i18n('chat.injectDevice')}</div>
                    <div class="dropdown-item-text small text-secondary">${i18n('chat.deviceHint')}</div>
                    ${device.map(tool => html`<button type="button" class="dropdown-item inject-item d-flex align-items-center" key=${tool.name}
                            role="menuitemcheckbox" aria-checked=${tool.on} onClick=${() => on.toggleDevice(tool)}>
                        <i class=${'bi ' + tool.icon + ' me-2'}></i><span class="me-auto">${i18n(tool.label)}</span>
                        <i class=${'bi ms-3 ' + (tool.on ? 'bi-toggle-on text-primary' : 'bi-toggle-off text-secondary')}></i>
                    </button>`)}
                    ${cloud && html`<div class="dropdown-item-text small text-warning-emphasis">
                        <i class="bi bi-cloud"></i> ${i18n('chat.deviceCloud')}</div>`}`}`}
        </div>`}`;
}
