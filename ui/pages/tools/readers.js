/* #/tools/readers — the readers of the file_read tool, one per file format
 * (docs/READERS.md). Listed, not edited here: a reader is code, written by
 * hand, by MyAgent Manager or by an add-on. Yours can be deleted, which gives
 * their files back to the built-in readers.
 */
'use strict';

/** A reader as GET /api/readers lists it.
 *  @typedef {Object} Reader
 *  @property {string} id the folder name
 *  @property {string} name
 *  @property {string} description
 *  @property {string[]} programs what it needs installed, as its reader.json says
 *  @property {string[]} extensions the ones it reads
 *  @property {Object<string, string>} taken the ones it lists but another reader reads
 *  @property {'user' | 'bundled'} layer
 *  @property {boolean} overrides a reader of the user with a built-in one's name
 *  @property {string} addon the add-on that installed it, or ''
 */

// The functions below stay local to this block.
{
/** The extensions another reader took from `reader`, by that reader.
 *  @param {Reader} reader
 *  @returns {Object<string, string[]>} */
function takenBy(reader) {
    /** @type {Object<string, string[]>} */
    const found = {};
    for (const [ext, by] of Object.entries(reader.taken)) (found[by] ||= []).push(ext);
    return found;
}

function Readers() {
    const [data, reload, failed] = useApi('/readers');
    const dir = data ? data.dir : '~/myagent/readers';

    const remove = async (/** @type {Reader} */ reader) => {
        if (!await confirmDialog({ text: i18n('readers.confirmDelete', { id: reader.id }),
                                   action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/readers/${encodeURIComponent(reader.id)}`);
            App.toast(i18n('readers.deleted'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };

    const row = (/** @type {Reader} */ reader) => ({
        key: reader.id, title: reader.name,
        badges: html`
            ${reader.overrides && html`<${Badge} tone="warning">${i18n('readers.replaces')}<//>`}
            ${reader.addon && html`<${Badge} tone="light">${i18n('readers.fromAddon', { id: reader.addon })}<//>`}`,
        group: reader.layer === 'user' ? 'custom' : 'builtin',
        detail: [reader.description,
                 reader.extensions.length && i18n('readers.reads', { ext: reader.extensions.join(' ') }),
                 ...Object.entries(takenBy(reader)).map(([by, exts]) => i18n('readers.taken', { ext: exts.join(' '), reader: by })),
                 reader.programs.length && i18n('readers.uses', { programs: reader.programs.join('; ') })]
            .filter(Boolean).join(' · '),
        actions: reader.layer === 'user'
            ? [{ label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: () => remove(reader) }] : [],
    });

    return html`<${List} tabs=${TOOLS_TABS}
        rows=${data === undefined ? undefined : ((data && data.readers) || []).map(row)}
        error=${failed && i18n('readers.loadError')} hint=${i18n('readers.intro', { dir })}
        groups=${[['custom', i18n('readers.sectionCustom'), i18n('readers.sectionCustomHint', { dir })],
                  ['builtin', i18n('readers.sectionBuiltin'), i18n('readers.sectionBuiltinHint')]]} />`;
}

Pages.define(Readers);
}
