/* #/tools/skills/edit/<id> edits a skill; #/tools/skills/edit creates one.
 *
 * The whole SKILL.md in one box: it is the file people copy between
 * installs, and a form would hide it. The controls above it (who starts
 * the skill, the argument hint, the path it asks for) edit that same text, which stays the only
 * thing saved. Other files of the skill are only listed.
 */
'use strict';   // keeps the functions below local to this block
{
const NEW_SKILL = { id: '', content: '---\ndescription: \ntools: \n---\n\n# Title\n\n1. First step.\n2. Second step.\n' };
// A pinned skill rides in the agent's prompt every turn; the server refuses
// to pin one larger than this.
const PIN_LIMIT = 8 * 1024;
// ARGUMENT_PATH_KEY in server/app/skills.py.
const ARGUMENT_PATH = 'myagent/argument-path';

// The front matter as server/app/skills.py reads and writes it
// (split_front_matter, set_front_matter_key, _flag): `key: value` lines in
// the opening --- block, the last one winning, one pair of quotes dropped.
const FLAG_ON = ['true', 'yes', 'on', '1'];
const FLAG_OFF = ['false', 'no', 'off', '0'];

/** The value of `key`, '' when absent. Trailing spaces stay, so a field
 *  showing it can be typed into. */
function frontValue(text, key) {
    const lines = text.split('\n');
    let found = '';
    if (lines[0]?.trim() !== '---') return found;
    for (const line of lines.slice(1)) {
        if (line.trim() === '---') break;
        const at = line.indexOf(':');
        if (at < 1 || line.slice(0, at).trim().toLowerCase() !== key) continue;
        const raw = line.slice(at + 1).trimStart();
        const value = raw.trim();
        found = value.length > 1 && value[0] === value.at(-1) && `"'`.includes(value[0]) ? value.slice(1, -1) : raw;
    }
    return found;
}

function frontFlag(text, key, fallback) {
    const value = frontValue(text, key).trim().toLowerCase();
    return FLAG_ON.includes(value) ? true : FLAG_OFF.includes(value) ? false : fallback;
}

/** `text` with `key: value` in its front matter (a block is added when there
 *  is none), or without `key` when `value` is null. */
function withFrontValue(text, key, value) {
    const lines = text.split('\n');
    if (lines[0]?.trim() !== '---') return value === null ? text : `---\n${key}: ${value}\n---\n${text}`;
    let end = lines.findIndex((line, index) => index > 0 && line.trim() === '---');
    if (end < 0) end = lines.length;
    const head = lines.slice(1, end).filter(line => line.split(':')[0].trim().toLowerCase() !== key);
    if (value !== null) head.push(`${key}: ${value}`);
    return ['---', ...head, ...lines.slice(end)].join('\n');
}

/** `text` with `key` set under `metadata:`, where keys of MyAgent's own go, or
 *  removed when `value` is ''. frontValue reads it like any other. */
function withMetadata(text, key, value) {
    const lines = withFrontValue(text, key, null).split('\n');
    const end = lines[0].trim() === '---' ? lines.findIndex((line, index) => index > 0 && line.trim() === '---') : -1;
    const at = lines.findIndex((line, index) => index > 0 && index < end && line.trim() === 'metadata:');
    const indent = at > 0 ? /^\s*/.exec(lines[at + 1])[0] : '';
    if (!value) {
        if (at > 0 && !indent) lines.splice(at, 1);
    } else if (at > 0) {
        lines.splice(at + 1, 0, `${indent || '  '}${key}: ${value}`);
    } else {
        const block = ['metadata:', `  ${key}: ${value}`];
        if (end > 0) lines.splice(end, 0, ...block);
        else lines.unshift('---', ...block, '---');
    }
    return lines.join('\n');
}

/** Who starts a skill, from its two keys: both by default, or one of them.
 *  Both keys off at once leaves nobody, an option shown only then. */
const WHO = {
    both: { 'user-invocable': null, 'disable-model-invocation': null },
    agent: { 'user-invocable': 'false', 'disable-model-invocation': null },
    user: { 'user-invocable': null, 'disable-model-invocation': 'true' },
};
function whoStarts(text) {
    const user = frontFlag(text, 'user-invocable', true);
    const model = !frontFlag(text, 'disable-model-invocation', false);
    return user && model ? 'both' : user ? 'user' : model ? 'agent' : 'none';
}

function SkillEdit({ args }) {
    const [id] = args;
    const [stored, setStored] = useState();
    const [skill, setSkill] = useState();
    const [version, stay] = useStay();

    useLoadedForm({
        id, version, back: '#/tools/skills', notFound: 'skills.notFound',
        load: () => id ? App.api('GET', `/skills/${encodeURIComponent(id)}`) : { ...NEW_SKILL, files: [] },
        open: data => { setStored(data); setSkill({ id: data.id, content: data.content }); } });
    if (!skill) return html`<${FormPage} tabs=${TOOLS_TABS} loading />`;

    const path = `/skills/${encodeURIComponent(id)}`;
    const leave = () => {
        Pages.unsaved = false;
        location.hash = '#/tools/skills';
    };
    const stayHere = () => stay('#/tools/skills/edit/' + encodeURIComponent(id || skill.id.trim()));
    const run = (call, done, after = stayHere) => runApi(call, { done, after });
    const save = () => run(() => id ? App.api('PUT', path, { content: skill.content })
                                    : App.api('POST', '/skills', { id: skill.id.trim(), content: skill.content }), 'skills.saved');
    const reset = () => confirmThen({
        text: i18n('skills.confirmReset'), action: i18n('skills.reset'), danger: false,
        call: () => App.api('POST', `${path}/reset`), done: 'skills.resetDone', after: stayHere });
    const remove = () => confirmThen({
        text: i18n('skills.confirmDelete', { id }), call: () => App.api('DELETE', path),
        done: 'skills.deleted', after: leave });

    const edit = keys => setSkill({ ...skill, content: Object.entries(keys)
        .reduce((text, [key, value]) => withFrontValue(text, key, value), skill.content) });
    const who = whoStarts(skill.content);
    const name = skill.id.trim() || 'id';
    const bytes = new TextEncoder().encode(skill.content).length;
    const others = stored.files.filter(name => name !== 'SKILL.md');
    return html`<${FormPage} tabs=${TOOLS_TABS} title=${id ? html`${id} <span class="fs-6 align-middle">${skillBadges(stored)}</span>` : i18n('skills.newTitle')}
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
                <${Field} label=${i18n('skills.who')} hint=${i18n('skills.whoHint')}>
                    <select class="form-select" value=${who} onChange=${e => edit(WHO[e.target.value])}>
                        ${['both', 'agent', 'user'].map(key => html`<option value=${key}>
                            ${i18n('skills.who' + key[0].toUpperCase() + key.slice(1), { id: name })}</option>`)}
                        ${who === 'none' && html`<option value="none" disabled>${i18n('skills.whoNone')}</option>`}
                    </select>
                <//>
                ${who !== 'agent' && who !== 'none' && html`<${Field} label=${i18n('skills.argumentHint', { id: name })}
                        hint=${i18n('skills.argumentHintHelp')}>
                    <input type="text" class="form-control" value=${frontValue(skill.content, 'argument-hint')}
                           autocomplete="off" placeholder="[subnet]"
                           onInput=${e => edit({ 'argument-hint': e.target.value.trim() ? e.target.value : null })} />
                <//>
                <${Field} label=${i18n('skills.argumentPath', { id: name })} hint=${i18n('skills.argumentPathHelp')}>
                    <select class="form-select" value=${frontValue(skill.content, ARGUMENT_PATH).trim().toLowerCase()}
                            onChange=${e => setSkill({ ...skill, content: withMetadata(skill.content, ARGUMENT_PATH, e.target.value) })}>
                        ${['', 'folder', 'file', 'any'].map(kind => html`<option value=${kind}>${i18n('skills.argumentPath_' + (kind || 'none'))}</option>`)}
                    </select>
                <//>`}
                <${Field} label="SKILL.md" hint=${i18n('skills.contentHint')}>
                    <${CodeField} rows="22" language="markdown" value=${skill.content}
                                  onInput=${content => setSkill({ ...skill, content })} />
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
