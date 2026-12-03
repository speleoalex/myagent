/**
 * Skills page, a tab of Tools: #/tools/skills, #/tools/skills/new,
 * #/tools/skills/<id>. Same model as the tools (docs/SKILLS.md): editing a
 * shipped skill saves a copy of yours, Reset deletes that copy, shipped skills
 * are switched off rather than deleted. Only SKILL.md is edited here; other
 * files of a skill are listed.
 */
const SkillsPage = {
    async render(params) {
        if (params[0] === 'new') return this.renderForm();
        if (params[0]) return this.renderForm(decodeURIComponent(params[0]));
        return this.renderList();
    },

    NEW_SKILL: '---\ndescription: \ntools: \n---\n\n# Title\n\n1. First step.\n2. Second step.\n',

    badges(s) {
        const b = [];
        if (s.modified) b.push(`<span class="badge bg-warning text-dark">${i18n('skills.modified')}</span>`);
        if (!s.enabled) b.push(`<span class="badge text-bg-secondary">${i18n('skills.off')}</span>`);
        if (!s.valid) b.push(`<span class="badge text-bg-danger" title="${App.escAttr(i18n('skills.invalidHint'))}">${i18n('skills.invalid')}</span>`);
        return b.join(' ');
    },

    row(s) {
        const id = App.escAttr(s.id);
        const btn = (attr, style, icon, key) =>
            `<button type="button" class="btn btn-sm btn-outline-${style}" ${attr}="${id}"
                     title="${App.escAttr(i18n(key))}" aria-label="${App.escAttr(i18n(key))}"><i class="bi bi-${icon}"></i></button>`;
        const actions = [
            `<a href="#/tools/skills/${encodeURIComponent(s.id)}" class="btn btn-sm btn-outline-primary"
                title="${App.escAttr(i18n('common.edit'))}" aria-label="${App.escAttr(i18n('common.edit'))}"><i class="bi bi-pencil"></i></a>`,
            s.enabled ? btn('data-skill-off', 'secondary', 'toggle-on', 'skills.switchOff')
                      : btn('data-skill-on', 'success', 'toggle-off', 'skills.switchOn'),
        ];
        if (s.has_override) actions.push(btn('data-skill-reset', 'warning', 'arrow-counterclockwise', 'skills.reset'));
        if (s.origin === 'custom') actions.push(btn('data-skill-delete', 'danger', 'trash', 'common.delete'));
        return `<tr class="${s.enabled ? '' : 'text-secondary'}">
            <td>
                <div><code>${App.esc(s.id)}</code> ${this.badges(s)}</div>
                ${s.description ? `<div class="small text-secondary">${App.esc(s.description)}</div>` : ''}
                ${s.tools.length ? `<div class="small text-secondary">${App.esc(i18n('skills.needsTools', { tools: s.tools.join(', ') }))}</div>` : ''}
            </td>
            <td class="text-end"><div class="d-inline-flex gap-1">${actions.join('')}</div></td>
        </tr>`;
    },

    section(icon, title, hint, rows, emptyText) {
        const body = rows.length
            ? `<div class="card-body py-2 text-secondary small border-bottom">${hint}</div>
               <div class="table-responsive"><table class="table table-hover align-middle mb-0">
                   <tbody>${rows.map(s => this.row(s)).join('')}</tbody></table></div>`
            : `<div class="card-body text-secondary small">${emptyText}</div>`;
        return `<div class="card mb-3">
            <div class="card-header"><i class="bi bi-${icon}"></i> <strong>${title}</strong>
                <span class="badge bg-secondary ms-1">${rows.length}</span></div>${body}
        </div>`;
    },

    async renderList() {
        let list = [];
        let failed = false;
        try { list = await App.api('GET', '/skills'); } catch (e) { failed = true; }
        App.container.innerHTML = `
            ${ToolsPage.tabs('skills')}
            <div class="d-flex flex-wrap gap-2 justify-content-between align-items-center mb-2">
                <h3 class="mb-0"><i class="bi bi-journal-text"></i> ${i18n('skills.title')}</h3>
                <a href="#/tools/skills/new" class="btn btn-primary"><i class="bi bi-plus-lg"></i> ${i18n('skills.new')}</a>
            </div>
            <p class="text-secondary small">${i18n('skills.intro')}</p>
            ${failed ? `<div class="alert alert-danger">${i18n('skills.loadError')}</div>` : `
            ${this.section('person-gear', i18n('skills.sectionCustom'), i18n('skills.sectionCustomHint'),
                list.filter(s => s.origin === 'custom'), i18n('skills.sectionCustomEmpty'))}
            ${this.section('box-seam', i18n('skills.sectionBuiltin'), i18n('skills.sectionBuiltinHint'),
                list.filter(s => s.origin === 'native'), i18n('skills.sectionBuiltinEmpty'))}`}`;

        const wire = (attr, fn) => App.container.querySelectorAll(`[${attr}]`)
            .forEach(b => { b.onclick = () => fn(b.getAttribute(attr)); });
        wire('data-skill-off', id => this.setEnabled(id, false));
        wire('data-skill-on', id => this.setEnabled(id, true));
        wire('data-skill-reset', id => this.reset(id));
        wire('data-skill-delete', id => this.remove(id));
    },

    async setEnabled(id, enabled, after) {
        try {
            await App.api('PUT', `/skills/${encodeURIComponent(id)}/enabled`, { enabled });
            App.toast(i18n(enabled ? 'skills.switchedOn' : 'skills.switchedOff'));
            (after || (() => this.renderList()))();
        } catch (err) { App.toast(err.message, 'danger'); }
    },

    async reset(id, after) {
        if (!confirm(i18n('skills.confirmReset'))) return;
        try {
            await App.api('POST', `/skills/${encodeURIComponent(id)}/reset`);
            App.toast(i18n('skills.resetDone'));
            (after || (() => this.renderList()))();
        } catch (err) { App.toast(err.message, 'danger'); }
    },

    async remove(id) {
        if (!confirm(i18n('skills.confirmDelete'))) return;
        try {
            await App.api('DELETE', `/skills/${encodeURIComponent(id)}`);
            App.toast(i18n('skills.deleted'));
            location.hash = '#/tools/skills';
            this.renderList();
        } catch (err) { App.toast(err.message, 'danger'); }
    },

    sizeText(text) {
        const bytes = new TextEncoder().encode(text).length;
        const kb = (bytes / 1024).toFixed(1);
        return bytes <= 8 * 1024
            ? i18n('skills.sizePinnable', { kb })
            : i18n('skills.sizeTooLarge', { kb });
    },

    async renderForm(id) {
        let skill = null;
        if (id) {
            try { skill = await App.api('GET', `/skills/${encodeURIComponent(id)}`); }
            catch (e) {
                App.toast(i18n('skills.notFound'), 'danger');
                location.hash = '#/tools/skills';
                return;
            }
        }
        const content = skill ? skill.content : this.NEW_SKILL;
        const others = skill ? skill.files.filter(f => f !== 'SKILL.md') : [];
        App.container.innerHTML = `
            ${ToolsPage.tabs('skills')}
            <div class="row"><div class="col-lg-10 mx-auto">
            <h3 class="text-truncate">${skill
                ? `${i18n('skills.editTitle')}: <code>${App.esc(skill.id)}</code> <span class="fs-6 align-middle">${this.badges(skill)}</span>`
                : i18n('skills.newTitle')}</h3>
            ${skill && skill.origin === 'native' ? `<div class="alert alert-info py-2 small">
                <i class="bi bi-box-seam"></i> ${i18n(skill.has_override ? 'skills.nativeCopyHint' : 'skills.nativeHint')}</div>` : ''}
            <form id="skill-form" novalidate>
                <div class="mb-3">
                    <label class="form-label" for="f-skill-id">${i18n('skills.id')}</label>
                    <input class="form-control" id="f-skill-id" required pattern="[a-z0-9][a-z0-9_\\-]*"
                           value="${App.escAttr(skill ? skill.id : '')}" ${skill ? 'readonly' : ''}
                           autocomplete="off" placeholder="my-skill">
                    <div class="form-text">${i18n('skills.idHint')}</div>
                </div>
                <div class="mb-2">
                    <label class="form-label" for="f-skill-content">SKILL.md</label>
                    <textarea class="form-control font-monospace" id="f-skill-content" rows="22"
                              spellcheck="false">${App.esc(content)}</textarea>
                    <div class="form-text d-flex flex-wrap justify-content-between gap-2">
                        <span>${i18n('skills.contentHint')}</span>
                        <span id="skill-size">${App.esc(this.sizeText(content))}</span>
                    </div>
                </div>
                ${others.length ? `<div class="mb-3 small text-secondary">
                    <i class="bi bi-files"></i> ${i18n('skills.otherFiles')}
                    ${others.map(f => `<code>${App.esc(f)}</code>`).join(', ')}</div>` : ''}
                <div class="d-flex flex-wrap gap-2 mt-3">
                    <button type="submit" class="btn btn-primary"><i class="bi bi-check-lg"></i> ${i18n('common.save')}</button>
                    <a href="#/tools/skills" class="btn btn-outline-secondary">${i18n('common.cancel')}</a>
                    ${skill && skill.has_override ? `<button type="button" class="btn btn-outline-warning ms-auto" id="skill-reset">
                        <i class="bi bi-arrow-counterclockwise"></i> ${i18n('skills.reset')}</button>` : ''}
                    ${skill && skill.origin === 'custom' ? `<button type="button" class="btn btn-outline-danger ms-auto" id="skill-delete">
                        <i class="bi bi-trash"></i> ${i18n('common.delete')}</button>` : ''}
                </div>
            </form>
            </div></div>`;

        const area = document.getElementById('f-skill-content');
        area.oninput = () => { document.getElementById('skill-size').textContent = this.sizeText(area.value); };
        document.getElementById('skill-reset')?.addEventListener('click',
            () => this.reset(skill.id, () => this.renderForm(skill.id)));
        document.getElementById('skill-delete')?.addEventListener('click', () => this.remove(skill.id));
        document.getElementById('skill-form').onsubmit = async (e) => {
            e.preventDefault();
            const idEl = document.getElementById('f-skill-id');
            if (!skill && !idEl.checkValidity()) {
                idEl.classList.add('is-invalid');
                idEl.focus();
                return;
            }
            try {
                if (skill) await App.api('PUT', `/skills/${encodeURIComponent(skill.id)}`, { content: area.value });
                else await App.api('POST', '/skills', { id: idEl.value.trim(), content: area.value });
                App.toast(i18n('skills.saved'));
                location.hash = '#/tools/skills';
            } catch (err) { App.toast(err.message, 'danger'); }
        };
    },
};
