/* #/tools/skills — instructions for one kind of job, a SKILL.md each. Same
 * model as the tools (docs/SKILLS.md): editing a shipped skill saves your
 * copy, Reset drops it, a shipped skill is switched off rather than deleted.
 */
'use strict';

/** What is unusual about a skill; the edit page shows the same badges. */
function skillBadges(skill) {
    return html`
        ${skill.modified && html`<${Badge} tone="warning">${i18n('skills.modified')}<//>`}
        ${!skill.enabled && html`<${Badge}>${i18n('skills.off')}<//>`}
        ${!skill.model_invocable && html`<${Badge} tone="light">${i18n('skills.userOnly')}<//>`}
        ${!skill.user_invocable && html`<${Badge} tone="light">${i18n('skills.agentOnly')}<//>`}
        ${!skill.valid && html`<${Badge} tone="danger" title=${i18n('skills.invalidHint')}>${i18n('skills.invalid')}<//>`}`;
}

// The functions below stay local to this block.
{
function Skills() {
    const [skills, reload, failed] = useApi('/skills');

    const request = (method, path, body, done) => runApi(() => App.api(method, path, body), { done, reload });

    const row = skill => {
        const path = `/skills/${encodeURIComponent(skill.id)}`;
        const href = `#/tools/skills/edit/${encodeURIComponent(skill.id)}`;
        return {
            key: skill.id, href, title: skill.id, badges: skillBadges(skill),
            group: skill.origin === 'custom' ? 'custom' : 'builtin',
            detail: [skill.description, skill.tools.length && i18n('skills.needsTools', { tools: skill.tools.join(', ') })]
                .filter(Boolean).join(' · '),
            actions: [
                { label: i18n(skill.enabled ? 'skills.switchOff' : 'skills.switchOn'), icon: skill.enabled ? 'bi-pause' : 'bi-check-lg',
                  onClick: () => request('PUT', `${path}/enabled`, { enabled: !skill.enabled },
                                         skill.enabled ? 'skills.switchedOff' : 'skills.switchedOn') },
                skill.has_override && { label: i18n('skills.reset'), icon: 'bi-arrow-counterclockwise',
                    onClick: () => confirmThen({ text: i18n('skills.confirmReset'), action: i18n('skills.reset'), danger: false,
                                                 call: () => App.api('POST', `${path}/reset`), done: 'skills.resetDone', reload }) },
                skill.origin === 'custom' && { label: i18n('common.delete'), icon: 'bi-trash', danger: true,
                    onClick: () => confirmThen({ text: i18n('skills.confirmDelete', { id: skill.id }),
                                                 call: () => App.api('DELETE', path), done: 'skills.deleted', reload }) },
            ],
        };
    };

    return html`<${List} tabs=${TOOLS_TABS} add=${{ href: '#/tools/skills/edit', label: i18n('skills.new') }}
        rows=${skills === undefined ? undefined : (skills || []).map(row)}
        empty=${i18n('skills.sectionCustomEmpty')} error=${failed && i18n('skills.loadError')} hint=${i18n('skills.intro')}
        groups=${[['custom', i18n('skills.sectionCustom'), i18n('skills.sectionCustomHint')],
                  ['builtin', i18n('skills.sectionBuiltin'), i18n('skills.sectionBuiltinHint')]]} />`;
}

Pages.define(Skills);
}
