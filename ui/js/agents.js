// Below this many tool calls per turn a live agent gets a warning: the chat
// default (5) cuts a scheduled job short. One wake of cerca-lavoro used 45.
const LIVE_MIN_TOOL_CALLS = 10;

const AgentsPage = {
    async render(params) {
        // #/agents/new/<sourceId> opens the form pre-filled from that agent —
        // the clone action. Same shape as #/tasks/new/<agentId>; App.route()
        // already hands every extra segment through in `params`.
        if (params[0] === 'new') return this.renderForm(null, params[1] || '');
        if (params[0]) return this.renderForm(params[0]);
        return this.renderList();
    },

    async renderList() {
        // Independent GETs: fetch them together, not one latency after the
        // other. The tool catalog is NOT fetched here — the preview modal
        // lazy-loads it on first open (ensurePreviewData).
        const [agents, native, autoStatus] = await Promise.all([
            App.api('GET', '/agents').catch(() => []),
            App.api('GET', '/agents/native').catch(() => []),   // no catalog
            App.api('GET', '/autonomy/status').catch(() => ({})),
        ]);
        // Cache agents so the preview tree can resolve delegation without refetching.
        this._allAgents = agents;

        // One grid, one place to act. The bundled catalog is not a separate
        // table: an agent shipped with the app that isn't installed (deleted,
        // or new in this app version) keeps its card — dimmed, with an Import
        // button — and one you edited offers "reset to original" in its footer.
        const nativeById = {};
        native.forEach(n => { nativeById[n.id] = n; });
        const cards = agents
            .map(a => this.agentCard(a, nativeById[a.id], autoStatus[a.id]))
            .concat(native.filter(n => !n.installed).map(n => this.missingCard(n)));

        App.container.innerHTML = `
            <div class="d-flex flex-wrap gap-2 justify-content-between align-items-center mb-3">
                <h3 class="mb-0"><i class="bi bi-cpu"></i> ${i18n('agents.title')}</h3>
                <div class="d-flex gap-2">
                    <label class="btn btn-outline-secondary mb-0" title="${App.escAttr(i18n('agents.importHint'))}">
                        <i class="bi bi-box-arrow-in-down"></i> ${i18n('agents.importPackage')}
                        <input type="file" id="agent-import" accept=".gz,.tgz,application/gzip" hidden>
                    </label>
                    <a href="#/agents/new" class="btn btn-primary"><i class="bi bi-plus-lg"></i> ${i18n('agents.new')}</a>
                </div>
            </div>
            <div class="row g-3">
                ${cards.length === 0 ? `<div class="col-12 text-secondary">${i18n('agents.empty')}</div>` : ''}
                ${cards.join('')}
            </div>
            ${this.previewModalMarkup()}`;

        this.wireNative();
        // No stopPropagation: these sit in the card footer, which the card's
        // click-to-edit ignores, and stopping the event would keep Bootstrap
        // from closing the menu they live in.
        App.container.querySelectorAll('[data-preview]').forEach(btn => {
            btn.onclick = () => this.openPreviewById(btn.dataset.preview);
        });
        App.container.querySelectorAll('[data-clone]').forEach(btn => {
            btn.onclick = () => { location.hash = `#/agents/new/${btn.dataset.clone}`; };
        });
        App.container.querySelectorAll('[data-export]').forEach(btn => {
            btn.onclick = () => this.exportPackage(btn.dataset.export);
        });
        document.getElementById('agent-import').onchange = (e) => {
            const file = e.target.files[0];
            e.target.value = '';  // the same file can be picked again after a fix
            if (file) this.importPackage(file);
        };
        // Start/stop = flip the persisted `live` flag: the scheduler notices
        // within one scan, and a started agent survives server restarts.
        App.container.querySelectorAll('[data-live-toggle]').forEach(btn => {
            btn.onclick = async () => {
                const agent = agents.find(x => x.id === btn.dataset.liveToggle);
                if (!agent) return;
                try {
                    await App.api('PUT', `/agents/${agent.id}`, { ...agent, live: !agent.live });
                    App.toast(i18n(agent.live ? 'agents.liveStopped' : 'agents.liveStarted'));
                    this.renderList();
                } catch (err) {
                    App.toast(err.message, 'danger');
                }
            };
        });
    },

    /** Download the agent as one file (GET /agents/{id}/export). Through fetch,
     *  not a plain link: the request must carry the API key header. */
    async exportPackage(agentId) {
        try {
            const res = await fetch(App.apiUrl(`/agents/${encodeURIComponent(agentId)}/export`),
                                    { headers: App.authHeaders() });
            if (!res.ok) throw new Error(App.errorText(await res.text()) || `HTTP ${res.status}`);
            const url = URL.createObjectURL(await res.blob());
            const a = Object.assign(document.createElement('a'),
                                    { href: url, download: `myagent-${agentId}.tar.gz` });
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (err) { App.toast(err.message, 'danger'); }
    },

    /** Install a package (POST /agents/import, raw body). A conflict is asked
     *  about, never overwritten silently; what the package could not bring
     *  (model, MCP tools, passwords) is listed, because the agent will not
     *  work until it is there. */
    async importPackage(file, overwrite = false) {
        const send = () => fetch(App.apiUrl('/agents/import' + (overwrite ? '?overwrite=true' : '')), {
            method: 'POST', body: file,
            headers: { 'Content-Type': 'application/gzip', ...App.authHeaders() },
        });
        try {
            const res = await send();
            const text = await res.text();
            if (res.status === 409 && !overwrite) {
                let what = text;
                try { what = JSON.parse(text).detail.conflicts.join(', '); } catch (e) { /* raw */ }
                if (confirm(i18n('agents.importConflict', { what }))) {
                    return this.importPackage(file, true);
                }
                return;
            }
            if (!res.ok) throw new Error(App.errorText(text) || `HTTP ${res.status}`);
            const r = JSON.parse(text);
            const todo = [];
            if (r.missing_model) todo.push(i18n('agents.importNoModel', { model: r.missing_model }));
            if (r.external_tools.length) todo.push(i18n('agents.importMcp', { tools: r.external_tools.join(', ') }));
            if ((r.missing_skills || []).length) todo.push(i18n('agents.importSkills', { skills: r.missing_skills.join(', ') }));
            for (const [tool, keys] of Object.entries(r.missing_settings)) {
                todo.push(i18n('agents.importSecrets', { tool, keys: keys.join(', ') }));
            }
            App.toast(i18n('agents.imported', { id: r.agent_id }));
            if (todo.length) alert(i18n('agents.importTodo') + '\n\n• ' + todo.join('\n• '));
            location.hash = `#/agents/${encodeURIComponent(r.agent_id)}`;
        } catch (err) { App.toast(err.message, 'danger'); }
    },

    /** Translated label of an autonomy state (the API's raw enum values were
     *  reaching the screen untranslated). */
    stateLabel(state) {
        const keys = { running: 'agents.stateRunning', idle: 'agents.stateIdle',
                       retrying: 'agents.stateRetrying', error: 'agents.stateError',
                       rate_limited: 'agents.stateRateLimited',
                       disabled: 'agents.stateDisabled' };
        return keys[state] ? i18n(keys[state]) : state;
    },

    /** The "last wake / next wake / pending" parts, shared by the card badge
     *  tooltip and the form's wake-status line (the two copies had already
     *  diverged on the '—' fallback). */
    wakeSummary(status) {
        if (!status) return [];
        const bits = [];
        if (status.last_wake) {
            bits.push(`${i18n('agents.lastWake')}: ${status.last_wake} (${status.last_result || '—'})`);
        }
        // While the error backoff runs, next_wake is the due task's own next_at
        // and sits in the PAST — retry_after is what actually gates the attempt.
        if (status.retry_after && status.retry_after > new Date().toISOString().slice(0, 19)) {
            bits.push(`${i18n('agents.nextRetry')}: ${status.retry_after}`);
        } else if (status.next_wake) {
            bits.push(`${i18n('agents.nextWake')}: ${status.next_wake}`);
        }
        if (status.tasks) {
            bits.push(i18n('agents.scheduledTasks', { n: status.tasks }));
        }
        return bits;
    },

    liveBadge(agent, status) {
        if (!agent.live) return '';
        const state = (status && status.state) || 'idle';
        // 'retrying' is amber, not red: the agent is still working through its
        // error backoff, and red said "stopped" for something that isn't.
        const color = { running: 'bg-primary', idle: 'bg-success',
                        retrying: 'bg-warning text-dark', error: 'bg-danger',
                        rate_limited: 'bg-warning text-dark' }[state] || 'bg-secondary';
        const tip = this.wakeSummary(status).join(' · ');
        const label = i18n('agents.liveBadge');
        return `<span class="badge ${color}" title="${App.escAttr(tip)}">` +
               `<i class="bi bi-broadcast"></i> ${label}${state !== 'idle' ? ': ' + this.stateLabel(state) : ''}</span>`;
    },

    /** An installed agent. `nat` is its entry in the bundled catalog when it has
     *  one: only the exceptional state is drawn, so "modified" (and the reset
     *  that undoes it) appears for an edited native agent and a pristine one
     *  says nothing. */
    agentCard(a, nat, status) {
        const id = App.escAttr(a.id);
        const resetBtn = nat && nat.modified
            ? `<button type="button" class="btn btn-sm btn-outline-warning" data-native-reset="${id}"
                       title="${App.escAttr(i18n('agents.reset'))}">
                   <i class="bi bi-arrow-counterclockwise"></i>
               </button>`
            : '';
        const toolCount = (a.tools || []).length;
        const model = !a.model_id || a.model_id === 'default'
            ? i18n('agents.modelBadgeDefault') : i18n('agents.modelBadge', { model: a.model_id });
        // One visible action, the everyday one (chat); the rest behind "⋯".
        // The footer is outside the card's click-to-edit: a click there never
        // navigates, so the menu needs no stopPropagation (which would also
        // keep Bootstrap from closing it).
        return `
            <div class="col-md-6 col-lg-4 col-xl-3">
                <div class="card card-agent h-100" onclick="if (!event.target.closest('.card-footer')) location.hash='#/agents/${id}'">
                    <div class="card-body">
                        <h5 class="card-title">${App.esc(a.name)}<i class="bi bi-pencil card-edit-hint"
                            title="${App.escAttr(i18n('common.edit'))}"></i></h5>
                        <p class="card-text text-secondary small card-desc"
                           title="${App.escAttr(a.description || '')}">${App.esc(a.description || '')}</p>
                        <div class="small d-flex flex-wrap gap-1">
                            ${this.liveBadge(a, status)}
                            <span class="badge bg-secondary">${App.esc(model)}</span>
                            <span class="badge bg-info">${App.esc(toolCount === 1
                                ? i18n('agents.toolsBadgeOne') : i18n('agents.toolsBadge', { count: toolCount }))}</span>
                            ${nat && nat.modified ? `<span class="badge bg-warning text-dark">${i18n('agents.statusModified')}</span>` : ''}
                            ${a.folder_missing ? `<span class="badge bg-danger" title="${App.escAttr(a.folder.path)}">
                                <i class="bi bi-folder-x"></i> ${i18n('agents.folderMissingBadge')}</span>` : ''}
                            ${(a.skill_warnings || []).length ? `<span class="badge bg-danger" title="${App.escAttr(this.skillWarningText(a.skill_warnings))}">
                                <i class="bi bi-journal-x"></i> ${i18n('agents.skillWarningBadge')}</span>` : ''}
                        </div>
                    </div>
                    <div class="card-footer d-flex gap-2 align-items-center">
                        <a href="#/chat/${id}" class="btn btn-sm btn-outline-primary">
                            <i class="bi bi-chat-dots"></i> ${i18n('agents.chat')}
                        </a>
                        ${resetBtn}
                        <div class="dropdown ms-auto">
                            <button type="button" class="btn btn-sm btn-outline-secondary" data-bs-toggle="dropdown"
                                    aria-expanded="false" title="${App.escAttr(i18n('agents.moreActions'))}"
                                    aria-label="${App.escAttr(i18n('agents.moreActions'))}">
                                <i class="bi bi-three-dots"></i>
                            </button>
                            <ul class="dropdown-menu dropdown-menu-end">
                                <li><button type="button" class="dropdown-item" data-preview="${id}">
                                    <i class="bi bi-diagram-3"></i> ${i18n('agents.preview')}</button></li>
                                <li><button type="button" class="dropdown-item" data-clone="${id}">
                                    <i class="bi bi-copy"></i> ${i18n('agents.clone')}</button></li>
                                <li><button type="button" class="dropdown-item" data-export="${id}">
                                    <i class="bi bi-box-arrow-up"></i> ${i18n('agents.exportPackage')}</button></li>
                                <li><hr class="dropdown-divider"></li>
                                <li><button type="button" class="dropdown-item" data-live-toggle="${id}">
                                    <i class="bi ${a.live ? 'bi-stop-fill text-danger' : 'bi-play-fill text-success'}"></i>
                                    ${i18n(a.live ? 'agents.liveStop' : 'agents.liveStart')}</button></li>
                            </ul>
                        </div>
                    </div>
                </div>
            </div>`;
    },

    /** A native agent that is missing from the workspace: same card, dimmed and
     *  not clickable (there is nothing to open yet), with the one action that
     *  applies — bring it back. */
    missingCard(n) {
        const id = App.escAttr(n.id);
        return `
            <div class="col-md-6 col-lg-4 col-xl-3">
                <div class="card card-ghost h-100">
                    <div class="card-body">
                        <h5 class="card-title">${App.esc(n.name)}</h5>
                        <p class="card-text text-secondary small card-desc"
                           title="${App.escAttr(n.description || '')}">${App.esc(n.description || '')}</p>
                        <div class="small">
                            ${n.model_id ? `<span class="badge bg-secondary">${App.esc(n.model_id)}</span>` : ''}
                            <span class="badge bg-secondary-subtle text-secondary-emphasis"
                                  title="${App.escAttr(i18n('agents.missingHint'))}">${i18n('agents.statusNotInstalled')}</span>
                        </div>
                    </div>
                    <div class="card-footer">
                        <button type="button" class="btn btn-sm btn-primary" data-native-import="${id}">
                            <i class="bi bi-download"></i> ${i18n('agents.import')}
                        </button>
                    </div>
                </div>
            </div>`;
    },

    // Both actions live on a card, and an agent card navigates on click:
    // stop the event or importing/resetting would also open the editor.
    wireNative() {
        App.container.querySelectorAll('[data-native-import]').forEach(btn => {
            btn.onclick = (e) => { e.stopPropagation(); this.importNative(btn.dataset.nativeImport, false); };
        });
        App.container.querySelectorAll('[data-native-reset]').forEach(btn => {
            btn.onclick = (e) => {
                e.stopPropagation();
                if (!confirm(i18n('agents.confirmReset'))) return;
                this.importNative(btn.dataset.nativeReset, true);
            };
        });
    },

    async importNative(id, overwrite) {
        try {
            await App.api('POST', `/agents/native/${id}/import`, { overwrite });
            App.toast(i18n(overwrite ? 'agents.reimported' : 'agents.imported'));
            this.renderList();
        } catch (err) {
            App.toast(err.message, 'danger');
        }
    },

    /** The form's help texts are paragraphs; CSS cuts each to two lines
     *  (.form-text in #agent-form) and a click or Enter shows the rest.
     *
     *  Only a text that IS cut becomes a tab stop, which can be measured only
     *  on a visible pane: hence the pass on every tab shown, not one at render.
     *  Clicks on a link or button inside a hint are left alone. */
    wireLongHints(form) {
        if (!form) return;
        const toggle = (el) => {
            const open = el.classList.toggle('expanded');
            el.setAttribute('aria-expanded', String(open));
        };
        const mark = (scope) => scope.querySelectorAll('.form-text:not([tabindex])').forEach(el => {
            if (el.scrollHeight <= el.clientHeight + 1) return;
            el.tabIndex = 0;
            el.setAttribute('role', 'button');
            el.setAttribute('aria-expanded', 'false');
        });
        form.addEventListener('click', (e) => {
            const el = e.target.closest('.form-text[tabindex]');
            if (el && !e.target.closest('a, button, input')) toggle(el);
        });
        form.addEventListener('keydown', (e) => {
            const el = e.target.closest?.('.form-text[tabindex]');
            if (el && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); toggle(el); }
        });
        form.addEventListener('shown.bs.tab', () => mark(form));
        mark(form);
    },

    /** Tool grants the form manages on the user's behalf, and therefore does NOT
     *  offer in the picker.
     *
     *  `hideIds`/`hideCategory` say what leaves the picker; `grant` says what
     *  readForm() puts back. Both live in the same entry on purpose: a grant can
     *  never be hidden without also being derived, or the next save would
     *  silently revoke it. `state` is the partial object readForm() has already
     *  built, so the derivation reads the values that are about to be saved.
     *
     *  The rule for deciding whether a group belongs here or in RELOCATED_TOOLS:
     *  derive a group wildcard when the group is ONE user-visible concept behind
     *  ONE switch (memory — memory_tools._gate() refuses all three on the same
     *  flag, so offering them separately only ever produced a broken agent).
     *  Relocate it into explicit grants when the members are independently
     *  meaningful (autonomy — reach the user / schedule for self / flip own
     *  live: three capabilities with three different dependencies). */
    DERIVED_TOOLS: [
        {
            key: 'memory',
            hideCategory: 'memory',
            // The wildcard rather than the three ids: it is the bundled seed's
            // own idiom (server/config/agents/master.json) and it does not
            // hardcode a backend folder listing in the frontend. Both grant
            // shapes resolve to identical definition lists server-side.
            grant: (s) => (s.memory_enabled ? ['memory/*'] : []),
        },
        {
            key: 'delegate',
            // Flat internal tools — no category wildcard covers them. The
            // executor injects the agents directory only when call_agent is
            // granted, and internal.py's call_agent handler is the real gate,
            // so delegation must be granted explicitly and can never be merely
            // implied.
            //
            // recall_delegation rides WITH it because the two are one concept
            // split in half: it reads executor.delegations, which nothing but
            // call_agent ever fills. Alone it is a schema sent every iteration
            // that can only ever answer "no agent has been called". Missing
            // while call_agent is granted is the worse half: _build_findings
            // checks for it (can_recall) and silently drops the "recall for the
            // rest" pointer at a truncation, so a long sub-agent reply becomes
            // unrecoverable — the exact bug this tool was written for.
            hideIds: ['call_agent', 'recall_delegation'],
            grant: (s) => (s.delegate ? ['call_agent', 'recall_delegation'] : []),
        },
    ],

    /** Tool grants MOVED out of the picker to a tab where each gets its own
     *  explanation. NOT derived: they stay explicit `.tool-check` checkboxes
     *  with the same value/id shape toolPicker's row() produces, so readForm()
     *  needs no special case. `expand` normalizes a stored group wildcard into
     *  per-tool state on load, because the three tools mean three different
     *  things and collapsing them back would flatten that. */
    RELOCATED_TOOLS: [
        { category: 'autonomy', expand: 'autonomy/*', pane: 'autonomy',
          label: 'agents.autoTools', hint: 'agents.autoToolsHint' },
        // notify_user alone, out of autonomy since 2026-11-25: a chat agent
        // sends messages too ("say hi to the living room"), and filing it under
        // Autonomy made it look like a live-only capability.
        { category: 'messaging', expand: 'messaging/*', pane: 'tools',
          label: 'agents.messagingTools', hint: 'agents.messagingToolsHint' },
        // Self-modification. Relocated for the usual reason (writing an agent
        // and writing a tool are two capabilities, and most agents should hold
        // neither) and, unlike every other group, it must NEVER be granted as
        // `self_management/*`: a category wildcard re-expands against the
        // folder's CURRENT contents at every turn, so a tool added to this
        // group later would silently widen what an existing agent may do to
        // MyAgent itself. Per-tool grants are the whole point of the box.
        { category: 'self_management', expand: 'self_management/*', pane: 'tools',
          label: 'agents.selfTools', hint: 'agents.selfToolsHint' },
    ],

    /** Tools the SERVER injects into a turn, which therefore must never appear
     *  in the picker: granting one would be meaningless (the executor adds it on
     *  its own when the agent's flag asks for it) and unchecking it would not
     *  take it away. A third source beside DERIVED_TOOLS and RELOCATED_TOOLS
     *  because both of those own a grant — these own none, they are hidden and
     *  nothing else. `activate_tools` is the gate of `lazy_tools` and loads
     *  skills (server/app/engine/executor.py). */
    INJECTED_TOOLS: ['activate_tools'],

    /** AutonomousConfig defaults — mirrors server/app/models.py.
     *
     *  ONE table drives three things that used to be three separate copies: the
     *  value each field renders, the fallback readForm() uses when a field is
     *  emptied, and the all-defaults test that decides `autonomous: null` (the
     *  server's own "None = all defaults"). Declared in the model's field order
     *  so the emitted JSON keeps its key order and saving an unchanged agent
     *  produces no diff. `group` is where the field is laid out, not what it
     *  means. */
    // Label/min/step of the numeric ones live in numSpecs() (RangeField), the
    // single authority — stale copies here once looked authoritative and were not.
    // Defaults flow the other way: numSpecs() reads its dflt from this table.
    AUTO_FIELDS: [
        { key: 'max_wakes_per_hour',     el: 'f-auto-maxwakes',     type: 'int',  dflt: 12,   group: 'grid' },
        { key: 'max_consecutive_errors', el: 'f-auto-maxerrors',    type: 'int',  dflt: 5,    group: 'grid' },
        { key: 'wake_timeout_s',         el: 'f-auto-timeout',      type: 'int',  dflt: 600,  group: 'grid' },
        { key: 'notify_to',              el: 'f-auto-to',           type: 'text', dflt: '',   group: 'notify' },
    ],

    /** Slider specs for the agent's numeric fields, keyed by input id.
     *
     *  A function, not a const: every string goes through i18n(), and switching
     *  language re-renders the page — the same reason ModelsPage.optionSpecs() is
     *  a function.
     *
     *  `steps` turns the slider into an index picker over hand-picked values, the
     *  only way 0 -> 86400 fits under one thumb; fields without it are linear.
     *  `describe(v, ctx)` is the live sentence under the slider and may return
     *  {text, warn} to flag a value that will bite. `deps` lists the other fields
     *  a sentence mentions, so both refresh together. */
    /** "With Qwen3.5 (32k): 10.7k tokens." under a share slider. */
    roomNote(pct, c) {
        if (!c.room) return '';
        return ' ' + i18n('agents.f.share.room', { ...this.roomArgs(c.room),
            n: RangeField.fmt.tokens(Math.floor(c.room.fit * pct / 100)) });
    },

    roomArgs(room) {
        return { model: room.model_name, window: ModelsPage.fmtTokens(room.window) };
    },

    numSpecs() {
        const F = RangeField.fmt;
        const K = 'agents.f.';
        // Autonomy defaults come from AUTO_FIELDS — the same values
        // readAutoConfig() compares against, so the two cannot drift.
        const A = Object.fromEntries(this.AUTO_FIELDS.map(f => [f.el, f.dflt]));
        return {
            'f-maxiter': {
                id: 'f-maxiter', int: true, dflt: 10, min: 1, max: 50,
                steps: [1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 50],
                label: i18n('agents.maxIterations'),
                help: i18n(K + 'maxiter.help'),
                fmt: (v) => F.int(v),
                // Both limits and the tool list, because the sentence below is
                // about their RELATION: a round usually carries one tool call,
                // so N rounds reach about N actions. `agent-form` rather than
                // the tool checkboxes one by one — a change event bubbles, and
                // the sentence must not go stale when the last tool is removed.
                deps: ['f-maxtools', 'agent-form'],
                describe: (v, c) => {
                    const base = v <= 1 ? { text: i18n(K + 'maxiter.b.one'), warn: true }
                        : v <= 3 ? i18n(K + 'maxiter.b.low', { n: F.int(v) })
                        : v <= 10 ? i18n(K + 'maxiter.b.mid', { n: F.int(v) })
                        : { text: i18n(K + 'maxiter.b.high', { n: F.int(v) }) };
                    const text = typeof base === 'string' ? base : base.text;
                    const warn = typeof base === 'string' ? false : !!base.warn;
                    const m = c.maxTools ?? 0;
                    // No tools: the iteration budget IS the budget (a
                    // conversation agent), and there is nothing to shadow.
                    if (!c.toolCount || !m || v >= m) return { text, warn };
                    return { text: text + ' ' + i18n(K + 'maxiter.b.shadowed',
                                                     { n: F.int(v), m: F.int(m) }),
                             warn: true };
                },
            },
            'f-maxtools': {
                id: 'f-maxtools', int: true, dflt: 5, min: 1, max: 50,
                steps: [1, 2, 3, 5, 8, 12, 20, 30, 50],
                label: i18n('agents.maxToolCalls'),
                help: i18n(K + 'maxtools.help'),
                fmt: (v) => F.int(v),
                describe: (v) => v <= 1 ? i18n(K + 'maxtools.b.one')
                    : v <= 5 ? i18n(K + 'maxtools.b.low', { n: F.int(v) })
                    : v <= 12 ? i18n(K + 'maxtools.b.mid', { n: F.int(v) })
                    : i18n(K + 'maxtools.b.high', { n: F.int(v) }),
            },
            'f-temp': {
                id: 'f-temp', dflt: 0.7, min: 0, max: 2, step: 0.05,
                label: i18n('agents.temperature'), hint: i18n('agents.temperatureHint'),
                help: i18n(K + 'temp.help'),
                fmt: (v) => F.num(v),
                describe: (v) => v === 0 ? i18n(K + 'temp.b.zero')
                    : v <= 0.3 ? i18n(K + 'temp.b.low', { v: F.num(v) })
                    : v <= 0.8 ? i18n(K + 'temp.b.mid', { v: F.num(v) })
                    : v <= 1.2 ? i18n(K + 'temp.b.high', { v: F.num(v) })
                    : { text: i18n(K + 'temp.b.wild', { v: F.num(v) }), warn: true },
            },
            'f-resp-temp': {
                // null = inherit temperature, then ModelConfig.options.temperature,
                // then the provider default. A slider cannot express that, so the
                // checkbox owns the third state and the slider only exists once the
                // user has opted into a distinct value.
                id: 'f-resp-temp', dflt: 0.4, fallback: 0.4, nullable: true,
                min: 0, max: 2, step: 0.05,
                label: i18n('agents.respTemperature'), hint: i18n('agents.respTemperatureHint'),
                toggle: i18n(K + 'respTemp.toggle'),
                help: i18n(K + 'respTemp.help'),
                deps: ['f-temp', 'f-model'],
                fmt: (v) => F.num(v),
                fmtOff: (c) => i18n(K + 'respTemp.badgeOff', { v: F.num(c.temp) }),
                describeOff: (c) => ({ text: i18n(K + 'respTemp.b.off', { v: F.num(c.temp) }), muted: true }),
                describe: (v, c) => {
                    const band = v <= 0.3 ? i18n(K + 'respTemp.b.low', { v: F.num(v) })
                        : v <= 0.7 ? i18n(K + 'respTemp.b.mid', { v: F.num(v) })
                        : i18n(K + 'respTemp.b.high', { v: F.num(v) });
                    // Where it actually applies depends on the provider: llama.cpp
                    // is forced into text-mode tool calling, so it drives every
                    // reply after the first tool results; a native tool caller only
                    // sees it in the forced final-answer pass.
                    const note = !c.model ? ''
                        : ' ' + i18n(K + (c.model.provider === 'llamacpp' ? 'respTemp.noteText'
                                                                         : 'respTemp.noteNative'),
                                     { model: c.model.name });
                    return band + note;
                },
            },
            'f-memthreshold': {
                id: 'f-memthreshold', int: true, dflt: 4000, min: 200, max: 64000,
                steps: [1000, 2000, 3000, 4000, 6000, 8000, 12000, 16000, 24000, 32000, 48000, 64000],
                label: i18n('agents.memoryThreshold'),
                help: i18n(K + 'memthreshold.help'),
                deps: ['f-memory', 'f-histshare'],
                mutedWhen: (c) => !c.memoryOn,
                fmt: (v) => F.tokens(v),
                describe: (v, c) => {
                    if (!c.memoryOn) return { text: i18n(K + 'memthreshold.b.memoryOff'), muted: true };
                    // Same rule as AgentExecutor.compaction_threshold.
                    if (c.room) {
                        const quota = Math.floor(c.room.fit * c.histShare / 100);
                        if (quota < v) return i18n(K + 'memthreshold.b.byShare',
                            { ...this.roomArgs(c.room), q: F.tokens(quota), v: F.tokens(v) });
                    }
                    const half = F.tokens(Math.max(1, Math.floor(v / 2)));
                    return v <= 2000 ? i18n(K + 'memthreshold.b.low', { v: F.tokens(v), half })
                        : v <= 8000 ? i18n(K + 'memthreshold.b.mid', { v: F.tokens(v), half })
                        : v <= 24000 ? i18n(K + 'memthreshold.b.high', { v: F.tokens(v), half })
                        : { text: i18n(K + 'memthreshold.b.huge', { v: F.tokens(v), half }), warn: true };
                },
            },
            // Shares of the room the model has for messages, enforced at every
            // turn (executor: newest_turns, _build_memory_section).
            'f-memshare': {
                id: 'f-memshare', int: true, dflt: 15, min: 0, max: 60, step: 5,
                label: i18n('agents.memoryShare'),
                help: i18n(K + 'memshare.help'),
                deps: ['f-memory', 'f-histshare'],
                mutedWhen: (c) => !c.memoryOn,
                fmt: (v) => F.int(v) + ' %',
                describe: (v, c) => !c.memoryOn ? { text: i18n(K + 'memshare.b.memoryOff'), muted: true }
                    : v === 0 ? { text: i18n(K + 'memshare.b.zero'), warn: true }
                    : i18n(K + 'memshare.b.on', { v: F.int(v) }) + this.roomNote(v, c),
            },
            'f-histshare': {
                id: 'f-histshare', int: true, dflt: 35, min: 5, max: 80, step: 5,
                label: i18n('agents.historyShare'),
                help: i18n(K + 'histshare.help'),
                deps: ['f-memshare', 'f-memory'],
                fmt: (v) => F.int(v) + ' %',
                describe: (v, c) => {
                    const sum = v + (c.memoryOn ? c.memShare : 0);
                    return sum > 70
                        ? { text: i18n(K + 'histshare.b.crowded', { sum: F.int(sum), rest: F.int(100 - sum) }), warn: true }
                        : i18n(K + 'histshare.b.on', { v: F.int(v) }) + this.roomNote(v, c);
                },
            },
            // Agent.sticky_tools_share: how much of the model's room the tools
            // of the last turns may take at the start of the next one.
            'f-stickyshare': {
                id: 'f-stickyshare', int: true, dflt: 10, min: 0, max: 50, step: 5,
                label: i18n('agents.stickyShare'),
                help: i18n(K + 'stickyshare.help'),
                fmt: (v) => F.int(v) + ' %',
                describe: (v, c) => v === 0 ? { text: i18n(K + 'stickyshare.b.zero'), muted: true }
                    : i18n(K + 'stickyshare.b.on', { v: F.int(v) }) + this.roomNote(v, c),
            },
            'f-auto-maxwakes': {
                id: 'f-auto-maxwakes', int: true, dflt: A['f-auto-maxwakes'], min: 1, max: 120,
                steps: [1, 2, 3, 4, 6, 12, 20, 30, 60, 120],
                label: i18n('agents.autoMaxWakes'),
                help: i18n(K + 'maxwakes.help'),
                fmt: (v) => F.perHour(v),
                // The pace itself is the task list's business now; what this
                // knob still decides is the ceiling, i.e. the shortest interval
                // a recurring task can actually achieve.
                describe: (v) => i18n(K + 'maxwakes.b.cap',
                                      { n: F.int(v), r: F.seconds(Math.ceil(3600 / v)) }),
            },
            'f-auto-maxerrors': {
                // 0 is a footgun, not "unlimited" (1 >= 0 pauses on the first
                // failure), so the slider starts at 1. A stored 0 is still shown —
                // spliced in — with a sentence that says what it really does.
                id: 'f-auto-maxerrors', int: true, dflt: A['f-auto-maxerrors'], min: 1, max: 20,
                steps: [1, 2, 3, 5, 8, 10, 20],
                label: i18n('agents.autoMaxErrors'),
                help: i18n(K + 'maxerrors.help'),
                fmt: (v) => F.int(v),
                describe: (v) => v <= 0 ? { text: i18n(K + 'maxerrors.b.zero'), warn: true }
                    : v === 1 ? i18n(K + 'maxerrors.b.one')
                    : v <= 5 ? i18n(K + 'maxerrors.b.mid', { n: F.int(v) })
                    : i18n(K + 'maxerrors.b.high', { n: F.int(v) }),
            },
            'f-auto-timeout': {
                id: 'f-auto-timeout', int: true, dflt: A['f-auto-timeout'], min: 30, max: 3600,
                steps: [60, 120, 300, 600, 900, 1800, 3600],
                label: i18n('agents.autoTimeout'),
                help: i18n(K + 'timeout.help'),
                deps: ['f-maxiter', 'f-auto-maxerrors'],
                fmt: (v) => F.seconds(v),
                describe: (v, c) => v < 600
                    ? { text: i18n(K + 'timeout.b.low', { v: F.seconds(v), it: F.int(c.maxIter) }), warn: true }
                    : v <= 1800 ? i18n(K + 'timeout.b.mid', { v: F.seconds(v) })
                    : i18n(K + 'timeout.b.high', { v: F.seconds(v), e: F.int(c.maxErrors) }),
            },
        };
    },

    /** Which tab the form reopens on, remembered per agent id: the real loop is
     *  save -> list -> reopen, so landing where you left off helps. A DIFFERENT
     *  agent (or a new one) always starts on General — landing on Autonomy for
     *  an agent you have never seen is disorienting. Also survives a locale
     *  switch, which re-renders the page through App.route(). */
    _formTab: { id: null, tab: 'general' },

    /** { ids, categories } — everything the picker must not render. Relocated
     *  groups are hidden from the picker too, but they are rendered elsewhere,
     *  so they are NOT derived. */
    hiddenToolSet() {
        const ids = new Set(), categories = new Set();
        this.DERIVED_TOOLS.forEach(d => {
            (d.hideIds || []).forEach(i => ids.add(i));
            if (d.hideCategory) categories.add(d.hideCategory);
        });
        this.RELOCATED_TOOLS.forEach(r => categories.add(r.category));
        this.INJECTED_TOOLS.forEach(i => ids.add(i));
        return { ids, categories };
    },

    /** Tool grants implied by `state`, in table order. */
    derivedGrants(state) {
        return this.DERIVED_TOOLS.flatMap(d => d.grant(state));
    },

    /** ONE relocated group's checkboxes, in whichever pane owns it.
     *
     *  The rows are deliberately the same `.tool-check` shape toolPicker's row()
     *  produces, so readForm() reads them without knowing they were moved — and
     *  so a member that leaves the group keeps its grant readable. `extra` is
     *  markup that belongs INSIDE the same frame because it qualifies these
     *  tools (autonomy's "may schedule for others"), not beside it. An empty
     *  group renders nothing at all rather than an empty frame: on a machine
     *  whose user layer disabled the tools, a titled box with no rows reads
     *  like a bug.
     */
    relocatedBox(group, isOn, extra = '') {
        if (!group || group.tools.length === 0) return '';
        return `
            <div class="border rounded p-2 mb-3">
                <label class="form-label small mb-1">${i18n(group.label)}</label>
                ${group.tools.map(t => `
                    <div class="form-check">
                        <input class="form-check-input tool-check" type="checkbox" value="${App.escAttr(t.id)}"
                               id="tool-${App.escAttr(t.id)}" ${isOn(group, t.id) ? 'checked' : ''}>
                        <label class="form-check-label" for="tool-${App.escAttr(t.id)}">
                            ${App.esc(this.toolText('toolLabel', t, t.name))}
                        </label>
                        <div class="form-text">${App.esc(this.toolText('toolHint', t, t.description))}</div>
                    </div>`).join('')}
                <div class="form-text">${i18n(group.hint)}</div>
                ${extra}
            </div>`;
    },

    /** Label / explanation for a relocated tool. I18n.t() returns the KEY when a
     *  string is missing, so a tool dropped into the group later falls back to
     *  its own catalog metadata instead of printing "agents.toolHint.x". */
    toolText(prefix, tool, fallback) {
        const key = `agents.${prefix}.${tool.id}`;
        const text = i18n(key);
        return text === key ? (fallback || '') : text;
    },

    /** Who this agent's notifications reach, and through which bot.
     *
     *  Read-only, computed by the connectors plugin with the code a real send
     *  runs (GET /api/connectors/reach): the bot is chosen by rule — the agent's
     *  own bots first, then the one the person already talks to — and a rule
     *  nobody can see is a rule nobody trusts. "Answered by" is there because
     *  the reply goes to the BOT's agent, which may be another one. */
    reachTable(rows, agentId) {
        if (!rows.length) return '';
        const cell = (r) => r.bot_id
            ? `<td>${App.esc(r.bot_name)} <span class="text-secondary">(${App.esc(r.channel)})</span></td>
               <td class="${r.answered_by && r.answered_by !== agentId ? 'text-warning-emphasis' : ''}">${App.esc(r.answered_by || '—')}</td>`
            : `<td colspan="2" class="text-warning-emphasis">
                   <i class="bi bi-exclamation-triangle"></i> ${App.esc(r.undecided.length
                       ? i18n('agents.reachUndecided', { bots: r.undecided.join(', ') })
                       : i18n('agents.reachNoBot'))}</td>`;
        return `
            <div class="small text-secondary mt-3 mb-1">${i18n('agents.reachTitle')}</div>
            <div class="table-responsive">
                <table class="table table-sm small mb-1">
                    <thead><tr>
                        <th>${i18n('agents.reachContact')}</th>
                        <th>${i18n('agents.reachBot')}</th>
                        <th>${i18n('agents.reachAnswers')}</th>
                    </tr></thead>
                    <tbody>${rows.map(r => `<tr><td>${App.esc(r.contact)}</td>${cell(r)}</tr>`).join('')}</tbody>
                </table>
            </div>
            <div class="form-text">${i18n('agents.reachHint')}</div>`;
    },

    /** The four numeric autonomy knobs, from AUTO_FIELDS. Two-up from md up: each
     *  half is wide enough for a usable track plus its number box, and phones get
     *  one per row. */
    autoGrid(auto, specs) {
        return this.AUTO_FIELDS.filter(f => f.group === 'grid').map(f => `
            <div class="col-12 col-md-6">
                ${RangeField.render(specs[f.el], auto[f.key] ?? f.dflt)}
            </div>`).join('');
    },

    /** This agent's schedule, read-only, with links to the Tasks page.
     *
     *  Deliberately NOT an editable list: tasks are their own resource with
     *  their own save cycle, and nesting a second CRUD inside this form would
     *  make "Save agent" ambiguous. What it must not do is hide them — Live on
     *  with no task is the one configuration that looks right and does nothing.
     *  Rendering is delegated to TasksPage so the wording matches that page. */
    taskBox(agentId, tasks) {
        if (!agentId) {
            return `<div class="form-text mb-3">${i18n('agents.tasksSaveFirst')}</div>`;
        }
        const rows = (tasks || []).map(t => `
            <div class="d-flex flex-wrap gap-2 align-items-baseline small ${t.enabled ? '' : 'opacity-50'}">
                <a href="#/tasks/${App.escAttr(t.id)}" class="text-decoration-none">${App.esc(t.prompt)}</a>
                <span class="text-secondary">${App.esc(TasksPage.describe(t))}</span>
                <span class="text-secondary ms-auto">${App.esc(t.enabled ? TasksPage.when(t.next_at) : i18n('tasks.disabled'))}</span>
            </div>`).join('');
        return `
            <div class="border rounded p-2 mb-3">
                <label class="form-label small mb-1">${i18n('agents.tasksTitle')}</label>
                ${rows || `<div class="form-text text-warning-emphasis">
                    <i class="bi bi-exclamation-triangle"></i> ${i18n('agents.tasksEmpty')}</div>`}
                <div class="form-text">${i18n('agents.tasksHint')}</div>
                <div class="d-flex gap-2 mt-2">
                    <a href="#/tasks/new/${App.escAttr(agentId)}" class="btn btn-sm btn-outline-primary">
                        <i class="bi bi-plus-lg"></i> ${i18n('agents.tasksAdd')}</a>
                    <a href="#/tasks" class="btn btn-sm btn-outline-secondary">${i18n('agents.tasksManage')}</a>
                </div>
            </div>`;
    },

    /** The autonomous block as the server wants it: the object, or null when
     *  every field is at its default (models.py: `autonomous: None` == all
     *  defaults, and the object is only stored once customized). */
    readAutoConfig() {
        const cfg = {};
        let allDefault = true;
        this.AUTO_FIELDS.forEach(f => {
            // Numbers go through RangeField.read (slider + number pair, number
            // authoritative); the two text fields are plain inputs.
            const v = f.type === 'int'
                ? (RangeField.read(f.el) ?? f.dflt)
                : document.getElementById(f.el).value.trim();
            cfg[f.key] = v;
            if (v !== f.dflt) allDefault = false;
        });
        return allDefault ? null : cfg;
    },

    /** Show the tab pane containing `el`, then run `after` once it is visible.
     *  bootstrap.Tab.show() is asynchronous, so anything that needs the element
     *  to be focusable has to wait for shown.bs.tab. */
    activateTabFor(el, after) {
        const pane = el.closest('.tab-pane');
        const trigger = pane && document.querySelector(`[data-bs-target="#${pane.id}"]`);
        if (!pane || !trigger || pane.classList.contains('active')) { if (after) after(); return; }
        if (after) trigger.addEventListener('shown.bs.tab', after, { once: true });
        bootstrap.Tab.getOrCreateInstance(trigger).show();
    },

    /** HTML5 validation across tabs.
     *
     *  A `required` control inside a hidden pane is NOT focusable: the browser
     *  refuses the submit and tells the user nothing (console only), so the form
     *  looks dead. The form therefore carries `novalidate` and we drive
     *  validation ourselves — find the first invalid control, ACTIVATE ITS TAB,
     *  mark that tab, and only then let the browser draw its own bubble on a
     *  control that is now visible.
     *
     *  Returns true when the form may be submitted. */
    validateAcrossTabs(form) {
        form.querySelectorAll('.nav-link.tab-error').forEach(t => t.classList.remove('tab-error'));
        if (form.checkValidity()) return true;
        const bad = form.querySelector(':invalid');
        if (!bad) return false;
        const pane = bad.closest('.tab-pane');
        const trigger = pane && document.querySelector(`[data-bs-target="#${pane.id}"]`);
        if (trigger) {
            trigger.classList.add('tab-error');
            trigger.title = i18n('agents.tabInvalid');
        }
        this.activateTabFor(bad, () => bad.reportValidity());
        return false;
    },

    /** Tab labels carry the state of the pane they hide, so nothing important is
     *  invisible: the granted-tool count, a dot when persistent memory is on
     *  (amber when saving would widen the grant), and the same broadcast icon
     *  the list card uses when the agent is live.
     *
     *  `d` is the object readForm() would send — ONE source of truth, so a badge
     *  can never disagree with what actually gets saved. */
    setTabIndicators(d, notes = {}) {
        const set = (tabId, html) => {
            const slot = document.querySelector(`#${tabId} .tab-state`);
            if (slot) slot.innerHTML = html;
        };
        set('tab-tools', `<span class="badge text-bg-secondary" title="${App.escAttr(i18n('agents.tabToolsCount', { n: d.tools.length }))}">${d.tools.length}</span>`);
        // The General dot means "this pane has something switched on", so it has
        // to name ALL of them: a dot that only ever meant "folder" would go on
        // reading as "folder" once a second switch could raise it.
        const general = [
            d.folder ? i18n('agents.tabFolderOn', { path: d.folder.path }) : '',
            d.date_in_prompt
                ? i18n('agents.tabDateOn') + (d.timezone ? ` (${d.timezone})` : '')
                : '',
        ].filter(Boolean);
        set('tab-general', general.length
            ? `<span class="tab-dot" title="${App.escAttr(general.join(' · '))}"></span>`
            : '');
        set('tab-memory', d.memory_enabled
            ? `<span class="tab-dot${notes.memoryWidening ? ' tab-dot-warn' : ''}" title="${App.escAttr(i18n('agents.tabMemoryOn'))}"></span>`
            : '');
        set('tab-autonomy', d.live
            ? `<i class="bi bi-broadcast" title="${App.escAttr(i18n('agents.live'))}"></i>`
            : '');
    },

    /** Tool checkbox list: ungrouped folder tools first, then one group per
     * tool category (folder group under tools/), then one group per MCP server.
     * Category and MCP groups behave the same way: a master checkbox grants the
     * whole group as a wildcard (`<category>/*` / `mcp:<server>/*`), or the
     * tools are selectable one by one.
     *
     * Every input carries class `tool-check` and its value is exactly what goes
     * into agent.tools, so readForm() needs no special cases. Ids the agent holds
     * but that no longer exist anywhere are rendered checked+disabled: readForm()
     * reads checked inputs (disabled included), so opening and saving an agent
     * while a server is down cannot silently drop its selections.
     *
     * `hidden` ({ ids, categories }, from hiddenToolSet()) excludes the grants the
     * form manages elsewhere — derived ones (memory, call_agent) and relocated
     * ones (autonomy). It filters the rows ONLY: the orphan set below is still
     * built from the unfiltered catalog, see the comment there. */
    /** The agent's pinned skills (Agent.skills) as checkboxes. A pinned id that
     * no longer resolves stays listed, checked, so saving does not drop it in
     * silence and unticking it is how it goes away (also when it is only
     * switched off). A skill over the size cap
     * cannot be newly pinned: the server would refuse to inject it. */
    skillPicker(list, pinned) {
        const row = (id, label, checked, extra, disabled) => `
            <div class="form-check">
                <input class="form-check-input skill-check" type="checkbox" value="${App.escAttr(id)}"
                       id="skill-${App.escAttr(id)}" ${checked ? 'checked' : ''} ${disabled ? 'disabled' : ''}>
                <label class="form-check-label" for="skill-${App.escAttr(id)}">${label}</label>
                ${extra}
            </div>`;
        // The Skills page lists switched-off and broken skills too: only the
        // usable ones can be pinned, the rest of the pinned ids are orphans.
        list = list.filter(s => s.enabled && s.valid);
        const known = new Set(list.map(s => s.id));
        const rows = list.map(s => row(s.id,
            `<strong>${App.esc(s.id)}</strong>`
                + (s.origin === 'custom' ? ` <span class="badge text-bg-secondary">${i18n('agents.skillUser')}</span>` : '')
                + (s.pinnable ? '' : ` <span class="badge text-bg-warning">${i18n('agents.skillTooLarge')}</span>`),
            pinned.includes(s.id),
            `<div class="form-text mt-0">${App.esc(s.description)}`
                + (s.tools.length ? ` <span class="text-secondary">· ${App.esc(i18n('agents.skillNeedsTools', { tools: s.tools.join(', ') }))}</span>` : '')
                + '</div>',
            !s.pinnable && !pinned.includes(s.id)));
        const orphans = pinned.filter(id => !known.has(id)).map(id => row(id,
            `<span class="text-secondary">${App.esc(id)}</span> <span class="badge text-bg-danger">${i18n('agents.skillNotFound')}</span>`,
            true, '', false));
        return rows.concat(orphans).join('')
            || `<div class="text-secondary">${i18n('agents.noSkills')}</div>`;
    },

    skillWarningText(warnings) {
        return warnings.map(w => i18n(`agents.skillWarn_${w.reason}`,
            { id: w.id, tools: (w.tools || []).join(', ') })).join(' · ');
    },

    toolPicker(tools, agentTools, mcpStatus, hidden) {
        const local = tools.filter(t => t.source !== 'mcp');
        const mcp = tools.filter(t => t.source === 'mcp');
        const status = mcpStatus || {};
        const hide = hidden || { ids: new Set(), categories: new Set() };
        const visible = local.filter(t => !hide.ids.has(t.id) && !hide.categories.has(t.category));

        const row = (value, label, checked, extra = '', cls = '', attrs = '') => `
            <div class="form-check">
                <input class="form-check-input tool-check ${cls}" type="checkbox" value="${App.escAttr(value)}"
                       id="tool-${App.escAttr(value)}" ${checked ? 'checked' : ''} ${attrs}>
                <label class="form-check-label" for="tool-${App.escAttr(value)}">${label}</label>
                ${extra}
            </div>`;

        // One collapsible-looking block per group: master wildcard row + the
        // individual tools indented under it. `key` must be unique across group
        // kinds ("cat:<name>" / "mcp:<sid>"), it only wires master <-> children.
        const groupBlock = (key, wildcard, head, tools_, emptyText) => `
            <div class="mt-2 pt-2 border-top">
                ${row(wildcard, head, agentTools.includes(wildcard),
                    '', 'group-all', `data-group-all="${App.escAttr(key)}"`)}
                ${tools_.length > 10 ? `<div class="form-text text-warning ms-4">${i18n('agents.mcpManyTools', { n: tools_.length })}</div>` : ''}
                <div class="ms-4" data-group-box="${App.escAttr(key)}">
                    ${tools_.length === 0 ? `<div class="form-text text-secondary">${emptyText}</div>` : ''}
                    ${tools_.map(t => row(
                        t.id,
                        `${App.esc(t.name)} <small class="text-secondary">(${App.esc(t.id)})</small>`,
                        agentTools.includes(t.id),
                        '',
                        'group-tool',
                    )).join('')}
                </div>
            </div>`;

        const flat = visible.filter(t => !t.category);
        let html = flat.map(t => row(
            t.id,
            `<strong>${App.esc(t.name)}</strong> <small class="text-secondary">(${App.esc(t.id)})</small>`,
            agentTools.includes(t.id),
        )).join('');

        // Category groups (folder groups under tools/), selectable wholesale
        // via the `<category>/*` wildcard — the analogue of mcp:<server>/*.
        const cats = new Map();
        visible.filter(t => t.category).forEach(t => {
            if (!cats.has(t.category)) cats.set(t.category, []);
            cats.get(t.category).push(t);
        });
        [...cats.keys()].sort().forEach(cat => {
            html += groupBlock(`cat:${cat}`, `${cat}/*`,
                `<i class="bi bi-folder2-open"></i> <strong>${App.esc(cat)}</strong>
                 <small class="text-secondary">${i18n('agents.catAllTools')}</small>`,
                cats.get(cat), '');
        });

        // Group the MCP tools by server, each with a wildcard "all tools" entry.
        // Every configured server gets a group, even with no tools discovered yet:
        // that is where its error state shows, and the wildcard can be granted
        // before the first connection (it is resolved server-side per turn).
        const servers = Object.keys(status).sort().map(sid => ({ sid, tools: [] }));
        mcp.forEach(t => {
            const sid = (t.mcp || {}).server;
            let group = servers.find(g => g.sid === sid);
            if (!group) servers.push(group = { sid, tools: [] });
            group.tools.push(t);
        });
        servers.forEach(group => {
            // The state belongs on the server, not on each tool: right after a
            // restart nothing is connected yet and the tools still work (the
            // first turn connects them), so only a real error is worth flagging.
            const state = (status[group.sid] || {}).state;
            const badge = state === 'error'
                ? `<span class="badge bg-danger ms-1" title="${App.escAttr((status[group.sid] || {}).last_error || '')}">${i18n('mcp.stateError')}</span>`
                : state === 'disabled'
                    ? `<span class="badge bg-secondary ms-1">${i18n('mcp.stateDisabled')}</span>` : '';
            html += groupBlock(`mcp:${group.sid}`, `mcp:${group.sid}/*`,
                `<i class="bi bi-plugin"></i> <strong>${App.esc(group.sid)}</strong>
                 <small class="text-secondary">${i18n('agents.mcpAllTools')}</small> ${badge}`,
                group.tools, i18n('agents.mcpNoTools'));
        });

        // Ids the agent references that no longer exist in any source. Built from
        // the UNFILTERED tool list and the full category set on purpose: a hidden
        // grant (`memory/*`, the memory tool ids, `call_agent`, `autonomy/*`, `messaging/*`)
        // still EXISTS, it is merely not offered here. Listing one as "no longer
        // available" would render it as a checked+disabled row that readForm()
        // then re-emits ALONGSIDE the derived grant — two grants for one tool,
        // and a scary UI. So `cats` (filtered, drives the rows) is deliberately
        // not reused here.
        const allCats = new Set(local.filter(t => t.category).map(t => t.category));
        const known = new Set([
            ...tools.map(t => t.id),
            ...[...allCats].map(c => `${c}/*`),
            ...servers.map(g => `mcp:${g.sid}/*`),
        ]);
        const orphans = (agentTools || []).filter(id => !known.has(id));
        if (orphans.length) {
            html += `<div class="mt-2 pt-2 border-top">
                <div class="form-text text-secondary">${i18n('agents.toolsMissing')}</div>
                ${orphans.map(id => row(id,
                    `<span class="text-secondary">${App.esc(id)}</span>`, true, '', '', 'disabled')).join('')}
            </div>`;
        }

        return html || `<div class="text-secondary">${i18n('agents.noTools')}</div>`;
    },

    async renderForm(agentId, sourceId = '') {
        // callable_agents defaults to [] (no delegation) for NEW agents only:
        // the user opts in explicitly. Existing agents keep their stored value.
        let agent = { id: '', name: '', description: '', model_id: '', system_prompt: '', date_in_prompt: false, time_in_prompt: false, timezone: '', tools: [], skills: [], lazy_tools: false, max_iterations: 10, max_tool_calls: 5, temperature: 0.7, enabled: true, callable: true, callable_agents: [], memory_enabled: false, memory_threshold: 4000, memory_share: 15, history_share: 35, sticky_tools_share: 10, live: false, schedule_others: false, autonomous: null };
        let isEdit = false;

        if (agentId) {
            try {
                agent = await App.api('GET', `/agents/${agentId}`);
                isEdit = true;
            } catch (e) {
                App.toast(i18n('agents.notFound'), 'danger');
                location.hash = '#/agents';
                return;
            }
        }

        // Eight independent GETs (three of them — the two connectors routes and
        // MCP status — can be slow): fetched together instead of paying the sum of
        // their latencies on every form open. Each degrades on its own.
        const [models, tools, agents, autoStatus, reachRes, mcpStatus, agentTasks,
               contactsRes, skillList] =
            await Promise.all([
                App.api('GET', '/models').catch(() => []),
                App.api('GET', '/tools').catch(() => []),
                App.api('GET', '/agents').catch(() => []),
                // Autonomy status, so "wake now" has something to report into.
                App.api('GET', '/autonomy/status').catch(() => ({})),
                // Who the agent reaches, owned by the connectors plugin. Asked for only
                // when the plugin is actually loaded: without it the route does
                // not exist, and calling it anyway would log a 404 in the console
                // on every form open of a perfectly healthy install. The probe is
                // cached per page load, so this costs no extra request.
                (async () => (await App.plugin('connectors'))?.loaded
                    ? App.api('GET', `/connectors/reach?agent_id=${encodeURIComponent(agentId || '')}`)
                        .catch(() => null)
                    : null)(),
                // Per-server state: a broken MCP server shows in the tool picker.
                App.api('GET', '/mcp/status').catch(() => ({})),
                // This agent's schedule, read-only here: WHEN it acts is the
                // Tasks page's business, but hiding it from the Autonomy tab
                // would leave "Live" looking like the whole story.
                agentId ? App.api('GET', `/tasks?agent_id=${encodeURIComponent(agentId)}`)
                    .catch(() => []) : [],
                // The address book, same plugin and same gate: it turns the chat-id
                // field from a number typed blind into a name the user recognizes.
                (async () => (await App.plugin('connectors'))?.loaded
                    ? App.api('GET', '/connectors/contacts').catch(() => null)
                    : null)(),
                // The skills an agent can pin (read-only list).
                App.api('GET', '/skills').catch(() => []),
            ]);
        // The plugin answers with a plain array; a failed fetch gives null, and
        // that IS the "not available" signal — no separate flag needed.
        const reach = Array.isArray(reachRes) ? reachRes : [];
        const connectorsAvailable = Array.isArray(reachRes);
        const contacts = Array.isArray(contactsRes) ? contactsRes : [];
        // Cache for the preview tree (opened from this form with unsaved values).
        this._allAgents = agents;
        this._allTools = tools;

        // Clone: seed every field from the source, then blank what must be
        // typed and force `live` off. A clone that inherited `live` would start
        // waking on its own to run the ORIGINAL's tasks — those stay with the
        // original, as do its long-term memory and autonomy state, all keyed by
        // agent id. The source comes from the /agents list already fetched
        // above, so cloning costs no extra round trip.
        let cloning = false;
        if (sourceId && !isEdit) {
            const src = agents.find(a => a.id === sourceId);
            if (src) {
                agent = { ...src, id: '', name: '', live: false };
                cloning = true;
            } else {
                App.toast(i18n('agents.notFound'), 'danger');
            }
        }

        const agentTools = agent.tools || [];
        const callableList = agent.callable_agents || ['*'];
        const callableAll = callableList.includes('*');
        const otherAgents = agents.filter(a => a.id !== agent.id);
        const auto = agent.autonomous || {};
        const hidden = this.hiddenToolSet();

        // Whether the STORED agent already held a memory grant. Turning the flag
        // on is a WIDENING for the ones that didn't (an agent can sit with
        // memory_enabled: true and no memory tool: it pays for compaction and
        // gets `## Memory` injected, but has no way to look anything up), and a
        // widening is worth saying out loud rather than discovering later.
        const memToolIds = tools.filter(t => t.category === 'memory').map(t => t.id);
        const memToolNames = memToolIds.join(', ');
        const hadMemTools = agentTools.some(t => t === 'memory/*' || memToolIds.includes(t));

        // Relocated groups: rendered in their own tab instead of the picker. A
        // stored group wildcard is expanded into per-tool state here, since the
        // members are independently meaningful (see RELOCATED_TOOLS).
        // Keyed by category, not a list: each group renders in the pane where
        // its meaning lives, so the markup asks for one by name.
        const relocated = Object.fromEntries(this.RELOCATED_TOOLS.map(r => [r.category, {
            ...r,
            tools: tools.filter(t => t.category === r.category),
            all: agentTools.includes(r.expand),
        }]));
        const isRelocatedOn = (group, id) => group.all || agentTools.includes(id);

        // An unset model_id and the "default" sentinel mean the same thing to the
        // executor, so they collapse onto one option. A model_id that matches
        // nothing is kept as its own selected option instead: the reference is
        // dangling, and silently rewriting it to "default" on the next save would
        // hide that (same reasoning as the preserved orphan tool rows).
        // Only chat models: the store also holds image generators and
        // embedders, and electing one here would fail on the agent's first
        // message with a 404 from a /v1/chat/completions that was never there.
        // An agent already pointing at one therefore falls into the
        // dangling-reference branch below, which is the honest outcome — it
        // keeps the id visible and flags it. `|| 'chat'` because a model
        // registered before the field existed has no kind, and it has always
        // been a chat model.
        const chatModels = models.filter(m => (m.kind || 'chat') === 'chat');
        const modelMissing = !!agent.model_id && agent.model_id !== 'default'
            && !chatModels.some(m => m.id === agent.model_id);
        const modelIsDefault = !agent.model_id || agent.model_id === 'default';

        // Delegation is the call_agent grant itself, read straight off the stored
        // tools. NOT inferred from callable_agents: that field defaults to ["*"]
        // server-side and GET returns the raw stored dict, so an agent file
        // omitting the key (manage_agents writes them that way) would look like
        // "delegates to everyone" and get the grant on its first save.
        const canDelegate = agentTools.includes('call_agent');

        // The working folder is a BLOCK server-side ({path, index_ocr}); the
        // form only edits the path, so index_ocr must be carried across a save
        // rather than reset to its default.
        const folderPath = agent.folder?.path || '';
        const folderExtra = { index_ocr: !!agent.folder?.index_ocr };

        const specs = this.numSpecs();
        const modelById = {};
        models.forEach(m => { modelById[m.id] = m; });
        // Everything a slider's sentence needs from OUTSIDE its own field, in one
        // visible place. Called on EVERY refresh, so nothing goes stale — hence a
        // function, not an object.
        // What the agent's model leaves to the messages with these tools
        // (POST /agents/context-preview): the shares are percentages of it.
        let ctxRoom = null;
        const rfCtx = () => ({
            temp: RangeField.read('f-temp') ?? 0.7,
            maxIter: RangeField.read('f-maxiter') ?? 10,
            // The other half of the pair the iteration sentence is about, plus
            // whether there is a tool budget at all to be shadowed. Derived
            // grants (memory, call_agent) are added on save and are not picked
            // here: an agent whose only tools are derived has no user-chosen
            // budget to reconcile.
            maxTools: RangeField.read('f-maxtools') ?? 5,
            toolCount: document.querySelectorAll('.tool-check:checked').length,
            maxWakes: RangeField.read('f-auto-maxwakes') ?? 12,
            maxErrors: RangeField.read('f-auto-maxerrors') ?? 5,
            memoryOn: document.getElementById('f-memory')?.checked ?? false,
            memShare: RangeField.read('f-memshare') ?? 15,
            histShare: RangeField.read('f-histshare') ?? 35,
            model: modelById[document.getElementById('f-model')?.value] || null,
            room: ctxRoom,
        });
        // Render-time context: the DOM does not exist yet, so read from the agent.
        // Only the end labels use it; wireAll() repaints everything right after.
        const rfCtx0 = { temp: agent.temperature ?? 0.7, model: modelById[agent.model_id] || null };

        const activeTab = (this._formTab.id === (agentId || '')) ? this._formTab.tab : 'general';
        this._formTab = { id: agentId || '', tab: activeTab };
        const tab = (key, icon, label) => `
            <li class="nav-item" role="presentation">
                <button class="nav-link${activeTab === key ? ' active' : ''}" id="tab-${key}" type="button" role="tab"
                        data-bs-toggle="tab" data-bs-target="#pane-${key}" aria-controls="pane-${key}"
                        aria-selected="${activeTab === key}">
                    <i class="bi ${icon}"></i> <span class="tab-label">${label}</span>
                    <span class="tab-state"></span>
                </button>
            </li>`;
        const pane = (key, body) => `
            <div class="tab-pane${activeTab === key ? ' show active' : ''}" id="pane-${key}"
                 role="tabpanel" aria-labelledby="tab-${key}" tabindex="0">${body}</div>`;

        App.container.innerHTML = `
            <div class="row">
                <div class="col-lg-8 mx-auto">
                    <!-- novalidate: a required control inside a hidden tab pane is not
                         focusable, so the browser would refuse the submit and tell the
                         user NOTHING. validateAcrossTabs() drives validation instead. -->
                    <form id="agent-form" novalidate>
                        <!-- Sticky: deep in a long pane (tools) the title scrolled
                             away and nothing said WHICH agent was being edited. -->
                        <div class="agent-form-head">
                        <h3 class="text-truncate">${isEdit
                            ? `${i18n('agents.editTitle')}: <span class="text-body-emphasis" title="${App.escAttr(agent.id)}">${App.esc(agent.name || agent.id)}</span>`
                            : (cloning ? i18n('agents.cloneTitle') : i18n('agents.newTitle'))}</h3>
                        <ul class="nav nav-tabs agent-tabs" id="agent-tabs" role="tablist">
                            ${tab('general', 'bi-info-circle', i18n('agents.tabGeneral'))}
                            ${tab('tools', 'bi-tools', i18n('agents.tools'))}
                            ${tab('memory', 'bi-journal-text', i18n('agents.memory'))}
                            ${tab('autonomy', 'bi-broadcast', i18n('agents.autonomy'))}
                            ${tab('advanced', 'bi-sliders', i18n('agents.tabAdvanced'))}
                        </ul>
                        </div>
                        ${cloning ? `<div class="alert alert-info py-2 small">
                            <i class="bi bi-copy"></i>
                            ${App.esc(i18n('agents.cloneHint', { source: sourceId }))}
                        </div>` : ''}
                        <!-- EVERY pane is rendered here, in one pass, ALWAYS. Bootstrap only
                             sets display:none on the inactive ones, and readForm() reaches
                             into all of them by id and by .tool-check:checked. Rendering a
                             pane lazily (on first shown.bs.tab) would silently truncate the
                             tools array, lose the autonomy knobs and throw in readForm().
                             Do not "optimize" this. -->
                        <div class="tab-content" id="agent-panes">
                            ${pane('general', `
                                <div class="mb-3">
                                    <label class="form-label" for="f-name">${i18n('common.name')}</label>
                                    <input type="text" class="form-control" id="f-name" value="${App.escAttr(agent.name)}" required>
                                </div>
                                <div class="mb-3">
                                    <label class="form-label" for="f-desc">${i18n('common.description')}</label>
                                    <input type="text" class="form-control" id="f-desc" value="${App.escAttr(agent.description || '')}">
                                </div>
                                <div class="mb-3">
                                    <label class="form-label" for="f-folder">${i18n('agents.folder')}</label>
                                    <div class="input-group">
                                        <input type="text" class="form-control" id="f-folder" value="${App.escAttr(folderPath)}"
                                               placeholder="${App.escAttr(i18n('agents.folderPlaceholder'))}">
                                        <button type="button" class="btn btn-outline-secondary" id="btn-folder-browse">
                                            <i class="bi bi-folder2-open"></i> ${i18n('settings.workspaceBrowse')}
                                        </button>
                                    </div>
                                    <div class="form-text">${i18n('agents.folderHint')}</div>
                                    <!-- The SAVED folder, checked by the server (folder_missing):
                                         shown until the path is edited, since a new path has not
                                         been checked yet. -->
                                    <div id="folder-missing-warn" class="form-text text-danger-emphasis ${agent.folder_missing ? '' : 'd-none'}">
                                        <i class="bi bi-exclamation-triangle"></i> ${i18n('agents.folderMissing')}
                                    </div>
                                </div>
                                <div class="mb-3">
                                    <label class="form-label" for="f-model">${i18n('agents.model')}</label>
                                    <!-- No empty "select a model" option: the executor treats an unset
                                         model_id and the "default" sentinel identically (both fall back
                                         to settings.default_model_id), so an empty choice was a second
                                         name for Default, not a state of its own. Hence no "required"
                                         either — there is nothing invalid left to pick. -->
                                    <select class="form-select" id="f-model">
                                        <option value="default" ${modelIsDefault ? 'selected' : ''}>${i18n('agents.defaultModel')}</option>
                                        ${chatModels.map(m => `<option value="${App.escAttr(m.id)}" ${m.id === agent.model_id ? 'selected' : ''}>${App.esc(m.name)} (${App.esc(m.provider)})</option>`).join('')}
                                        ${modelMissing ? `<option value="${App.escAttr(agent.model_id)}" selected>${App.esc(agent.model_id)} — ${i18n('agents.modelMissing')}</option>` : ''}
                                    </select>
                                    ${modelMissing ? `<div class="form-text text-warning-emphasis"><i class="bi bi-exclamation-triangle"></i> ${i18n('agents.modelMissingHint')}</div>` : ''}
                                </div>
                                <div class="mb-3">
                                    <label class="form-label" for="f-prompt">${i18n('agents.systemPrompt')}</label>
                                    <textarea class="form-control system-prompt-textarea" id="f-prompt" rows="8">${App.esc(agent.system_prompt)}</textarea>
                                </div>
                                <!-- Two switches and not one: see agents.dateInPromptHelp. The
                                     time rides on the date because a clock with no day is not an
                                     answer to "when is now", so it is nested and gated below. -->
                                <div class="mb-3">
                                    <div class="form-check form-switch mb-2">
                                        <input class="form-check-input" type="checkbox" id="f-date-in-prompt" ${agent.date_in_prompt ? 'checked' : ''}>
                                        <label class="form-check-label" for="f-date-in-prompt"><strong>${i18n('agents.dateInPrompt')}</strong></label>
                                        <div class="form-text">${i18n('agents.dateInPromptHelp')}</div>
                                    </div>
                                    <div class="form-check form-switch ms-4">
                                        <input class="form-check-input" type="checkbox" id="f-time-in-prompt" ${agent.time_in_prompt ? 'checked' : ''}>
                                        <label class="form-check-label" for="f-time-in-prompt">${i18n('agents.timeInPrompt')}</label>
                                        <div class="form-text">${i18n('agents.timeInPromptHelp')}</div>
                                    </div>
                                    <!-- The zone the date above is computed IN. Nested and gated
                                         with the clock because it is not a third feature: with the
                                         date switch off there is no date for it to qualify. -->
                                    <div class="ms-4 mt-2" id="f-timezone-row">
                                        <label class="form-label mb-1" for="f-timezone">${i18n('agents.timezone')}</label>
                                        <input class="form-control form-control-sm" id="f-timezone" list="tz-list"
                                               placeholder="${App.escAttr(i18n('agents.timezoneInherit'))}"
                                               value="${App.escAttr(agent.timezone || '')}">
                                        <datalist id="tz-list">${App.timezoneOptions()}</datalist>
                                        <div class="form-text">${i18n('agents.timezoneHelp')}</div>
                                    </div>
                                </div>`)}
                            ${pane('tools', `
                                <div class="mb-3">
                                    <label class="form-label">${i18n('agents.tools')}</label>
                                    <div class="form-check form-switch mb-2">
                                        <input class="form-check-input" type="checkbox" id="f-lazy-tools" ${agent.lazy_tools ? 'checked' : ''}>
                                        <label class="form-check-label" for="f-lazy-tools"><strong>${i18n('agents.lazyTools')}</strong></label>
                                        <div class="form-text">${i18n('agents.lazyToolsHelp')}</div>
                                    </div>
                                    <div class="mb-2">
                                        ${RangeField.render(specs['f-stickyshare'], agent.sticky_tools_share ?? 10)}
                                    </div>
                                    <div class="border rounded p-2" style="max-height:min(60vh,420px);overflow-y:auto">
                                        ${this.toolPicker(tools, agentTools, mcpStatus, hidden)}
                                    </div>
                                    <div class="form-text"><i class="bi bi-magic"></i> ${i18n('agents.toolsManagedElsewhere')}</div>
                                </div>
                                <div class="mb-3">
                                    <label class="form-label">${i18n('agents.skills')}</label>
                                    <div class="form-text mt-0 mb-2">${i18n('agents.skillsHelp')}</div>
                                    <div class="border rounded p-2">
                                        ${this.skillPicker(skillList, agent.skills || [])}
                                    </div>
                                </div>
                                ${this.relocatedBox(relocated.self_management, isRelocatedOn)}
                                <!-- notify_user's default recipient lives with the tool, not
                                     under Autonomy: a chat turn that names nobody uses it too. -->
                                ${this.relocatedBox(relocated.messaging, isRelocatedOn, `
                                        <div class="mt-2">
                                            <label class="form-label small mb-1" for="f-auto-to">${i18n('agents.autoTo')}</label>
                                            <!-- Stays free text on purpose. The suggestions are the
                                                 address book, and a group chat is not in it: its id
                                                 is negative and no contact can hold it. So the names
                                                 are offered, not imposed - an id must stay typeable. -->
                                            <input type="text" class="form-control form-control-sm" id="f-auto-to"
                                                   list="notify-to-options" autocomplete="off"
                                                   value="${App.escAttr(auto.notify_to || '')}">
                                            <datalist id="notify-to-options">
                                                ${contacts.map(c => `<option value="${App.escAttr(c.name || c.id)}"></option>`).join('')}
                                            </datalist>
                                        </div>
                                        <div class="form-text">${i18n('agents.autoNotifyHint')}
                                            <a href="#/connectors">${i18n('agents.autoBindingManage')}</a></div>
                                        ${connectorsAvailable ? '' : `
                                        <div class="form-text text-warning-emphasis">${i18n('agents.connectorsUnavailable')}</div>`}
                                        ${this.reachTable(reach, agentId)}
                                        <div id="notify-target-warn" class="form-text text-warning-emphasis d-none">
                                            <i class="bi bi-exclamation-triangle"></i> ${i18n('agents.liveNoTarget')}
                                        </div>`)}
                                <div class="mb-3">
                                    <label class="form-label">${i18n('agents.delegation')}</label>
                                    <div class="border rounded p-2">
                                        <div class="form-check form-switch">
                                            <input class="form-check-input" type="checkbox" id="f-delegate" ${canDelegate ? 'checked' : ''}>
                                            <label class="form-check-label" for="f-delegate"><strong>${i18n('agents.canDelegate')}</strong></label>
                                            <div class="form-text">${i18n('agents.canDelegateHelp')}</div>
                                        </div>
                                        <hr class="my-2">
                                        <div id="delegation-scope">
                                            <label class="form-label small mb-1">${i18n('agents.callableAgents')}</label>
                                            <div class="form-check">
                                                <input class="form-check-input" type="checkbox" id="f-callable-all" ${callableAll ? 'checked' : ''}>
                                                <label class="form-check-label" for="f-callable-all">${i18n('agents.callableAll')}</label>
                                            </div>
                                            <div id="callable-list" class="ms-3 mt-1" style="max-height:160px;overflow-y:auto">
                                                ${otherAgents.map(a => `
                                                    <div class="form-check">
                                                        <input class="form-check-input agent-check" type="checkbox" value="${App.escAttr(a.id)}" id="ca-${App.escAttr(a.id)}"
                                                            ${callableAll || callableList.includes(a.id) ? 'checked' : ''}>
                                                        <label class="form-check-label" for="ca-${App.escAttr(a.id)}">
                                                            <strong>${App.esc(a.name)}</strong> <small class="text-secondary">(${App.esc(a.id)})</small>
                                                        </label>
                                                    </div>
                                                `).join('')}
                                                ${otherAgents.length === 0 ? `<div class="text-secondary small">${i18n('agents.empty')}</div>` : ''}
                                            </div>
                                            <div class="form-text">${i18n('agents.delegateAutoOn')}</div>
                                        </div>
                                        <div id="delegate-warn" class="form-text text-warning-emphasis d-none">
                                            <i class="bi bi-exclamation-triangle"></i> ${i18n('agents.delegateNoTargets')}
                                        </div>
                                        <hr class="my-2">
                                        <div class="form-check">
                                            <input class="form-check-input" type="checkbox" id="f-callable" ${agent.callable !== false ? 'checked' : ''}>
                                            <label class="form-check-label" for="f-callable">${i18n('agents.callable')}</label>
                                            <div class="form-text">${i18n('agents.callableHelp')}</div>
                                        </div>
                                        <div class="form-text">${i18n('agents.callableHint')}</div>
                                    </div>
                                </div>`)}
                            ${pane('memory', `
                                <div class="form-check form-switch mb-2">
                                    <input class="form-check-input" type="checkbox" id="f-memory" ${agent.memory_enabled ? 'checked' : ''}>
                                    <label class="form-check-label" for="f-memory"><strong>${i18n('agents.memoryEnabled')}</strong></label>
                                    <div class="form-text">${i18n('agents.memoryHelp')}</div>
                                </div>
                                <div id="memory-note" class="mb-3"></div>
                                <div class="row">
                                    <div class="col-12 col-md-6">
                                        ${RangeField.render(specs['f-memthreshold'], agent.memory_threshold ?? 4000)}
                                    </div>
                                    <div class="col-12 col-md-6">
                                        ${RangeField.render(specs['f-memshare'], agent.memory_share ?? 15)}
                                    </div>
                                    <div class="col-12 col-md-6">
                                        ${RangeField.render(specs['f-histshare'], agent.history_share ?? 35)}
                                    </div>
                                </div>`)}
                            ${pane('autonomy', `
                                <div class="form-check form-switch mb-2">
                                    <input class="form-check-input" type="checkbox" id="f-live" ${agent.live ? 'checked' : ''}>
                                    <label class="form-check-label" for="f-live"><strong>${i18n('agents.live')}</strong></label>
                                    <div class="form-text">${i18n('agents.liveHelp')}</div>
                                </div>
                                ${isEdit ? `
                                <div class="border rounded p-2 mb-3">
                                    <div class="d-flex flex-wrap gap-2 align-items-center">
                                        <button type="button" class="btn btn-sm btn-outline-primary" id="btn-wake">
                                            <i class="bi bi-lightning-charge"></i> ${i18n('agents.wakeNow')}
                                        </button>
                                        <span class="small text-secondary" id="wake-status"></span>
                                    </div>
                                    <div class="form-text">${i18n('agents.wakeNowHint')}</div>
                                </div>` : ''}
                                ${this.taskBox(agentId, agentTasks)}
                                ${this.relocatedBox(relocated.autonomy, isRelocatedOn, `
                                        <div id="live-warn" class="form-text text-warning-emphasis d-none">
                                            <i class="bi bi-exclamation-triangle"></i> ${i18n('agents.liveNoNotify')}
                                        </div>
                                        <div id="live-budget-warn" class="form-text text-warning-emphasis d-none">
                                            <i class="bi bi-exclamation-triangle"></i> ${i18n('agents.liveSmallBudget', { n: LIVE_MIN_TOOL_CALLS })}
                                        </div>
                                        <hr class="my-2">
                                        <!-- Not a tool grant (no .tool-check): a permission over the two
                                             tools above, which is why it lives in this box and not in the
                                             picker. Off, they act on the agent itself and never mention
                                             another one. -->
                                        <div class="form-check">
                                            <input class="form-check-input" type="checkbox" id="f-schedule-others"
                                                   ${agent.schedule_others ? 'checked' : ''}>
                                            <label class="form-check-label" for="f-schedule-others">
                                                ${i18n('agents.scheduleOthers')}
                                            </label>
                                            <div class="form-text">${i18n('agents.scheduleOthersHelp')}</div>
                                        </div>
                                        <div id="schedule-others-warn" class="form-text text-warning-emphasis d-none">
                                            <i class="bi bi-exclamation-triangle"></i> ${i18n('agents.scheduleOthersNoTools')}
                                        </div>`)}
                                <h6 class="small text-secondary">${i18n('agents.autonomySettings')}</h6>
                                <div class="row g-3">
                                    ${this.autoGrid(auto, specs)}
                                </div>
                                `)}
                            ${pane('advanced', `
                                <!-- The id is derived from the name (App.autoId) and fixed once
                                     saved: a technical detail, so it lives here and not first
                                     thing on General. A slug that comes out empty (a name with
                                     no latin letters) is caught by validateAcrossTabs, which
                                     switches to this tab. -->
                                <div class="mb-3">
                                    <label class="form-label" for="f-id">${i18n('common.id')}</label>
                                    <!-- The hyphen MUST be escaped: browsers compile the pattern
                                         attribute with the RegExp "v" flag, where a trailing bare "-"
                                         in a character class is a syntax error. An uncompilable
                                         pattern is silently ignored (the id was unconstrained), and
                                         checkValidity() logs a SyntaxError on every submit. -->
                                    <input type="text" class="form-control" id="f-id" value="${App.escAttr(agent.id)}" ${isEdit ? 'readonly' : ''} required
                                           pattern="[a-z0-9_\\-]+" title="${i18n('agents.idHint')}">
                                    <div class="form-text">${i18n('agents.idAuto')}</div>
                                </div>
                                <div class="row g-3">
                                    <div class="col-12 col-lg-6">${RangeField.render(specs['f-maxiter'], agent.max_iterations ?? 10)}</div>
                                    <div class="col-12 col-lg-6">${RangeField.render(specs['f-maxtools'], agent.max_tool_calls ?? 5)}</div>
                                    <div class="col-12 col-lg-6">${RangeField.render(specs['f-temp'], agent.temperature ?? 0.7)}</div>
                                    <div class="col-12 col-lg-6">${RangeField.render(specs['f-resp-temp'], agent.response_temperature ?? null, rfCtx0)}</div>
                                </div>`)}
                        </div>
                        <div class="d-flex gap-2 mt-3">
                            <button type="submit" class="btn btn-primary">${isEdit ? i18n('common.save') : i18n('common.create')}</button>
                            <a href="#/agents" class="btn btn-secondary">${i18n('common.cancel')}</a>
                            <button type="button" class="btn btn-outline-info" id="btn-preview"><i class="bi bi-diagram-3"></i> ${i18n('agents.preview')}</button>
                            ${isEdit ? `<button type="button" class="btn btn-danger ms-auto" id="btn-delete">${i18n('common.delete')}</button>` : ''}
                        </div>
                    </form>
                </div>
            </div>
            ${this.previewModalMarkup()}`;

        if (!isEdit) App.autoId('f-name', 'f-id');
        this.wireLongHints(document.getElementById('agent-form'));

        // Sliders: listeners, cross-field dependencies and the first paint of every
        // value badge and explanation. No extra wiring is needed for f-memory or
        // f-model — they are listed in `deps` and wireAll attaches to them itself.
        RangeField.wireAll(specs, rfCtx);

        // The two budgets are ONE decision, and the form never leaves them
        // incoherent: a round usually carries one tool call, so more calls than
        // rounds means part of the budget can never be spent — the turn stops
        // at the smaller number and half the tool budget is decoration. The
        // API refuses that pair (routers/agents._check_budgets); this keeps the
        // form from ever offering it, by RAISING the rounds to match.
        //
        // Raising, not blocking: the tool budget is the number that says how
        // much work a turn may do, so a user who wants a cheaper turn lowers
        // that one and the rounds follow. Typing a lower round count with a
        // higher tool budget is the only edit that gets undone, and the
        // sentence under the field says why.
        const keepBudgetsCoherent = () => {
            const rounds = RangeField.read('f-maxiter');
            const calls = RangeField.read('f-maxtools');
            if (rounds === null || calls === null || rounds >= calls) return;
            // No tools, no tool calls: the rounds ARE the budget.
            if (!document.querySelectorAll('.tool-check:checked').length) return;
            const num = document.getElementById('f-maxiter');
            num.value = String(calls);
            num.dispatchEvent(new Event('input', { bubbles: true }));
        };
        ['f-maxiter', 'f-maxtools'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.addEventListener('change', keepBudgetsCoherent);
        });
        // Checking the last tool turns the rule on; unchecking it turns it off.
        const formEl = document.getElementById('agent-form');
        if (formEl) formEl.addEventListener('change', keepBudgetsCoherent);
        // And once on open: an agent stored incoherent by an older version must
        // not even be DISPLAYED that way, or the form asks the user to reason
        // about a pair the API will refuse the moment they touch it.
        keepBudgetsCoherent();

        const delegateEl = document.getElementById('f-delegate');
        const callableAllEl = document.getElementById('f-callable-all');
        const liveEl = document.getElementById('f-live');

        const folderValue = () => {
            const path = document.getElementById('f-folder').value.trim();
            return path ? { path, ...folderExtra } : null;
        };

        // Read the current (possibly unsaved) form values into an agent object.
        // Declared BEFORE the wiring below, because refreshState() calls it.
        const readForm = () => {
            // Everything the picker offers, from EVERY pane — the relocated
            // autonomy tools live in #pane-autonomy, which is why no pane may be
            // rendered lazily.
            const picked = [...document.querySelectorAll('.tool-check:checked')].map(c => c.value);
            const state = {
                memory_enabled: document.getElementById('f-memory').checked,
                delegate: delegateEl.checked,
                live: liveEl.checked,
            };
            return {
                id: document.getElementById('f-id').value.trim(),
                name: document.getElementById('f-name').value.trim(),
                description: document.getElementById('f-desc').value.trim(),
                model_id: document.getElementById('f-model').value,
                system_prompt: document.getElementById('f-prompt').value,
                // null when the path is blank, so an agent without a folder does
                // not carry an inert block around. index_ocr is preserved from the
                // stored value — the form does not render it (Stage 2 does).
                folder: folderValue(),
                // Derived grants come AFTER the picked ones so a hidden id can
                // never be contributed twice (it is not rendered, so it cannot be
                // picked — the Set is insurance, not the mechanism).
                tools: [...new Set([...picked, ...this.derivedGrants(state)])],
                skills: [...document.querySelectorAll('.skill-check:checked')].map(c => c.value),
                // WHEN the tools above are sent to the model, never WHICH ones it
                // holds: with it on the turn opens with a catalogue of activatable
                // categories and the schemas arrive on demand. Same grant either way.
                lazy_tools: document.getElementById('f-lazy-tools').checked,
                date_in_prompt: document.getElementById('f-date-in-prompt').checked,
                // Read straight from the DOM like its twin, which is why the date
                // gate UNCHECKS this box and does not merely disable it: a disabled
                // input still reports whatever it was last left at.
                time_in_prompt: document.getElementById('f-time-in-prompt').checked,
                // Empty = inherit the app setting, which is itself empty = the
                // machine. Sent trimmed and verbatim: the server rejects a name
                // it cannot resolve rather than quietly using the host zone.
                timezone: document.getElementById('f-timezone').value.trim(),
                // RangeField.read, not `parseInt(...) || dflt`: 0 is a legitimate
                // value here (temperature 0 = greedy decoding) and the old idiom
                // silently turned it into the default.
                max_iterations: RangeField.read('f-maxiter'),
                max_tool_calls: RangeField.read('f-maxtools'),
                temperature: RangeField.read('f-temp'),
                response_temperature: RangeField.read('f-resp-temp'),   // null = inherit
                enabled: true,
                callable: document.getElementById('f-callable').checked,
                callable_agents: callableAllEl.checked
                    ? ['*']
                    : [...document.querySelectorAll('.agent-check:checked')].map(c => c.value),
                memory_enabled: state.memory_enabled,
                memory_threshold: RangeField.read('f-memthreshold'),
                memory_share: RangeField.read('f-memshare'),
                history_share: RangeField.read('f-histshare'),
                sticky_tools_share: RangeField.read('f-stickyshare'),
                live: state.live,
                // Permission over manage_tasks / autonomy_control, not a grant:
                // the executor injects their agent_id parameter only when it is on.
                // Falls back to the STORED value, not to false: the box is rendered
                // inside the autonomy-tools block, so on an install without those
                // tools it does not exist — and defaulting to false there would
                // silently revoke the permission on the next save of any other field.
                schedule_others: document.getElementById('f-schedule-others')?.checked
                    ?? !!agent.schedule_others,
                // null = all defaults; the object is only stored when customized.
                autonomous: this.readAutoConfig(),
            };
        };

        // Everything that reflects form state is computed here, from the object
        // readForm() is about to send: the tab badges, the derived-grant note and
        // the two "this cannot work" warnings. One source of truth means the Tools
        // badge can never disagree with the tools actually saved.
        // Re-measured only when what it depends on changed: the model and the
        // tool schemas. A superseded answer is dropped.
        let roomKey = null;
        const refreshRoom = async (d) => {
            const key = d.model_id + '|' + [...d.tools].sort().join(',');
            if (key === roomKey) return;
            roomKey = key;
            let room = null;
            try {
                room = await App.api('POST', '/agents/context-preview',
                                     { model_id: d.model_id, tools: d.tools });
            } catch (e) { /* no number is better than a wrong one */ }
            if (key !== roomKey) return;
            ctxRoom = room;
            ['f-memthreshold', 'f-memshare', 'f-histshare', 'f-stickyshare']
                .forEach(id => RangeField.refresh(specs[id], rfCtx()));
        };

        const refreshState = () => {
            const d = readForm();
            refreshRoom(d);
            const widening = d.memory_enabled && !hadMemTools;

            const note = document.getElementById('memory-note');
            if (!d.memory_enabled) {
                note.className = 'mb-3 form-text text-secondary';
                note.textContent = i18n('agents.memoryToolsOff');
            } else if (widening) {
                note.className = 'mb-3 form-text text-warning-emphasis';
                note.innerHTML = `<i class="bi bi-exclamation-triangle"></i> `
                    + App.esc(i18n('agents.memoryToolsAdded', { tools: memToolNames }));
            } else {
                note.className = 'mb-3 form-text';
                note.innerHTML = `<i class="bi bi-magic"></i> `
                    + App.esc(i18n('agents.memoryToolsDerived', { tools: memToolNames }));
            }

            // Delegation granted with nothing reachable: every call_agent call is
            // refused server-side and the iterations are burned. Surfaced, not
            // silently mutated. Read from the switch, not from `d`: the payload
            // carries the resulting grant, not the control's state.
            const noTargets = delegateEl.checked && !callableAllEl.checked
                && document.querySelectorAll('.agent-check:checked').length === 0;
            document.getElementById('delegate-warn').classList.toggle('d-none', !noTargets);

            // A live agent's reply text goes nowhere (the wake prompt says so), so
            // live without notify_user is an agent that can never reach the user.
            const notify = document.getElementById('tool-notify_user');
            const liveWarn = document.getElementById('live-warn');
            if (liveWarn) liveWarn.classList.toggle('d-none', !(d.live && notify && !notify.checked));
            // The chat-sized default stops a scheduled job halfway, and nobody is
            // there to say "go on" (cerca-lavoro needed 45 calls a run).
            const budgetWarn = document.getElementById('live-budget-warn');
            if (budgetWarn) budgetWarn.classList.toggle('d-none',
                !(d.live && d.max_tool_calls < LIVE_MIN_TOOL_CALLS));

            // notify_user granted but nobody it could possibly reach. BOTH halves
            // are needed: with an address book a blank default is legitimate — the
            // model names a person and the server resolves it. It is only when the
            // book is empty too that every notification fails at runtime, and a
            // wake reports failure to a log nobody reads.
            const targetWarn = document.getElementById('notify-target-warn');
            if (targetWarn) {
                const blank = !(d.autonomous?.notify_to || '').trim() && !contacts.length;
                targetWarn.classList.toggle('d-none', !(d.live && notify?.checked && blank));
            }

            // Scheduling for others is a permission over the two tools above: with
            // neither of them granted it adds a parameter to nothing, so the box is
            // checked and the agent still cannot touch another schedule.
            const schedWarn = document.getElementById('schedule-others-warn');
            if (schedWarn) {
                const canSchedule = ['manage_tasks', 'autonomy_control']
                    .some(id => document.getElementById(`tool-${id}`)?.checked);
                schedWarn.classList.toggle('d-none', !(d.schedule_others && !canSchedule));
            }

            this.setTabIndicators(d, { memoryWidening: widening });
        };

        // One function owns the delegation block's enabled state: the master
        // switch IS the call_agent grant, and inside it "All agents (*)"
        // supersedes the per-agent list.
        //
        // The per-agent checkboxes are deliberately NOT disabled when delegation
        // is off — clicking one is how you turn delegation on. They are only
        // dimmed; at 0.6 opacity they still take clicks.
        const syncDelegation = () => {
            const all = callableAllEl.checked;
            document.querySelectorAll('.agent-check').forEach(c => { c.disabled = all; });
            document.getElementById('callable-list').style.opacity = all ? '0.5' : '1';
            document.getElementById('delegation-scope').style.opacity = delegateEl.checked ? '1' : '0.6';
            refreshState();
        };
        delegateEl.onchange = syncDelegation;
        callableAllEl.onchange = syncDelegation;

        // Picking a target implies delegation, closing the inverse footgun (a
        // non-empty allowlist the agent has no tool to use — silently impossible
        // today). ONLY on a real user change: `f-callable-all` can arrive
        // pre-checked from an agent file that simply omits callable_agents, and
        // inferring a capability from a materialized default is exactly the trap
        // this design avoids.
        const implyDelegate = () => {
            if (!delegateEl.checked) { delegateEl.checked = true; }
            syncDelegation();
        };
        callableAllEl.addEventListener('change', (e) => { if (e.target.checked) implyDelegate(); });
        document.querySelectorAll('.agent-check').forEach(c => {
            c.addEventListener('change', () => { if (c.checked) implyDelegate(); });
        });

        // First time Live is switched on, hand the agent the two tools it needs to
        // be useful unattended: notify_user is its ONLY way out, and manage_tasks
        // lets it carry work forward. autonomy_control is NOT auto-granted — it
        // lets the agent flip its own live flag, a deliberate choice, and it is
        // just as useful with Live off.
        liveEl.onchange = () => {
            if (liveEl.checked) {
                ['notify_user', 'manage_tasks'].forEach(id => {
                    const el = document.getElementById(`tool-${id}`);
                    if (el && !el.disabled) el.checked = true;
                });
            }
            refreshState();
        };

        // Force a wake now — the main way to test an autonomous agent without
        // waiting for its next scheduled task. Works even when Live is off, which is why it
        // is not hidden behind the switch: it is how you try an agent BEFORE
        // committing to letting it run by itself.
        if (isEdit) {
            const wakeBtn = document.getElementById('btn-wake');
            const wakeOut = document.getElementById('wake-status');
            const showStatus = (st) => {
                if (!st) { wakeOut.textContent = ''; return; }
                const bits = [this.stateLabel(st.state), ...this.wakeSummary(st)];
                wakeOut.textContent = bits.filter(Boolean).join(' · ');
            };
            showStatus(autoStatus[agentId]);
            wakeBtn.onclick = async () => {
                wakeBtn.disabled = true;
                // The scheduler runs the turn in the background and answers at
                // once, so this reports "started", not "finished" — the status
                // line below is where the outcome shows up.
                try {
                    await App.api('POST', `/autonomy/${agentId}/wake`);
                    App.toast(i18n('agents.wakeTriggered'));
                    wakeOut.textContent = i18n('agents.wakeRunning');
                } catch (err) {
                    App.toast(err.message, 'danger');
                    wakeBtn.disabled = false;
                    return;
                }
                // Poll until the wake lands, then show what it did.
                const started = Date.now();
                const tick = async () => {
                    let st = null;
                    try { st = (await App.api('GET', '/autonomy/status'))[agentId]; } catch (e) { /* keep polling */ }
                    if (st && st.state !== 'running') { showStatus(st); wakeBtn.disabled = false; return; }
                    if (Date.now() - started > 15 * 60 * 1000) { wakeBtn.disabled = false; return; }
                    setTimeout(tick, 3000);
                };
                setTimeout(tick, 2000);
            };
        }

        // A group's "all tools" entry (tool category or MCP server) supersedes
        // its individual tools: uncheck them as well as disabling them, since
        // readForm() reads checked inputs regardless of the disabled state
        // (both grants would be sent).
        document.querySelectorAll('[data-group-all]').forEach(master => {
            const group = document.querySelector(`[data-group-box="${CSS.escape(master.dataset.groupAll)}"]`);
            const sync = () => {
                group.querySelectorAll('.group-tool').forEach(c => {
                    if (master.checked) c.checked = false;
                    c.disabled = master.checked;
                });
                group.style.opacity = master.checked ? '0.5' : '1';
                refreshState();
            };
            master.onchange = sync;
            sync();
        });

        // The clock is meaningless without the day, and a disabled checkbox still
        // reports its last state to readForm() — so uncheck as well as disable.
        const dateEl = document.getElementById('f-date-in-prompt');
        const timeEl = document.getElementById('f-time-in-prompt');
        const tzRow = document.getElementById('f-timezone-row');
        const syncTime = () => {
            if (!dateEl.checked) timeEl.checked = false;
            timeEl.disabled = !dateEl.checked;
            timeEl.closest('.form-check').style.opacity = dateEl.checked ? '1' : '0.5';
            // The zone is NOT cleared with the switch, only greyed: it is a
            // preference worth keeping across an off/on, and with no date in the
            // prompt it is inert anyway.
            document.getElementById('f-timezone').disabled = !dateEl.checked;
            tzRow.style.opacity = dateEl.checked ? '1' : '0.5';
        };
        dateEl.addEventListener('change', syncTime);
        syncTime();

        // `change` bubbles, so this fires AFTER each control's own handler (the
        // group-all sync has already run). Programmatic `.checked = x` does NOT
        // fire it, which is why the handlers above call refreshState() themselves
        // and why it recomputes from the DOM instead of tracking deltas.
        document.getElementById('agent-form').addEventListener('change', refreshState);
        // The only text field driving an indicator. `change` alone would leave the
        // General dot stale until the field loses focus.
        document.getElementById('f-folder').addEventListener('input', (e) => {
            document.getElementById('folder-missing-warn').classList.toggle(
                'd-none', !agent.folder_missing || e.target.value.trim() !== folderPath);
            refreshState();
        });
        App.wireFolderPicker('btn-folder-browse', 'f-folder');

        // Remember the tab so reopening the SAME agent lands where you left off,
        // and keep the active trigger on screen on a narrow, scrolling strip.
        document.getElementById('agent-tabs').addEventListener('shown.bs.tab', (e) => {
            this._formTab = { id: agentId || '', tab: e.target.dataset.bsTarget.replace('#pane-', '') };
            e.target.scrollIntoView({ inline: 'nearest', block: 'nearest' });
        });

        syncDelegation();
        document.querySelector('#agent-tabs .nav-link.active')
            ?.scrollIntoView({ inline: 'nearest', block: 'nearest' });

        document.getElementById('btn-preview').onclick = () => {
            const draft = readForm();
            draft.id = draft.id || i18n('agents.previewNewId');
            draft.name = draft.name || draft.id;
            this.openPreview(draft);
        };

        document.getElementById('agent-form').onsubmit = async (e) => {
            e.preventDefault();
            // The form is `novalidate`: an invalid control on a hidden tab would
            // otherwise block the submit with no visible feedback at all.
            if (!this.validateAcrossTabs(e.currentTarget)) return;
            const data = readForm();
            try {
                if (isEdit) {
                    await App.api('PUT', `/agents/${agentId}`, data);
                } else {
                    await App.api('POST', '/agents', data);
                }
                App.toast(i18n('agents.saved'));
                location.hash = '#/agents';
            } catch (err) {
                App.toast(err.message, 'danger');
            }
        };

        if (isEdit) {
            document.getElementById('btn-delete').onclick = async () => {
                if (!confirm(i18n('agents.confirmDelete'))) return;
                try {
                    await App.api('DELETE', `/agents/${agentId}`);
                    App.toast(i18n('agents.deleted'));
                    location.hash = '#/agents';
                } catch (err) {
                    App.toast(err.message, 'danger');
                }
            };
        }
    },

    // ---- Agent preview (delegation + tools tree) --------------------------
    MAX_PREVIEW_DEPTH: 5,

    previewModalMarkup() {
        return `
            <div class="modal fade" id="agent-preview-modal" tabindex="-1" aria-hidden="true">
                <div class="modal-dialog modal-dialog-scrollable modal-lg">
                    <div class="modal-content">
                        <div class="modal-header">
                            <h5 class="modal-title"><i class="bi bi-diagram-3"></i> <span id="agent-preview-title"></span></h5>
                            <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
                        </div>
                        <div class="modal-body"><div id="agent-preview-body" class="agent-tree"></div></div>
                    </div>
                </div>
            </div>`;
    },

    // Load agents+tools if a caller (e.g. list card) opens the preview before
    // the form/list has cached them.
    async ensurePreviewData() {
        const jobs = [];
        if (!this._allTools) jobs.push(App.api('GET', '/tools').then(t => this._allTools = t).catch(() => this._allTools = []));
        if (!this._allAgents) jobs.push(App.api('GET', '/agents').then(a => this._allAgents = a).catch(() => this._allAgents = []));
        if (jobs.length) await Promise.all(jobs);
    },

    async openPreviewById(agentId) {
        await this.ensurePreviewData();
        const agent = (this._allAgents || []).find(a => a.id === agentId);
        if (!agent) { App.toast(i18n('agents.notFound'), 'danger'); return; }
        this.openPreview(agent);
    },

    openPreview(agent) {
        const el = document.getElementById('agent-preview-modal');
        if (!el) return;
        const agentsById = {};
        (this._allAgents || []).forEach(a => { agentsById[a.id] = a; });
        agentsById[agent.id] = agent;  // reflect the (possibly unsaved) root
        const toolsById = {};
        (this._allTools || []).forEach(t => { toolsById[t.id] = t; });

        const contents = this.renderAgentContents(agent, { agentsById, toolsById, path: new Set([agent.id]), depth: 0 });
        const modelBadge = agent.model_id ? `<span class="badge bg-secondary">${App.esc(agent.model_id)}</span>` : '';
        document.getElementById('agent-preview-title').textContent = i18n('agents.previewTitle', { name: agent.name || agent.id });
        document.getElementById('agent-preview-body').innerHTML =
            `<div class="agent-node"><div class="agent-node-head"><i class="bi bi-robot"></i> <strong>${App.esc(agent.name || agent.id)}</strong> ${modelBadge}</div>${contents}</div>`;
        bootstrap.Modal.getOrCreateInstance(el).show();
    },

    // Recursively render an agent's tools + the sub-agents it may delegate to.
    // Mirrors the backend AgentExecutor._agent_can_call gate exactly.
    renderAgentContents(agent, ctx) {
        const { agentsById, toolsById, path, depth } = ctx;
        const toolIds = agent.tools || [];
        const hasCall = toolIds.includes('call_agent');

        const toolItems = toolIds.map(tid => {
            const wildcard = /^mcp:([a-z0-9][a-z0-9_-]*)\/\*$/.exec(tid);
            if (wildcard) {
                return `<li><i class="bi bi-plugin"></i> <strong>${App.esc(wildcard[1])}</strong>
                        <small class="text-secondary">${i18n('agents.mcpAllTools')}</small></li>`;
            }
            const catw = /^([A-Za-z0-9][A-Za-z0-9._-]*)\/\*$/.exec(tid);
            if (catw) {
                return `<li><i class="bi bi-folder2-open"></i> <strong>${App.esc(catw[1])}</strong>
                        <small class="text-secondary">${i18n('agents.catAllTools')}</small></li>`;
            }
            const t = toolsById[tid];
            const label = t ? App.esc(t.name) : App.esc(tid);
            const icon = tid === 'call_agent' ? 'bi-diagram-3'
                : (t && t.source === 'mcp') ? 'bi-plugin' : 'bi-gear-wide-connected';
            return `<li><i class="bi ${icon}"></i> ${label} <small class="text-secondary">(${App.esc(tid)})</small></li>`;
        }).join('');

        let childItems = '';
        if (hasCall) {
            if (depth >= this.MAX_PREVIEW_DEPTH) {
                childItems = `<li class="text-secondary"><i class="bi bi-info-circle"></i> ${i18n('agents.previewDepth')}</li>`;
            } else {
                const allow = agent.callable_agents || ['*'];
                const targets = Object.values(agentsById).filter(t =>
                    t.id !== agent.id &&
                    t.enabled !== false &&
                    t.callable !== false &&
                    (allow.includes('*') || allow.includes(t.id))
                );
                if (targets.length === 0) {
                    childItems = `<li class="text-secondary"><i class="bi bi-slash-circle"></i> ${i18n('agents.previewNoDelegate')}</li>`;
                } else {
                    childItems = targets.map(t => {
                        const head = `<i class="bi bi-robot"></i> ${App.esc(t.name)} <small class="text-secondary">(${App.esc(t.id)})</small>`;
                        if (path.has(t.id)) {
                            return `<li>${head} <span class="badge bg-secondary">${i18n('agents.previewCycle')}</span></li>`;
                        }
                        const inner = this.renderAgentContents(t, { agentsById, toolsById, path: new Set([...path, t.id]), depth: depth + 1 });
                        return `<li><details><summary>${head}</summary>${inner}</details></li>`;
                    }).join('');
                }
            }
        }

        return `<ul>${toolItems || `<li class="text-secondary">${i18n('agents.noTools')}</li>`}${childItems}</ul>`;
    },
};
