/* #/tools/skills — instructions for one kind of job, a SKILL.md each. Same
 * model as the tools (docs/SKILLS.md): editing a shipped skill saves your
 * copy, Reset drops it, a shipped skill is switched off rather than deleted.
 */
'use strict';

/** What is unusual about a skill; the edit page shows the same badges. */
function skillBadges(skill) {
    return html`
        ${skill.modified && html` <span class="badge fw-normal text-bg-warning">${i18n('skills.modified')}</span>`}
        ${!skill.enabled && html` <span class="badge fw-normal text-bg-secondary">${i18n('skills.off')}</span>`}
        ${!skill.model_invocable && html` <span class="badge fw-normal text-bg-light border">${i18n('skills.userOnly')}</span>`}
        ${!skill.user_invocable && html` <span class="badge fw-normal text-bg-light border">${i18n('skills.agentOnly')}</span>`}
        ${!skill.valid && html` <span class="badge fw-normal text-bg-danger" title=${i18n('skills.invalidHint')}>${i18n('skills.invalid')}</span>`}`;
}

// The functions below stay local to this block.
{
function Skills() {
    const [skills, reload, failed] = useApi('/skills');

    const request = async (method, path, body, done) => {
        try {
            await App.api(method, path, body);
            App.toast(i18n(done));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };
    const confirmed = async (text, action, danger) => confirmDialog({ text, action, danger });

    const row = skill => {
        const path = `/skills/${encodeURIComponent(skill.id)}`;
        const href = `#/tools/skills/edit/${encodeURIComponent(skill.id)}`;
        return {
            key: skill.id, href, title: skill.id, badges: skillBadges(skill),
            group: skill.origin === 'custom' ? 'custom' : 'builtin',
            detail: [skill.description, skill.tools.length && i18n('skills.needsTools', { tools: skill.tools.join(', ') })]
                .filter(Boolean).join(' · '),
            actions: [
                { label: i18n('common.edit'), icon: 'bi-pencil', onClick: () => { location.hash = href; } },
                { label: i18n(skill.enabled ? 'skills.switchOff' : 'skills.switchOn'), icon: skill.enabled ? 'bi-pause' : 'bi-check-lg',
                  onClick: () => request('PUT', `${path}/enabled`, { enabled: !skill.enabled },
                                         skill.enabled ? 'skills.switchedOff' : 'skills.switchedOn') },
                skill.has_override && { label: i18n('skills.reset'), icon: 'bi-arrow-counterclockwise', onClick: async () =>
                    await confirmed(i18n('skills.confirmReset'), i18n('skills.reset')) && request('POST', `${path}/reset`, undefined, 'skills.resetDone') },
                skill.origin === 'custom' && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: async () =>
                    await confirmed(i18n('skills.confirmDelete', { id: skill.id }), i18n('common.delete'), true)
                        && request('DELETE', path, undefined, 'skills.deleted') },
            ],
        };
    };

    return html`
        <${Tabs} items=${TOOLS_TABS} />
        <${List} icon="bi-journal-text" title=${i18n('skills.title')} add=${{ href: '#/tools/skills/edit', label: i18n('skills.new') }}
                 rows=${skills === undefined ? undefined : (skills || []).map(row)}
                 empty=${failed ? i18n('skills.loadError') : i18n('skills.sectionCustomEmpty')}
                 groups=${[['custom', i18n('skills.sectionCustom'), i18n('skills.sectionCustomHint')],
                           ['builtin', i18n('skills.sectionBuiltin'), i18n('skills.sectionBuiltinHint')]]} />
        <p class="form-text mt-3">${i18n('skills.intro')}</p>`;
}

Pages.define(Skills);
}
