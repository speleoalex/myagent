/* #/tools/skills/edit/<id> edits a skill; #/tools/skills/edit creates one.
 *
 * The whole SKILL.md in one box: its front matter has three keys
 * (description, tools, enabled), and a form for them would hide the file
 * people copy between installs. Other files of the skill are only listed.
 */
'use strict';   // keeps the functions below local to this block
{
const NEW_SKILL = { id: '', content: '---\ndescription: \ntools: \n---\n\n# Title\n\n1. First step.\n2. Second step.\n' };
// A pinned skill rides in the agent's prompt every turn; the server refuses
// to pin one larger than this.
const PIN_LIMIT = 8 * 1024;

function SkillEdit({ args }) {
    const [id] = args;
    const [stored, setStored] = useState();
    const [skill, setSkill] = useState();

    useEffect(() => {
        const open = data => {
            setStored(data);
            setSkill({ id: data.id, content: data.content });
        };
        if (!id) return open({ ...NEW_SKILL, files: [] });
        App.api('GET', `/skills/${encodeURIComponent(id)}`).then(open, () => {
            App.toast(i18n('skills.notFound'), 'danger');
            location.hash = '#/tools/skills';
        });
    }, [id]);
    if (!skill) return html`<${Tabs} items=${TOOLS_TABS} /><div class="spinner-border spinner-border-sm"></div>`;

    const path = `/skills/${encodeURIComponent(id)}`;
    const leave = () => {
        Pages.unsaved = false;
        location.hash = '#/tools/skills';
    };
    const run = async (call, done) => {
        try {
            await call();
            App.toast(i18n(done));
            leave();
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const save = () => run(() => id ? App.api('PUT', path, { content: skill.content })
                                    : App.api('POST', '/skills', { id: skill.id.trim(), content: skill.content }), 'skills.saved');
    const reset = async () => await confirmDialog({ text: i18n('skills.confirmReset'), action: i18n('skills.reset') })
        && run(() => App.api('POST', `${path}/reset`), 'skills.resetDone');
    const remove = async () => await confirmDialog({ text: i18n('skills.confirmDelete', { id }), action: i18n('common.delete'), danger: true })
        && run(() => App.api('DELETE', path), 'skills.deleted');

    const bytes = new TextEncoder().encode(skill.content).length;
    const others = stored.files.filter(name => name !== 'SKILL.md');
    return html`<${Tabs} items=${TOOLS_TABS} />
        <${FormPage} title=${id ? html`${id} <span class="fs-6 align-middle">${skillBadges(stored)}</span>` : i18n('skills.newTitle')}
            back="#/tools/skills" dirty=${skill.content !== stored.content || skill.id !== stored.id} onSave=${save}
            saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            actions=${[stored.has_override && { label: i18n('skills.reset'), icon: 'bi-arrow-counterclockwise', onClick: reset },
                       stored.origin === 'custom' && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: remove }]}>
            ${stored.origin === 'native' && html`<div class="alert alert-secondary mt-3 mb-0 small">
                <i class="bi bi-box-seam"></i> ${i18n(stored.has_override ? 'skills.nativeCopyHint' : 'skills.nativeHint')}</div>`}
            <${Section}>
                ${!id && html`<${Field} label=${i18n('skills.id')} hint=${i18n('skills.idHint')}>
                    <input type="text" class="form-control" value=${skill.id} required pattern="[a-z0-9][a-z0-9_\\-]*"
                           autocomplete="off" placeholder="my-skill" onInput=${e => setSkill({ ...skill, id: e.target.value })} />
                <//>`}
                <${Field} label="SKILL.md" hint=${i18n('skills.contentHint')}>
                    <textarea class="form-control font-monospace" rows="22" spellcheck="false" value=${skill.content}
                              onInput=${e => setSkill({ ...skill, content: e.target.value })}></textarea>
                <//>
                <p class=${'small ' + (bytes > PIN_LIMIT ? 'text-warning-emphasis' : 'text-secondary')}>
                    ${i18n(bytes > PIN_LIMIT ? 'skills.sizeTooLarge' : 'skills.sizePinnable', { kb: (bytes / 1024).toFixed(1) })}</p>
                ${others.length > 0 && html`<p class="small text-secondary mb-0"><i class="bi bi-files"></i> ${i18n('skills.otherFiles')}
                    ${others.map((name, index) => html`${index ? ', ' : ' '}<code>${name}</code>`)}</p>`}
            <//>
        <//>`;
}

Pages.define(SkillEdit);
}
