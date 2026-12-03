const SettingsPage = {
    /** The page is five TABS routed as #/settings/<tab>, all in the DOM at
     * once behind one form. Tabs and not collapsibles: the page had grown to
     * nine sections under one scrollbar, and the questions they answer are
     * unrelated ("which theme" next to "which embedder" next to "is Ollama
     * up"). A tab reached by URL is also a tab you can send someone to.
     * Everything stays rendered so a single Save reads every field, and the
     * pollers (index status, PWA state) keep their element ids.
     */
    TABS: ['general', 'models', 'advanced', 'access', 'server'],

    async render(params = []) {
        const tab = this.TABS.includes(params[0]) ? params[0] : 'general';

        let settings = {};
        try { settings = await App.api('GET', '/system/settings'); } catch (e) { /* empty */ }

        let models = [];
        try { models = await App.api('GET', '/models'); } catch (e) { /* empty */ }
        // Each select lists exactly the KIND it is for. `|| 'chat'` because a
        // config written before the field existed has no kind, and it has
        // always been a chat model.
        const kindOf = (m) => m.kind || 'chat';
        const isLocal = (m) => m.provider === 'ollama' || m.provider === 'llamacpp';
        const chatModels = models.filter(m => kindOf(m) === 'chat');
        const imageModels = models.filter(m => kindOf(m) === 'image');
        // Only a LOCAL model can embed — see the select below for why.
        const embedModels = models.filter(m => kindOf(m) === 'embedding' && isLocal(m));
        // An embedder registered as "chat" before the Embedding kind existed
        // still works (the read side never refused it) — but it is listed only
        // while it is the one in use, with a nudge to re-register it. Dropping
        // it from the select would silently save "" over a working choice.
        const legacyEmbed = settings.embedding_model_id
            && settings.embedding_model_id !== 'local'
            && !embedModels.some(m => m.id === settings.embedding_model_id)
            ? models.find(m => m.id === settings.embedding_model_id && isLocal(m))
            : null;
        // Whether the in-process embedder can be offered at all. Asked here
        // rather than in renderIndexStatus because the answer decides whether
        // an <option> exists: offering one that can only answer 400 is the
        // inert-button anti-pattern the PWA box already avoids.
        let idx = null;
        try { idx = await App.api('GET', '/index/status'); } catch (e) { /* no service */ }
        const localEmbed = !!(idx && idx.local_available);

        const opt = (m, selected) =>
            `<option value="${App.escAttr(m.id)}" ${m.id === selected ? 'selected' : ''}>${App.esc(m.name)} (${App.esc(m.provider)})</option>`;
        const ctxPct = Math.round((settings.context_compact_at ?? 0.9) * 100);
        const color = settings.instance_color || '';
        // The placeholder (default path) and the pin come from /system/info,
        // which App.loadInstance fetches at boot.
        await App.instancePromise;
        const wsPinned = !!(App.instance && App.instance.workspace_pinned);

        const tabBtn = (key, icon, label) => `
            <li class="nav-item" role="presentation">
                <button class="nav-link ${tab === key ? 'active' : ''}" type="button" role="tab"
                        data-bs-toggle="tab" data-bs-target="#pane-${key}" data-tab="${key}">
                    <i class="bi ${icon}"></i> <span class="d-none d-sm-inline">${label}</span>
                </button>
            </li>`;
        const pane = (key, body) =>
            `<div class="tab-pane fade ${tab === key ? 'show active' : ''}" id="pane-${key}" role="tabpanel">${body}</div>`;
        const saveBtn = `<button type="submit" class="btn btn-primary">${i18n('settings.save')}</button>`;

        App.container.innerHTML = `
            <div class="row">
                <div class="col-lg-8 mx-auto">
                    <h3><i class="bi bi-gear"></i> ${i18n('settings.title')}</h3>

                    <ul class="nav nav-tabs mt-3 mb-3" id="settings-tabs" role="tablist">
                        ${tabBtn('general', 'bi-sliders', i18n('settings.tabGeneral'))}
                        ${tabBtn('models', 'bi-box', i18n('settings.tabModels'))}
                        ${tabBtn('advanced', 'bi-wrench-adjustable', i18n('settings.tabAdvanced'))}
                        ${tabBtn('access', 'bi-key', i18n('settings.tabAccess'))}
                        ${tabBtn('server', 'bi-hdd-network', i18n('settings.tabServer'))}
                    </ul>

                    <!-- One form around every pane: the panes are all in the
                         DOM, so a Save from any of them sends the whole thing.
                         Every button drawn by the helper boxes is type=button. -->
                    <form id="settings-form">
                    <div class="tab-content">

                    ${pane('general', `
                        <!-- Appearance: client-side preferences (apply immediately,
                             stored in localStorage — not part of the server form). -->
                        <h5>${i18n('settings.appearance')}</h5>
                        <div class="row g-3 mb-4">
                            <div class="col-sm-6">
                                <label class="form-label"><i class="bi bi-translate"></i> ${i18n('settings.language')}</label>
                                <select class="form-select" id="f-language">
                                    <option value="en" ${I18n.locale === 'en' ? 'selected' : ''}>English</option>
                                    <option value="it" ${I18n.locale === 'it' ? 'selected' : ''}>Italiano</option>
                                </select>
                            </div>
                            <div class="col-sm-6">
                                <label class="form-label"><i class="bi bi-circle-half"></i> ${i18n('settings.theme')}</label>
                                <select class="form-select" id="f-theme">
                                    <option value="auto" ${ThemeManager.getPreference() === 'auto' ? 'selected' : ''}>${i18n('settings.themeAuto')}</option>
                                    <option value="light" ${ThemeManager.getPreference() === 'light' ? 'selected' : ''}>${i18n('settings.themeLight')}</option>
                                    <option value="dark" ${ThemeManager.getPreference() === 'dark' ? 'selected' : ''}>${i18n('settings.themeDark')}</option>
                                </select>
                            </div>
                        </div>

                        <!-- Install the UI as an app. Client-side only: nothing
                             here touches the server's settings. -->
                        <h5>${i18n('settings.install')}</h5>
                        <div id="install-box" class="mb-3"></div>
                    `)}

                    ${pane('models', `
                        <div class="mb-3">
                            <label class="form-label">${i18n('settings.defaultModel')}</label>
                            <select class="form-select" id="f-default-model">
                                <option value="">${i18n('settings.noDefaultModel')}</option>
                                ${chatModels.map(m => opt(m, settings.default_model_id)).join('')}
                            </select>
                            <small class="text-secondary">${i18n('settings.defaultModelHint')}</small>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">${i18n('settings.embeddingModel')}</label>
                            <!-- Kind = embedding AND local, and this filter is NOT
                                 the enforcement: indexing sends the CONTENTS of
                                 every document to this endpoint, so
                                 app/engine/embedding.py refuses a remote one
                                 whatever is stored. Listing remote models here
                                 would only offer a 400. -->
                            <select class="form-select" id="f-embedding-model">
                                <option value="">${i18n('settings.noEmbeddingModel')}</option>
                                <!-- The in-process backend goes FIRST: it needs
                                     no server, no pulled model and no registered
                                     config, so it is the one most people want.
                                     Listed only when fastembed is importable. -->
                                ${localEmbed ? `<option value="local" ${settings.embedding_model_id === 'local' ? 'selected' : ''}>${App.esc(i18n('settings.embeddingLocal'))}</option>` : ''}
                                ${embedModels.map(m => opt(m, settings.embedding_model_id)).join('')}
                                ${legacyEmbed ? `<option value="${App.escAttr(legacyEmbed.id)}" selected>${App.esc(legacyEmbed.name)} (${App.esc(legacyEmbed.provider)}) — ${App.esc(i18n('settings.embeddingLegacyOption'))}</option>` : ''}
                            </select>
                            <small class="text-secondary">${i18n('settings.embeddingModelHint')}</small>
                            <div id="index-rebuild-warn" class="form-text text-warning-emphasis d-none">
                                <i class="bi bi-exclamation-triangle"></i> ${i18n('settings.embeddingModelChanged')}
                            </div>
                            ${legacyEmbed ? `<div class="form-text text-warning-emphasis">
                                <i class="bi bi-exclamation-triangle"></i> ${i18n('settings.embeddingLegacyHint')}
                            </div>` : ''}
                            ${localEmbed ? '' : `<div class="form-text">
                                <i class="bi bi-info-circle"></i> ${i18n('settings.embeddingLocalHint')}
                                <code>server/.venv/bin/pip install fastembed</code>
                            </div>`}
                            ${embedModels.length ? '' : `<div class="form-text">
                                <i class="bi bi-info-circle"></i> ${i18n('settings.noEmbeddingModelHint')}
                                <code>ollama pull embeddinggemma:300m</code>
                            </div>`}
                            <div id="index-status" class="mt-2"></div>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">${i18n('settings.imageModel')}</label>
                            <!-- Unlike the embedder above, a REMOTE one is
                                 allowed: what leaves the machine is a sentence
                                 the user wrote to be turned into a picture, not
                                 their documents. So this lists every kind=image
                                 model, wherever it lives. -->
                            <select class="form-select" id="f-image-model">
                                <option value="">${i18n('settings.noImageModel')}</option>
                                ${imageModels.map(m => opt(m, settings.image_model_id)).join('')}
                            </select>
                            <small class="text-secondary">${i18n('settings.imageModelHint')}</small>
                            ${imageModels.length ? '' : `<div class="form-text">
                                <i class="bi bi-info-circle"></i> ${i18n('settings.noImageModelHint')}
                            </div>`}
                        </div>
                        <h5 class="mt-4">${i18n('settings.backends')}</h5>
                        <div class="row g-3 mb-3">
                            <div class="col-sm-6">
                                <label class="form-label">${i18n('settings.ollamaUrl')}</label>
                                <input type="text" class="form-control" id="f-ollama-url" value="${App.escAttr(settings.ollama_base_url || 'http://localhost:11434')}">
                            </div>
                            <div class="col-sm-6">
                                <label class="form-label">${i18n('settings.llamacppUrl')}</label>
                                <input type="text" class="form-control" id="f-llamacpp-url" value="${App.escAttr(settings.llamacpp_base_url || 'http://localhost:8080')}">
                            </div>
                        </div>
                        ${saveBtn}
                    `)}

                    ${pane('advanced', `
                        <!-- Which server this UI talks to — a BROWSER preference
                             like language and theme, because the UI is static HTML that
                             may be hosted anywhere (Apache, nginx) away from the
                             API. Empty = same origin, i.e. the classic setup. In
                             Advanced: only someone hosting the UI elsewhere needs it. -->
                        <h5>${i18n('settings.connection')}</h5>
                        <div class="mb-4">
                            <label class="form-label"><i class="bi bi-hdd-network"></i> ${i18n('settings.serverBase')}</label>
                            <div class="input-group">
                                <input type="text" class="form-control" id="f-server-base"
                                       value="${App.escAttr(App.serverBase)}"
                                       placeholder="${i18n('settings.serverBasePlaceholder')}">
                                <button type="button" class="btn btn-outline-primary" id="btn-server-base">${i18n('settings.serverBaseApply')}</button>
                            </div>
                            <small class="text-secondary">${i18n('settings.serverBaseHint')}</small>
                        </div>

                        <div class="mb-3">
                            <label class="form-label" for="f-ctx-compact">${i18n('settings.contextCompact')}</label>
                            <div class="d-flex align-items-center gap-2">
                                <input type="range" class="form-range" id="f-ctx-compact"
                                       min="50" max="95" step="5" style="max-width:14rem"
                                       value="${ctxPct}">
                                <span class="text-secondary small" id="f-ctx-compact-val">${ctxPct}%</span>
                            </div>
                            <div class="form-text">${i18n('settings.contextCompactHint')}</div>
                        </div>
                        <div class="mb-3 form-check form-switch">
                            <input class="form-check-input" type="checkbox" id="f-debug"
                                   ${settings.debug ? 'checked' : ''}>
                            <label class="form-check-label" for="f-debug">${i18n('settings.debug')}</label>
                            <div class="form-text">${i18n('settings.debugHint')}</div>
                            <div id="debug-box" class="mt-2"></div>
                        </div>
                        <div class="mb-3 form-check form-switch">
                            <input class="form-check-input" type="checkbox" id="f-ai-marking"
                                   ${settings.ai_marking ? 'checked' : ''}>
                            <label class="form-check-label" for="f-ai-marking">${i18n('settings.aiMarking')}</label>
                            <div class="form-text">${App.esc(i18n('settings.aiMarkingHint'))}</div>
                        </div>
                        ${saveBtn}
                    `)}

                    ${pane('access', `
                        <!-- API key: a SERVER setting, but with its own box because
                             saving it also has to update this browser's stored copy
                             (the next request would 401 otherwise). -->
                        <h5>${i18n('settings.apiKey')}</h5>
                        <div id="api-key-box" class="mb-3">
                            <div class="spinner-border spinner-border-sm"></div>
                        </div>
                    `)}

                    ${pane('server', `
                        <!-- Instance identity: a name and a color this server
                             shows in the navbar, the tab title and the installed
                             app, so two MyAgent servers can be told apart without
                             reading the URL. Server-side, so every browser and
                             every installed copy of the UI shows the same thing. -->
                        <h5>${i18n('settings.identity')}</h5>
                        <div class="row g-3 mb-2">
                            <div class="col-sm-7">
                                <label class="form-label" for="f-instance-name">${i18n('settings.instanceName')}</label>
                                <input type="text" class="form-control" id="f-instance-name" maxlength="40"
                                       value="${App.escAttr(settings.instance_name || '')}"
                                       placeholder="${App.escAttr(App.instance && App.instance.hostname || i18n('settings.instanceNamePlaceholder'))}">
                            </div>
                            <div class="col-sm-5">
                                <label class="form-label" for="f-instance-color">${i18n('settings.instanceColor')}</label>
                                <div class="d-flex align-items-center gap-2">
                                    <input type="color" class="form-control form-control-color" id="f-instance-color"
                                           value="${App.escAttr(color || '#0d6efd')}" ${color ? '' : 'disabled'}>
                                    <div class="form-check mb-0">
                                        <input class="form-check-input" type="checkbox" id="f-instance-color-on" ${color ? 'checked' : ''}>
                                        <label class="form-check-label" for="f-instance-color-on">${i18n('settings.instanceColorOn')}</label>
                                    </div>
                                </div>
                            </div>
                        </div>
                        <div class="form-text mb-3">${i18n('settings.identityHint')}</div>

                        <!-- The working zone of this install. Not a display
                             preference: it is the clock the agents that state
                             the date in their prompt are told to reason in, so
                             it lives on the SERVER and not in the browser. A
                             server's host zone is an accident of the image it
                             was built from — UTC on most of them — while the
                             people it answers are somewhere in particular. -->
                        <h5>${i18n('settings.timezone')}</h5>
                        <div class="row g-3 mb-2">
                            <div class="col-sm-7">
                                <input type="text" class="form-control" id="f-timezone" list="tz-list"
                                       value="${App.escAttr(settings.timezone || '')}"
                                       placeholder="${App.escAttr((App.instance && App.instance.timezone_name) || i18n('settings.timezonePlaceholder'))}">
                                <datalist id="tz-list">${App.timezoneOptions()}</datalist>
                            </div>
                        </div>
                        <div class="form-text mb-3">${i18n('settings.timezoneHint')}</div>

                        <!-- Where the agents' relative paths land (file_write,
                             shell_exec, attachments, delivered files). Pinned by
                             MYAGENT_WORKSPACE = read-only, like the API key. -->
                        <h5>${i18n('settings.workspace')}</h5>
                        <div class="input-group mb-2">
                            <input type="text" class="form-control" id="f-workspace"
                                   value="${App.escAttr(wsPinned ? (App.instance.workspace_dir || '') : (settings.workspace_dir || ''))}"
                                   placeholder="${App.escAttr((App.instance && App.instance.workspace_default) || '')}"
                                   ${wsPinned ? 'readonly' : ''}>
                            <button type="button" class="btn btn-outline-secondary" id="btn-workspace-browse" ${wsPinned ? 'disabled' : ''}>
                                <i class="bi bi-folder2-open"></i> ${i18n('settings.workspaceBrowse')}
                            </button>
                        </div>
                        <div class="form-text mb-3">${i18n(wsPinned ? 'settings.workspacePinned' : 'settings.workspaceHint')}</div>
                        ${saveBtn}

                        <hr class="my-4">

                        <!-- Server identity: which account the process runs as
                             and which directories it really uses. Read-only. -->
                        <h5>${i18n('settings.server')}</h5>
                        <div id="server-info" class="mb-3">
                            <div class="spinner-border spinner-border-sm"></div> ${i18n('settings.checking')}
                        </div>

                        <hr class="my-4">

                        <!-- Updates: update.sh in the git checkout does the work
                             (GET /system/update checks, POST installs). Checked
                             on demand only: a check is a git fetch. -->
                        <h5>${i18n('settings.updates')}</h5>
                        <div id="update-box" class="mb-3">
                            <button type="button" class="btn btn-outline-primary" id="btn-update-check">
                                <i class="bi bi-arrow-repeat"></i> ${i18n('settings.updateCheck')}
                            </button>
                        </div>

                        <hr class="my-4">

                        <!-- Plugins: installed ones, the catalog, and install
                             from any GitHub repository. The catalog is fetched
                             on demand only (it is a request to GitHub). -->
                        <h5>${i18n('settings.plugins')}</h5>
                        <div class="form-text mb-2">${i18n('settings.pluginsHint')}</div>
                        <div id="plugins-box" class="mb-3">
                            <div class="spinner-border spinner-border-sm"></div> ${i18n('settings.checking')}
                        </div>

                        <hr class="my-4">

                        <h5>${i18n('settings.systemStatus')}</h5>
                        <div id="status-checks" class="mb-3">
                            <div class="spinner-border spinner-border-sm"></div> ${i18n('settings.checking')}
                        </div>
                    `)}

                    </div>
                    </form>
                </div>
            </div>`;

        // Switching a tab rewrites the hash WITHOUT navigating: a hashchange
        // would re-render the page (re-fetching everything and dropping any
        // half-edited field), while replaceState only keeps the URL honest so
        // a reload or a shared link lands on the same tab.
        document.querySelectorAll('#settings-tabs [data-tab]').forEach(btn => {
            btn.addEventListener('shown.bs.tab', () => {
                history.replaceState(null, '', `#/settings/${btn.dataset.tab}`);
            });
        });

        // Language: applies immediately and re-renders the app (so this page
        // re-renders with the new locale, keeping the select in sync).
        document.getElementById('f-language').onchange = (e) => I18n.setLocale(e.target.value);
        // Theme: applies immediately (localStorage-persisted via ThemeManager).
        document.getElementById('f-theme').onchange = (e) => ThemeManager.setTheme(e.target.value);
        // Server: stored locally, then a full reload — everything already
        // fetched (plugins probe, agents, models) came from the OLD server, and
        // a reload is the one honest way to drop all of it at once. An explicit
        // Apply button, not onchange: half-typed URLs must not trigger it.
        document.getElementById('btn-server-base').onclick = () => {
            const raw = document.getElementById('f-server-base').value;
            const clean = App.normalizeServerBase(raw);
            if (clean && !/^https?:\/\//.test(clean)) {
                App.toast(i18n('settings.serverBaseInvalid'), 'danger');
                return;
            }
            if (clean) localStorage.setItem('myagent_server', clean);
            else localStorage.removeItem('myagent_server');
            location.reload();
        };

        // The color picker cannot say "none" (it always holds a value), hence
        // the switch next to it: off = no color stored.
        const colorOn = document.getElementById('f-instance-color-on');
        const colorInput = document.getElementById('f-instance-color');
        colorOn.onchange = () => { colorInput.disabled = !colorOn.checked; };

        if (!wsPinned) App.wireFolderPicker('btn-workspace-browse', 'f-workspace');

        document.getElementById('settings-form').onsubmit = async (e) => {
            e.preventDefault();
            const data = {
                ollama_base_url: document.getElementById('f-ollama-url').value.trim(),
                llamacpp_base_url: document.getElementById('f-llamacpp-url').value.trim(),
                default_model_id: document.getElementById('f-default-model').value || null,
                embedding_model_id: document.getElementById('f-embedding-model').value || null,
                image_model_id: document.getElementById('f-image-model').value || null,
                debug: document.getElementById('f-debug').checked,
                ai_marking: document.getElementById('f-ai-marking').checked,
                // The server takes a fraction; the slider speaks percent because
                // that is what the label reads.
                context_compact_at:
                    Number(document.getElementById('f-ctx-compact').value) / 100,
                timezone: document.getElementById('f-timezone').value.trim(),
                // Pinned: send back what is stored, the field shows the pin.
                workspace_dir: wsPinned ? (settings.workspace_dir || '')
                    : document.getElementById('f-workspace').value.trim(),
                instance_name: document.getElementById('f-instance-name').value.trim(),
                instance_color: colorOn.checked ? colorInput.value : '',
            };
            try {
                const saved = await App.api('PUT', '/system/settings', data);
                App.toast(i18n('settings.saved'));
                // The server normalizes the path (~ expanded): show what it stored.
                settings.workspace_dir = saved.workspace_dir;
                if (!wsPinned) document.getElementById('f-workspace').value = saved.workspace_dir || '';
                // Choosing an embedder is what turns indexing on: show the
                // state now, not on the next visit to this page.
                settings.embedding_model_id = data.embedding_model_id;
                settings.debug = data.debug;
                settings.ai_marking = data.ai_marking;
                settings.context_compact_at = data.context_compact_at;
                settings.timezone = data.timezone;
                this.renderDebugBox();
                document.getElementById('index-rebuild-warn').classList.add('d-none');
                this.renderIndexStatus();
                // The navbar is what the identity is FOR: refresh it now.
                App.loadInstance();
            } catch (err) {
                App.toast(err.message, 'danger');
            }
        };

        const ctxSlider = document.getElementById('f-ctx-compact');
        if (ctxSlider) {
            ctxSlider.oninput = () => {
                document.getElementById('f-ctx-compact-val').textContent =
                    ctxSlider.value + '%';
            };
        }
        // Changing the embedder discards every index. Say so BEFORE the save,
        // not after hours of re-indexing.
        document.getElementById('f-embedding-model').onchange = (e) => {
            const prev = settings.embedding_model_id || '';
            document.getElementById('index-rebuild-warn')
                .classList.toggle('d-none', !prev || e.target.value === prev);
        };

        this.renderApiKey();

        this.renderIndexStatus();

        this.renderDebugBox();

        this.renderInstall();
        // The install prompt often arrives after this page has rendered, and
        // installing/resetting changes what the box should say — re-render on
        // every PWA state change instead of snapshotting it once.
        PWA.onchange = () => this.renderInstall();

        this.loadServerInfo();
        this._pluginCatalog = null;
        this.loadPlugins();
        document.getElementById('btn-update-check').onclick = () => this.checkUpdates();

        this.checkStatus();
    },

    /** The semantic index box, drawn under the embedding-model select.
     *
     * It exists because the indexer is otherwise INVISIBLE: it competes with
     * the chat model for the same backend, so "why is the assistant slow right
     * now" needs an answer, and there has to be a way to stop it. Only
     * exceptional state is drawn — with no embedder chosen nothing is wrong,
     * semantic search is simply off, and the box says nothing at all.
     */
    async renderIndexStatus() {
        const box = document.getElementById('index-status');
        if (!box) return;                       // navigated away mid-fetch
        let st = null;
        try { st = await App.api('GET', '/index/status'); } catch (e) { /* no service */ }
        if (!st) { box.innerHTML = ''; return; }

        if (st.problem) {
            box.innerHTML = `<div class="form-text text-danger">
                <i class="bi bi-exclamation-triangle"></i>
                ${App.esc(i18n('settings.indexProblem', { problem: st.problem }))}</div>`;
            return;
        }
        if (!st.configured || !st.roots.length) { box.innerHTML = ''; return; }

        const rows = st.roots.map(r => {
            const pct = r.total ? Math.round(100 * r.indexed / r.total) : 0;
            const running = r.state === 'running';
            const done = r.indexed >= r.total && r.total > 0 && r.state !== 'paused';
            const label = done ? i18n('settings.indexDone', { chunks: r.chunks })
                : i18n(`settings.indexState.${r.state}`, { n: r.indexed, total: r.total });
            const btn = r.state === 'paused'
                ? `<button type="button" class="btn btn-sm btn-outline-success" data-index-start="${App.escAttr(r.key)}">
                       <i class="bi bi-play-fill"></i> ${i18n('settings.indexResume')}</button>`
                : (done ? '' : `<button type="button" class="btn btn-sm btn-outline-danger" data-index-stop="${App.escAttr(r.key)}">
                       <i class="bi bi-stop-fill"></i> ${i18n('settings.indexStop')}</button>`);
            return `<div class="d-flex align-items-center gap-2 small py-1">
                <span class="text-truncate flex-grow-1" title="${App.escAttr(r.root)}">
                    ${running ? '<span class="spinner-border spinner-border-sm me-1"></span>' : ''}
                    <code>${App.esc(r.root)}</code> — ${App.esc(label)}
                    ${r.error ? `<span class="text-danger" title="${App.escAttr(r.error)}">
                        <i class="bi bi-exclamation-triangle"></i></span>` : ''}
                </span>
                ${!done && r.total ? `<div class="progress flex-shrink-0" style="width:80px;height:6px">
                    <div class="progress-bar" style="width:${pct}%"></div></div>` : ''}
                ${btn}
            </div>`;
        }).join('');

        // Name the backend next to the title. "Indexing" over an endpoint and
        // "indexing" in this process answer two different support questions —
        // "why is my model server busy" versus "why is my CPU busy" — and the
        // user cannot tell which one is happening from the progress bar.
        const where = st.backend === 'local' ? i18n('settings.indexLocal') : '';
        box.innerHTML = `<div class="border rounded p-2">
            <div class="small text-secondary mb-1">${i18n('settings.indexTitle')}${where ? ` <span class="badge text-bg-light fw-normal">${App.esc(where)}</span>` : ''}</div>${rows}</div>`;

        box.querySelectorAll('[data-index-stop]').forEach(b => {
            b.onclick = () => this.indexAction(b.dataset.indexStop, 'stop');
        });
        box.querySelectorAll('[data-index-start]').forEach(b => {
            b.onclick = () => this.indexAction(b.dataset.indexStart, 'start');
        });

        // Poll only while something is actually moving, and STOP when it is
        // not: setPageInterval replaces the timer but never cancels it, so
        // simply not re-arming would leave the previous one polling forever
        // on a page that has nothing left to say.
        if (st.roots.some(r => r.state === 'running' || r.state === 'queued')) {
            App.setPageInterval(() => this.renderIndexStatus(), 3000);
        } else {
            clearInterval(App.pageInterval);
        }
    },

    async indexAction(key, action) {
        try {
            await App.api('POST', `/index/${encodeURIComponent(key)}/${action}`);
        } catch (err) {
            App.toast(err.message, 'danger');
        }
        this.renderIndexStatus();
    },

    /** State of the debug trace, under its switch.

     * Only exceptional state is drawn: with tracing off the box says nothing
     * at all. With it on it must say WHERE the file is and HOW BIG it has got,
     * because what is accumulating there is the full text of every
     * conversation — and it offers the one click that removes it.
     */
    async renderDebugBox() {
        const box = document.getElementById('debug-box');
        const sw = document.getElementById('f-debug');
        if (!box || !sw) return;                 // navigated away mid-fetch
        let st = null;
        try { st = await App.api('GET', '/system/debug'); } catch (e) { /* older server */ }
        if (!st) { box.innerHTML = ''; return; }

        sw.checked = st.enabled;
        const files = (st.files || []).filter(f => st.enabled || f.size);
        // Drawn when tracing is on, and ALSO when it is off but a file is still
        // there: that is the state where something has to say "there is a
        // transcript of your conversations on disk" and offer the delete.
        if (!files.length) { box.innerHTML = ''; return; }

        box.innerHTML = `<div class="border rounded p-2 small">${files.map(f => `
            <div class="d-flex align-items-center gap-2 py-1">
                <span class="badge text-bg-secondary">${App.esc(i18n('settings.debugFile.' + f.key))}</span>
                <code class="text-truncate flex-grow-1">${App.esc(f.path)}</code>
                <span class="text-secondary">${App.esc(this.humanSize(f.size))}</span>
                <button type="button" class="btn btn-sm btn-outline-secondary"
                        data-debug-view="${App.escAttr(f.key)}">
                    <i class="bi bi-eye"></i> ${i18n('settings.debugView')}</button>
                <button type="button" class="btn btn-sm btn-outline-danger"
                        data-debug-clear="${App.escAttr(f.key)}">
                    <i class="bi bi-trash"></i></button>
            </div>`).join('')}
            <pre id="debug-tail" class="mt-2 mb-0 d-none" style="max-height:40vh;overflow:auto"></pre>
        </div>`;

        box.querySelectorAll('[data-debug-view]').forEach(b => {
            b.onclick = async () => {
                const pre = document.getElementById('debug-tail');
                const key = b.dataset.debugView;
                if (!pre.classList.contains('d-none') && pre.dataset.key === key) {
                    pre.classList.add('d-none'); return;
                }
                try {
                    const r = await App.api('GET',
                        `/system/debug/log/${encodeURIComponent(key)}?tail=400`);
                    // textContent, never innerHTML: these files hold whatever
                    // the user and the model wrote, markup included.
                    pre.textContent = r.lines.join('\n') || i18n('settings.debugEmpty');
                    pre.dataset.key = key;
                    pre.classList.remove('d-none');
                    pre.scrollTop = pre.scrollHeight;
                } catch (err) { App.toast(err.message, 'danger'); }
            };
        });
        box.querySelectorAll('[data-debug-clear]').forEach(b => {
            b.onclick = async () => {
                if (!confirm(i18n('settings.debugConfirmClear'))) return;
                try {
                    await App.api('DELETE',
                        `/system/debug/log/${encodeURIComponent(b.dataset.debugClear)}`);
                    App.toast(i18n('settings.debugCleared'));
                } catch (err) { App.toast(err.message, 'danger'); }
                this.renderDebugBox();
            };
        });
    },

    humanSize(n) {
        if (!n) return '0 B';
        const u = ['B', 'KB', 'MB', 'GB'];
        const i = Math.min(u.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
        return `${(n / Math.pow(1024, i)).toFixed(i ? 1 : 0)} ${u[i]}`;
    },

    /** The API-key box. Re-rendered from the server's answer after every
     *  action, so what is displayed is always what the gate now enforces. */
    async renderApiKey() {
        const box = document.getElementById('api-key-box');
        if (!box) return;

        let st;
        try {
            st = await App.api('GET', '/system/api-key');
        } catch (e) {
            // Older server without the endpoint, or an unreachable one: say so
            // instead of drawing a form that cannot save.
            box.innerHTML = `<div class="text-secondary"><i class="bi bi-dash-circle"></i> ${App.esc(e.message)}</div>`;
            return;
        }

        let line, actions;
        if (!st.editable) {
            line = `<i class="bi bi-lock text-secondary"></i> ${i18n('settings.apiKeyEnv', { env: App.esc(st.env_var) })}`;
            actions = '';
        } else if (st.configured) {
            line = `<i class="bi bi-shield-check text-success"></i> ${i18n('settings.apiKeyOn')}`;
            actions = `<button type="button" class="btn btn-primary btn-sm" id="btn-key-save">${i18n('settings.apiKeySave')}</button>
                       <button type="button" class="btn btn-outline-secondary btn-sm ms-2" id="btn-key-gen">
                           <i class="bi bi-arrow-clockwise"></i> ${i18n('settings.apiKeyRotate')}
                       </button>
                       <button type="button" class="btn btn-outline-danger btn-sm ms-2" id="btn-key-off">${i18n('settings.apiKeyRemove')}</button>`;
        } else {
            line = `<i class="bi bi-shield-exclamation text-warning"></i> ${i18n('settings.apiKeyOff')}`;
            actions = `<button type="button" class="btn btn-primary btn-sm" id="btn-key-gen">
                           <i class="bi bi-shield-lock"></i> ${i18n('settings.apiKeyGenerate')}
                       </button>
                       <button type="button" class="btn btn-outline-secondary btn-sm ms-2" id="btn-key-save">${i18n('settings.apiKeySaveOwn')}</button>`;
        }

        // The key is shown in clear on purpose: the point of looking at it is
        // to carry it to another device. Whoever sees this page already got
        // past the gate with it.
        const link = st.configured
            ? `${location.origin}${location.pathname}?api_key=${encodeURIComponent(st.key)}`
            : '';

        box.innerHTML = `
            <div class="mb-2">${line}</div>
            <div class="input-group mb-1">
                <input type="text" class="form-control font-monospace" id="f-api-key"
                       value="${App.escAttr(st.key || '')}"
                       placeholder="${i18n('settings.apiKeyPlaceholder')}"
                       ${st.editable ? '' : 'readonly'}>
                <button type="button" class="btn btn-outline-secondary" id="btn-key-copy"
                        title="${i18n('settings.apiKeyCopy')}"><i class="bi bi-clipboard"></i></button>
            </div>
            <small class="text-secondary d-block mb-2">${i18n('settings.apiKeyHint')}</small>
            ${actions}
            ${link ? `<div class="mt-3">
                <label class="form-label small mb-1">${i18n('settings.apiKeyLink')}</label>
                <div class="input-group input-group-sm">
                    <input type="text" class="form-control font-monospace" id="f-api-key-link" value="${App.escAttr(link)}" readonly>
                    <button type="button" class="btn btn-outline-secondary" id="btn-link-copy"
                            title="${i18n('settings.apiKeyCopy')}"><i class="bi bi-clipboard"></i></button>
                </div>
            </div>` : ''}`;

        document.getElementById('btn-key-copy').onclick =
            () => this.copyField('f-api-key');
        const linkCopy = document.getElementById('btn-link-copy');
        if (linkCopy) linkCopy.onclick = () => this.copyField('f-api-key-link');

        const gen = document.getElementById('btn-key-gen');
        if (gen) gen.onclick = () => {
            // Rotating locks out every OTHER device that stored the old key.
            if (st.configured && !confirm(i18n('settings.apiKeyRotateConfirm'))) return;
            this.saveApiKey({ generate: true });
        };
        const save = document.getElementById('btn-key-save');
        if (save) save.onclick = () => {
            const key = document.getElementById('f-api-key').value.trim();
            this.saveApiKey({ key });
        };
        const off = document.getElementById('btn-key-off');
        if (off) off.onclick = () => {
            if (!confirm(i18n('settings.apiKeyRemoveConfirm'))) return;
            this.saveApiKey(null);
        };
    },

    /** Write the key server-side (null = turn auth off) and, on success, adopt
     *  it in THIS browser — the very next request already goes through the new
     *  gate, so skipping this step would 401 the page we are standing on. */
    async saveApiKey(payload) {
        try {
            const st = payload
                ? await App.api('PUT', '/system/api-key', payload)
                : await App.api('DELETE', '/system/api-key');
            App.apiKey = st.key || null;
            if (st.key) localStorage.setItem('myagent_api_key', st.key);
            else localStorage.removeItem('myagent_api_key');
            App.toast(i18n(st.key ? 'settings.apiKeySaved' : 'settings.apiKeyRemoved'));
        } catch (e) {
            App.toast(e.message, 'danger');
        }
        this.renderApiKey();
    },

    /** Copy an input's value. The clipboard API needs a secure context, which
     *  is exactly what a LAN http install does not have — fall back to
     *  selecting the text so the user can copy it by hand. */
    async copyField(id) {
        const input = document.getElementById(id);
        if (!input) return;
        try {
            await navigator.clipboard.writeText(input.value);
            App.toast(i18n('settings.apiKeyCopied'));
        } catch (e) {
            input.select();
            App.toast(i18n('settings.apiKeyCopyManual'), 'warning');
        }
    },

    /** The "Install app" box: one state at a time, never a dead button. */
    renderInstall() {
        const box = document.getElementById('install-box');
        // Guard: PWA.onchange outlives this page (the user may have navigated
        // away before the browser offered the prompt).
        if (!box) return;

        let line, actions = '';
        if (PWA.installed) {
            line = `<i class="bi bi-check-circle text-success"></i> ${i18n('settings.installDone')}`;
        } else if (!PWA.supported) {
            // Almost always plain http on a LAN address: the browser hides
            // both the worker and the install prompt, without saying why.
            line = `<i class="bi bi-exclamation-circle text-warning"></i> ${i18n('settings.installInsecure')}`;
        } else if (PWA.deferred) {
            line = i18n('settings.installHint');
            actions = `<button type="button" class="btn btn-primary btn-sm" id="btn-install">
                           <i class="bi bi-download"></i> ${i18n('settings.installAction')}
                       </button>`;
        } else {
            // Safari and Firefox never fire beforeinstallprompt; Chrome also
            // withholds it once the app is installed in another profile.
            line = PWA.isIos ? i18n('settings.installIos') : i18n('settings.installManual');
        }

        if (PWA.supported) {
            actions += `<button type="button" class="btn btn-outline-secondary btn-sm ms-2" id="btn-pwa-reset">
                            <i class="bi bi-arrow-clockwise"></i> ${i18n('settings.installClearCache')}
                        </button>`;
        }

        box.innerHTML = `<div class="mb-2">${line}</div>${actions}`;

        const install = document.getElementById('btn-install');
        if (install) install.onclick = () => PWA.install();
        const reset = document.getElementById('btn-pwa-reset');
        if (reset) reset.onclick = () => PWA.reset();
    },

    /** Check for a newer version and say what can be done about it. */
    async checkUpdates() {
        const box = document.getElementById('update-box');
        box.innerHTML = `<div class="spinner-border spinner-border-sm"></div> ${i18n('settings.updateChecking')}`;
        let r;
        try {
            r = await App.api('GET', '/system/update');
        } catch (e) {
            box.innerHTML = `<div class="text-danger">${App.esc(e.message)}</div>${this._updateRetry()}`;
            this._wireUpdateRetry();
            return;
        }
        if (r.state === 'running') return this._followUpdate(box, null);

        const icon = { up_to_date: 'bi-check-circle text-success', available: 'bi-arrow-up-circle text-primary',
                       blocked: 'bi-exclamation-triangle text-warning', error: 'bi-x-circle text-danger',
                       unsupported: 'bi-dash-circle text-secondary' }[r.state] || 'bi-question-circle';
        let html = `<div class="mb-2"><i class="bi ${icon}"></i> ${App.esc(i18n('settings.updateState.' + r.state))}</div>`;
        if (r.state === 'available') {
            html += r.can_install
                ? `<button type="button" class="btn btn-primary mb-2" id="btn-update-install">
                       <i class="bi bi-download"></i> ${i18n('settings.updateInstall')}</button>`
                : `<div class="small mb-2">${App.esc(i18n('settings.updateBlocker.' + r.install_blocker))}
                       ${App.esc(i18n('settings.updateRunManually'))}<br><code>${App.esc(r.command)}</code></div>`;
        }
        if (r.output) {
            html += `<details class="small mb-2"><summary>${i18n('settings.updateDetails')}</summary>
                         <pre class="update-output">${App.esc(r.output)}</pre></details>`;
        }
        box.innerHTML = html + this._updateRetry();
        this._wireUpdateRetry();
        const install = document.getElementById('btn-update-install');
        if (install) install.onclick = () => this.installUpdate();
    },

    _updateRetry() {
        return `<button type="button" class="btn btn-sm btn-outline-secondary" id="btn-update-check">
                    <i class="bi bi-arrow-repeat"></i> ${i18n('settings.updateCheck')}</button>`;
    },

    _wireUpdateRetry() {
        const b = document.getElementById('btn-update-check');
        if (b) b.onclick = () => this.checkUpdates();
    },

    async installUpdate() {
        if (!confirm(i18n('settings.updateConfirm'))) return;
        const box = document.getElementById('update-box');
        let pid = null;
        try { pid = (await App.api('GET', '/system/info')).pid; } catch (e) { /* follow anyway */ }
        try {
            await App.api('POST', '/system/update');
        } catch (e) {
            App.toast(e.message, 'danger');
            return this.checkUpdates();
        }
        this._followUpdate(box, pid);
    },

    /** Wait for the update to end. It restarts this very server (twice when
     *  the connectors plugin is installed), so requests fail for a while:
     *  that is progress, not an error. Done = the update unit is gone; a new
     *  pid then means it installed (reload into the new UI), the same pid
     *  means it stopped before installing (show its log). */
    _followUpdate(box, pid) {
        box.innerHTML = `<div class="spinner-border spinner-border-sm"></div> ${i18n('settings.updateRunning')}`;
        const started = Date.now();
        const tick = async () => {
            if (Date.now() - started > 15 * 60 * 1000) {
                box.innerHTML = `<div class="text-warning">${i18n('settings.updateTimeout')}</div>${this._updateRetry()}`;
                return this._wireUpdateRetry();
            }
            let r = null, info = null;
            try {
                r = await App.api('GET', '/system/update?check=false');
                info = await App.api('GET', '/system/info');
            } catch (e) { /* restarting */ }
            if (!r || r.state === 'running') return setTimeout(tick, 3000);
            if (pid !== null && info && info.pid !== pid) {
                App.toast(i18n('settings.updateDone'));
                setTimeout(() => location.reload(), 1500);
                return;
            }
            box.innerHTML = `<div class="text-warning mb-2">${i18n('settings.updateNotInstalled')}</div>
                <pre class="update-output small">${App.esc(r.last_log || '')}</pre>${this._updateRetry()}`;
            this._wireUpdateRetry();
        };
        setTimeout(tick, 3000);
    },

    // ---------------------------------------------------------------- plugins
    /** Installed plugins + the running install job. Re-rendered from the
     *  server's answer every time: nothing about a plugin is kept in the page. */
    async loadPlugins() {
        const box = document.getElementById('plugins-box');
        if (!box) return;  // the user left the page while a poll was pending
        let r;
        try {
            r = await App.api('GET', '/plugins');
        } catch (e) {
            box.innerHTML = `<div class="text-danger">${App.esc(e.message)}</div>`;
            return;
        }
        const job = r.job || {};
        const cat = this._pluginCatalog;
        const text = v => App.esc(typeof v === 'object' && v
            ? (v[I18n.locale] || v.en || '') : (v || ''));
        const badge = (cls, key) => `<span class="badge ${cls}">${i18n(key)}</span>`;
        const row = (title, sub, state, actions, error) => `
            <div class="list-group-item">
                <div class="d-flex flex-wrap gap-2 justify-content-between align-items-center">
                    <div><strong>${title}</strong> ${state}
                        <div class="small text-secondary">${sub}</div></div>
                    <div class="d-flex flex-wrap gap-2">${actions}</div>
                </div>
                ${error ? `<pre class="update-output small text-danger mb-0 mt-2">${App.esc(error)}</pre>` : ''}
            </div>`;
        const btn = (act, id, cls, icon, key) => `
            <button type="button" class="btn btn-sm ${cls}" data-plugin-act="${act}"
                    data-id="${App.escAttr(id)}" ${job.state === 'running' ? 'disabled' : ''}>
                <i class="bi ${icon}"></i> ${i18n(key)}</button>`;
        const sub = p => [p.id, p.version && `v${p.version}`,
                          p.source?.repo && `${p.source.repo}@${(p.source.commit || p.source.ref || '').slice(0, 12)}`]
            .filter(Boolean).map(App.esc).join(' · ');

        const installed = [
            ...(r.plugins || []).map(p => row(
                text(p.name) || App.esc(p.id), sub(p),
                p.removed ? badge('bg-secondary', 'settings.pluginRemoved')
                    : p.loaded ? badge('bg-success', 'settings.pluginActive')
                    : badge('bg-danger', 'settings.pluginBroken'),
                p.removed ? '' : (p.can_rollback ? btn('rollback', p.id, 'btn-outline-secondary', 'bi-arrow-counterclockwise', 'settings.pluginRollback') : '')
                    + btn('uninstall', p.id, 'btn-outline-danger', 'bi-trash', 'settings.pluginUninstall'),
                p.loaded ? '' : p.error)),
            ...(r.pending || []).map(p => row(
                text(p.name) || App.esc(p.id), sub(p), badge('bg-warning text-dark', 'settings.pluginPending'),
                btn('uninstall', p.id, 'btn-outline-danger', 'bi-trash', 'settings.pluginUninstall'))),
        ];

        let html = '';
        if (r.restart_needed) {
            html += `<div class="alert alert-warning d-flex flex-wrap gap-2 justify-content-between align-items-center">
                <span>${i18n(r.can_restart ? 'settings.pluginRestartNeeded' : 'settings.pluginRestartManual')}</span>
                ${r.can_restart ? `<button type="button" class="btn btn-warning" id="btn-plugin-restart">
                    <i class="bi bi-arrow-clockwise"></i> ${i18n('settings.pluginRestart')}</button>` : ''}
            </div>`;
        }
        if (job.state === 'running') {
            html += `<div class="mb-2"><span class="spinner-border spinner-border-sm"></span>
                ${i18n('settings.pluginInstalling', { name: App.esc(job.target) })}</div>
                <pre class="update-output small">${App.esc(job.log)}</pre>`;
        } else if (job.state === 'error') {
            html += `<div class="text-danger mb-1">${i18n('settings.pluginInstallFailed', { name: App.esc(job.target) })}</div>
                <pre class="update-output small">${App.esc(job.log)}</pre>`;
        }
        html += installed.length
            ? `<div class="list-group mb-3">${installed.join('')}</div>`
            : `<div class="text-secondary mb-3"><i class="bi bi-dash-circle"></i> ${i18n('settings.pluginsNone')}</div>`;

        if (cat) {
            const rows = cat.entries.map(e => row(
                text(e.name), `${text(e.description)}${e.version ? ` · v${App.esc(e.version)}` : ''}`,
                e.installed && !e.update_available ? badge('bg-secondary', 'settings.pluginInstalled') : '',
                !e.installed ? btn('install', e.id, 'btn-primary', 'bi-download', 'settings.pluginInstall')
                    : e.update_available ? btn('install', e.id, 'btn-primary', 'bi-arrow-up-circle', 'settings.pluginUpdate') : ''));
            html += `<h6>${i18n('settings.pluginCatalog')}</h6>
                ${cat.origin === 'bundled' ? `<div class="form-text mb-2">${i18n('settings.pluginCatalogOffline')}</div>` : ''}
                ${rows.length ? `<div class="list-group mb-3">${rows.join('')}</div>`
                    : `<div class="text-secondary mb-3">${i18n('settings.pluginCatalogEmpty')}</div>`}`;
        }
        html += `<button type="button" class="btn btn-outline-primary mb-2" id="btn-plugin-catalog">
                <i class="bi bi-arrow-repeat"></i> ${i18n(cat ? 'settings.pluginCatalogRefresh' : 'settings.pluginCatalogShow')}</button>
            <details class="mb-2"><summary>${i18n('settings.pluginFromRepo')}</summary>
                <div class="form-text mb-2">${i18n('settings.pluginFromRepoHint')}</div>
                <div class="row g-2">
                    <div class="col-md-5"><input type="text" class="form-control" id="plugin-repo"
                        placeholder="owner/repository" aria-label="${App.escAttr(i18n('settings.pluginRepo'))}"></div>
                    <div class="col-md-3"><input type="text" class="form-control" id="plugin-ref"
                        placeholder="main" aria-label="${App.escAttr(i18n('settings.pluginRef'))}"></div>
                    <div class="col-md-4"><input type="text" class="form-control" id="plugin-subdir"
                        placeholder="${App.escAttr(i18n('settings.pluginSubdir'))}" aria-label="${App.escAttr(i18n('settings.pluginSubdir'))}"></div>
                </div>
                <button type="button" class="btn btn-outline-danger mt-2" id="btn-plugin-repo"
                        ${job.state === 'running' ? 'disabled' : ''}>
                    <i class="bi bi-download"></i> ${i18n('settings.pluginInstall')}</button>
            </details>`;
        // Typing in the repository form must survive the 2 s poll of a running job.
        const typed = ['plugin-repo', 'plugin-ref', 'plugin-subdir']
            .map(id => document.getElementById(id)?.value || '');
        const open = box.querySelector('details')?.open;
        box.innerHTML = html;
        ['plugin-repo', 'plugin-ref', 'plugin-subdir']
            .forEach((id, i) => { document.getElementById(id).value = typed[i]; });
        if (open) box.querySelector('details').open = true;

        box.querySelectorAll('[data-plugin-act]').forEach(b => {
            b.onclick = () => this.pluginAction(b.dataset.pluginAct, b.dataset.id);
        });
        document.getElementById('btn-plugin-catalog').onclick = () => this.loadPluginCatalog();
        document.getElementById('btn-plugin-repo').onclick = () => this.installPluginFromRepo();
        const restart = document.getElementById('btn-plugin-restart');
        if (restart) restart.onclick = () => this.restartServer(r.active_runs);
        if (job.state === 'running') setTimeout(() => this.loadPlugins(), 2000);
        else if (this._pluginJobSeen === 'running') {
            // The job this page was following just ended: the catalog's
            // "installed" marks are stale.
            if (job.state === 'done') App.toast(i18n('settings.pluginInstallDone'));
            if (cat) this.loadPluginCatalog();
        }
        this._pluginJobSeen = job.state;
    },

    async loadPluginCatalog() {
        const b = document.getElementById('btn-plugin-catalog');
        if (b) b.disabled = true;
        try {
            this._pluginCatalog = await App.api('GET', '/plugins/catalog');
        } catch (e) {
            App.toast(e.message, 'danger');
        }
        this.loadPlugins();
    },

    async pluginAction(action, id) {
        if (action !== 'install' && !confirm(i18n('settings.pluginConfirm.' + action, { name: id }))) return;
        try {
            if (action === 'install') await App.api('POST', '/plugins/install', { id });
            else if (action === 'rollback') await App.api('POST', `/plugins/${encodeURIComponent(id)}/rollback`);
            else await App.api('DELETE', `/plugins/${encodeURIComponent(id)}`);
        } catch (e) {
            App.toast(e.message, 'danger');
        }
        if (this._pluginCatalog && action !== 'install') return this.loadPluginCatalog();
        this.loadPlugins();
    },

    async installPluginFromRepo() {
        const val = id => document.getElementById(id).value.trim();
        const repo = val('plugin-repo');
        if (!repo) return document.getElementById('plugin-repo').focus();
        // Asked every time, with the repository spelled out: this runs that
        // repository's code inside the server, with access to every secret.
        if (!confirm(i18n('settings.pluginConfirm.repo', { repo }))) return;
        try {
            await App.api('POST', '/plugins/install',
                { repo, ref: val('plugin-ref'), subdir: val('plugin-subdir') });
        } catch (e) {
            App.toast(e.message, 'danger');
        }
        this.loadPlugins();
    },

    /** Restart the server in place and reload once the NEW one answers (the
     *  pid does not change, so the marker is /system/info's boot_id). */
    async restartServer(activeRuns) {
        const msg = activeRuns
            ? i18n('settings.restartConfirmBusy', { n: activeRuns }) : i18n('settings.restartConfirm');
        if (!confirm(msg)) return;
        const box = document.getElementById('plugins-box');
        let boot = null;
        try {
            boot = (await App.api('GET', '/system/info')).boot_id;
            await App.api('POST', '/system/restart', { force: !!activeRuns });
        } catch (e) {
            App.toast(e.message, 'danger');
            return this.loadPlugins();
        }
        box.innerHTML = `<div class="spinner-border spinner-border-sm"></div> ${i18n('settings.restarting')}`;
        const started = Date.now();
        const tick = async () => {
            let info = null;
            try { info = await App.api('GET', '/system/info'); } catch (e) { /* restarting */ }
            if (info && info.boot_id !== boot) return location.reload();
            if (Date.now() - started > 2 * 60 * 1000) {
                box.innerHTML = `<div class="text-warning">${i18n('settings.restartTimeout')}</div>`;
                return;
            }
            setTimeout(tick, 1500);
        };
        setTimeout(tick, 1500);
    },

    async loadServerInfo() {
        const box = document.getElementById('server-info');
        let info;
        try {
            info = await App.api('GET', '/system/info');
        } catch (e) {
            box.innerHTML = `<div class="text-secondary"><i class="bi bi-dash-circle"></i> ${i18n('settings.serverUnavailable')}</div>`;
            return;
        }
        // A definition list, not a table: the values are long paths, and a
        // table cell cannot wrap them on a phone, so the page scrolled sideways.
        const row = (label, value, extra = '') =>
            `<dt>${label}</dt><dd><code>${App.esc(String(value ?? '?'))}</code>${extra}</dd>`;
        const rootWarn = info.is_root
            ? ` <span class="badge text-bg-warning ms-1">${i18n('settings.serverRoot')}</span>` : '';
        box.innerHTML = `
            <dl class="server-info mb-0">
                ${info.instance_name ? row(i18n('settings.instanceName'), info.instance_name) : ''}
                ${row(i18n('settings.serverUser'), info.uid != null ? `${info.user} (uid ${info.uid})` : info.user, rootWarn)}
                ${row(i18n('settings.serverHost'), info.hostname)}
                ${row(i18n('settings.serverHome'), info.home_dir)}
                ${row(i18n('settings.serverCode'), info.app_dir)}
                ${row(i18n('settings.serverProcess'), `pid ${info.pid} · Python ${info.python} · ${info.platform}`)}
            </dl>`;
    },

    async checkStatus() {
        const container = document.getElementById('status-checks');
        let html = '';

        // Health
        try {
            await App.api('GET', '/system/health');
            html += `<div><i class="bi bi-check-circle text-success"></i> ${i18n('settings.apiOk')}</div>`;
        } catch (e) {
            html += `<div><i class="bi bi-x-circle text-danger"></i> ${i18n('settings.apiError')}</div>`;
        }

        // Ollama
        try {
            const models = await App.api('GET', '/models/ollama/available');
            html += `<div><i class="bi bi-check-circle text-success"></i> ${i18n('settings.ollamaModels', { count: models.length })}</div>`;
        } catch (e) {
            html += `<div><i class="bi bi-x-circle text-danger"></i> ${i18n('settings.ollamaUnreachable')}</div>`;
        }

        // llama.cpp — one line per registered instance (each has its own base_url)
        try {
            const res = await App.api('GET', '/models/llamacpp/status');
            const instances = res.instances || [];
            if (instances.length === 0) {
                html += `<div><i class="bi bi-dash-circle text-secondary"></i> ${i18n('settings.llamacppNone')}</div>`;
            }
            for (const inst of instances) {
                const label = App.esc(inst.name ? `${inst.name} (${inst.base_url})` : inst.base_url);
                if (inst.status === 'ok') {
                    html += `<div><i class="bi bi-check-circle text-success"></i> ${i18n('settings.llamacppOkNamed', { label })}</div>`;
                } else {
                    html += `<div><i class="bi bi-exclamation-circle text-warning"></i> ${i18n('settings.llamacppUnreachableNamed', { label })}</div>`;
                }
            }
        } catch (e) {
            html += `<div><i class="bi bi-exclamation-circle text-warning"></i> ${i18n('settings.llamacppUnreachable')}</div>`;
        }

        // Connectors plugin. Reuses the probe App already did at startup, so
        // this costs no extra request; the bot count comes from the plugin's own
        // summary and is only asked for when the plugin is actually there.
        const plugin = await App.plugin('connectors');
        if (!plugin) {
            html += `<div><i class="bi bi-dash-circle text-secondary"></i> ${i18n('settings.connectorsPluginOff')}</div>`;
        } else if (!plugin.loaded) {
            html += `<div><i class="bi bi-exclamation-circle text-warning"></i> ${i18n('connectors.loadFailed')} ${App.esc(plugin.error)}</div>`;
        } else {
            let count = 0;
            try {
                count = (await App.api('GET', '/connectors/status')).bindings || 0;
            } catch (e) { /* the line is informational; a failure just shows 0 */ }
            html += `<div><i class="bi bi-check-circle text-success"></i> ${i18n('settings.connectorsPluginOk', { n: count })}</div>`;
        }

        container.innerHTML = html;
    },
};
