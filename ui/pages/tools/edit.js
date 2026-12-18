/* #/tools/edit/<id> edits a tool; #/tools/edit creates one.
 *
 * In view: name, description and the settings the tool declares (servers,
 * users, passwords), which is what a user comes here for. The code of the tool
 * (script, parameter schema, limits) is under Advanced, open when creating.
 * There is no on/off switch: a disabled tool vanishes from the tool list, and
 * an agent is given or denied a tool in its own form.
 */
'use strict';   // keeps the functions below local to this block
{
const NEW_TOOL = {
    id: '', name: '', description: '', category: '', timeout: 30, max_output: 10000, delivery: false,
    parameters: JSON.stringify({ type: 'object', properties: {}, required: [] }, null, 2),
    script: '#!/bin/bash\n# Read JSON from stdin\nINPUT=$(cat)\necho "Hello from tool"\n',
};

function ToolEdit({ args }) {
    const [id] = args;
    const [stored, setStored] = useState();
    const [tool, setTool] = useState();
    // The settings are kept apart: saving them alone must not turn a shipped
    // tool into a local copy, as saving the tool itself does.
    const [settings, setSettings] = useState(null);
    const [values, setValues] = useState({});
    const [version, stay] = useStay();
    // Existing groups, suggested when creating; the group is fixed afterwards.
    const [all] = useApi(id ? '' : '/tools');
    const set = patch => setTool(current => ({ ...current, ...patch }));

    useEffect(() => {
        if (!id) {
            setStored(NEW_TOOL);
            return setTool(NEW_TOOL);
        }
        const path = `/tools/${encodeURIComponent(id)}`;
        Promise.all([App.api('GET', path), App.api('GET', `${path}/source`).catch(() => ({ script: '' }))]).then(([data, source]) => {
            // System tools are code inside the server: only the settings
            // one declares are shown.
            if (data.internal && !(data.config || []).length) throw new Error();
            const loaded = { ...NEW_TOOL, ...data, category: data.category || '', script: source.script,
                             parameters: JSON.stringify(data.parameters || {}, null, 2) };
            setStored(loaded);
            setTool(loaded);
            if ((data.config || []).length) {
                App.api('GET', `${path}/config`).then(config => {
                    // Every field present, so typing then clearing one is no change.
                    const filled = Object.fromEntries(config.fields.map(field => [field.key, config.values[field.key] || '']));
                    setSettings({ ...config, values: filled });
                    setValues(filled);
                });
            }
        }).catch(() => {
            App.toast(i18n('tools.notFound'), 'danger');
            location.hash = '#/tools';
        });
    }, [id, version]);
    if (!tool) return html`<${FormPage} tabs=${TOOLS_TABS} loading />`;

    const toolChanged = JSON.stringify(tool) !== JSON.stringify(stored);
    const settingsChanged = !!settings && JSON.stringify(values) !== JSON.stringify(settings.values);
    const url = '#/tools/edit/' + encodeURIComponent(id || tool.id.trim());
    const leave = () => {
        Pages.unsaved = false;
        location.hash = '#/tools';
    };
    const save = async () => {
        let parameters;
        try {
            parameters = JSON.parse(tool.parameters || '{}');
        } catch (error) {
            return App.toast(i18n('tools.invalidParams'), 'danger');
        }
        const data = {
            name: tool.name.trim(), description: tool.description.trim(), parameters, script: tool.script,
            timeout: tool.timeout, max_output: tool.max_output, delivery: tool.delivery,
        };
        const path = `/tools/${encodeURIComponent(id)}`;
        try {
            if (!id) await App.api('POST', '/tools', { ...data, id: tool.id.trim(), category: tool.category.trim() || null });
            if (id && toolChanged) await App.api('PUT', path, data);
            if (settingsChanged) await App.api('PUT', `${path}/config`, values);
            App.toast(i18n(toolChanged || !id ? 'tools.saved' : 'tools.settingsSaved'));
            stay(url);
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const act = async (text, action, method, path, done, after) => {
        if (!await confirmDialog({ text, action, danger: method === 'DELETE' })) return;
        try {
            await App.api(method, `/tools/${encodeURIComponent(id)}${path}`);
            App.toast(i18n(done));
            after();
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };

    const categories = [...new Set((all || []).map(other => other.category).filter(Boolean))].sort();
    const changed = [tool.timeout !== NEW_TOOL.timeout, tool.max_output !== NEW_TOOL.max_output, tool.delivery].filter(Boolean).length;
    const number = key => e => set({ [key]: parseInt(e.target.value, 10) || NEW_TOOL[key] });
    const advanced = html`
        <${Field} label=${i18n('common.id')}>
            <input type="text" class="form-control" value=${tool.id} readonly=${!!id} required pattern="[a-z0-9_\\-]+"
                   onInput=${e => set({ id: e.target.value })} />
        <//>
        <${Field} label=${i18n('tools.categoryLabel')} hint=${i18n('tools.categoryHint')}>
            <input type="text" class="form-control" value=${tool.category} readonly=${!!id} list="tool-categories"
                   pattern="[A-Za-z0-9][A-Za-z0-9._\\-]*" onInput=${e => set({ category: e.target.value })} />
            <datalist id="tool-categories">${categories.map(name => html`<option value=${name} />`)}</datalist>
        <//>
        <${Field} label=${i18n('tools.scriptLabel')} hint=${i18n('tools.scriptHint')}>
            <${CodeField} rows="14" tabs value=${tool.script} onInput=${script => set({ script })} />
        <//>
        <${Field} label=${i18n('tools.parametersLabel')} hint=${i18n('tools.parametersHint')}>
            <${CodeField} rows="8" language="json" value=${tool.parameters} onInput=${parameters => set({ parameters })} />
        <//>
        <div class="row g-2">
            <${Field} class="col-6 mb-3" label=${i18n('tools.timeout')}>
                <input type="number" class="form-control" min="1" max="300" value=${tool.timeout} onChange=${number('timeout')} />
            <//>
            <${Field} class="col-6 mb-3" label=${i18n('tools.maxOutput')}>
                <input type="number" class="form-control" min="100" max="100000" value=${tool.max_output} onChange=${number('max_output')} />
            <//>
        </div>
        <${Switch} label=${i18n('tools.delivery')} hint=${i18n('tools.deliveryHint')}
                   checked=${tool.delivery} onChange=${delivery => set({ delivery })} />`;

    return html`<${FormPage} tabs=${TOOLS_TABS} title=${id ? stored.name : i18n('tools.newTitle')} back="#/tools"
            dirty=${toolChanged || settingsChanged} onSave=${save} saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            actions=${[
                stored.has_override && { label: i18n('tools.reset'), icon: 'bi-arrow-counterclockwise',
                    onClick: () => act(i18n('tools.confirmReset'), i18n('tools.reset'), 'POST', '/reset', 'tools.resetDone', () => stay(url)) },
                id && stored.origin !== 'native' && { label: i18n('common.delete'), icon: 'bi-trash', danger: true,
                    onClick: () => act(i18n('tools.confirmDelete', { name: stored.name }), i18n('common.delete'), 'DELETE', '', 'tools.deleted', leave) },
            ]}>
            ${(stored.internal || stored.origin === 'native') && html`<div class="alert alert-secondary mt-3 mb-0 small">
                <i class="bi bi-box-seam"></i> ${i18n(stored.internal ? 'tools.systemNotice'
                    : stored.modified ? 'tools.nativeModifiedNotice' : 'tools.nativeNotice')}</div>`}
            ${stored.internal ? html`<p class="mt-3">${stored.description}</p>`
            : html`<${Section} advanced=${advanced} changed=${changed} open=${!id}>
                <${Field} label=${i18n('common.name')}>
                    <input type="text" class="form-control" value=${tool.name} required
                           onInput=${e => set({ name: e.target.value, ...(!id && { id: App.slugify(e.target.value).replace(/-/g, '_') }) })} />
                <//>
                <${Field} label=${i18n('common.description')} hint=${i18n('tools.descriptionHint')}>
                    <textarea class="form-control" rows="3" value=${tool.description}
                              onInput=${e => set({ description: e.target.value })}></textarea>
                <//>
            <//>`}
            ${settings && html`<${Section} icon="bi-gear" title=${i18n('tools.settingsTitle')}>
                <p class="form-text mt-0">${i18n('tools.settingsHint')}</p>
                ${settings.fields.map(field => html`<${Field} key=${field.key} label=${field.label} hint=${field.description}>
                    ${field.secret
                        ? html`<${SecretField} value=${values[field.key]} onInput=${value => setValues({ ...values, [field.key]: value })} />`
                        : html`<input type="text" class="form-control" value=${values[field.key]} autocomplete="off"
                                      onInput=${e => setValues({ ...values, [field.key]: e.target.value })} />`}
                <//>`)}
            <//>`}
        <//>`;
}

Pages.define(ToolEdit);
}
