/* What both the agent list and the agent form can do to one agent: show the
 * tree of what it can reach, and download it as a package. */

/** An agent and a tool as the API lists them: the fields read here, among many.
 *  @typedef {{ id: string, tools?: string[], callable_agents?: string[], enabled?: boolean, callable?: boolean,
 *              model_id?: string, [field: string]: any }} Agent
 *  @typedef {{ id: string, name: string, source?: string, [field: string]: any }} Tool */

// Deeper than this, the tree says so instead of going on.
const PREVIEW_DEPTH = 5;

/** The tools of one agent and, if it delegates, the agents it may call, each
 *  with its own contents. Follows the server's gate (_agent_can_call): the
 *  target must be enabled, callable, and in the caller's list. `path` is the
 *  chain of agents down to this one, which is how a cycle is seen.
 *  @param {{ agent: Agent, agentsById: Record<string, Agent>, toolsById: Record<string, Tool>, path: string[],
 *            depth: number }} props */
function AgentTree({ agent, agentsById, toolsById, path, depth }) {
    const grants = agent.tools || [];
    const items = grants.map(grant => {
        const group = /^(mcp:)?([A-Za-z0-9][A-Za-z0-9._-]*)\/\*$/.exec(grant);
        if (group) {
            return html`<li><i class=${'bi ' + (group[1] ? 'bi-plugin' : 'bi-folder2-open')}></i> <strong>${group[2]}</strong>
                <small class="text-secondary"> ${i18n(group[1] ? 'agents.mcpAllTools' : 'agents.catAllTools')}</small></li>`;
        }
        const tool = toolsById[grant];
        const icon = grant === 'call_agent' ? 'bi-diagram-3' : tool?.source === 'mcp' ? 'bi-plugin' : 'bi-gear-wide-connected';
        return html`<li><i class=${'bi ' + icon}></i> ${tool ? tool.name : grant} <small class="text-secondary">(${grant})</small></li>`;
    });
    let children = null;
    if (grants.includes('call_agent')) {
        const allow = agent.callable_agents || ['*'];
        const targets = Object.values(agentsById).filter(other => other.id !== agent.id && other.enabled !== false
            && other.callable !== false && (allow.includes('*') || allow.includes(other.id)));
        children = depth >= PREVIEW_DEPTH
            ? html`<li class="text-secondary"><i class="bi bi-info-circle"></i> ${i18n('agents.previewDepth')}</li>`
            : !targets.length
            ? html`<li class="text-secondary"><i class="bi bi-slash-circle"></i> ${i18n('agents.previewNoDelegate')}</li>`
            : targets.map(other => {
                const head = html`<i class="bi bi-robot"></i> ${App.agentName(other)} <small class="text-secondary">(${other.id})</small>`;
                if (path.includes(other.id)) return html`<li>${head} <span class="badge text-bg-secondary">${i18n('agents.previewCycle')}</span></li>`;
                return html`<li><details><summary>${head}</summary>
                    <${AgentTree} agent=${other} agentsById=${agentsById} toolsById=${toolsById}
                                  path=${[...path, other.id]} depth=${depth + 1} />
                </details></li>`;
            });
    }
    return html`<ul>${items.length ? items : html`<li class="text-secondary">${i18n('agents.noTools')}</li>`}${children}</ul>`;
}

/** Open the tree of `agent` in a dialog. `agent` may be the unsaved form:
 *  it replaces the stored one of the same id. `agents` and `tools` are asked
 *  of the server when the caller does not have them.
 *  @param {Agent} agent
 *  @param {Agent[]} [agents]
 *  @param {Tool[]} [tools] */
async function showAgentPreview(agent, agents, tools) {
    [agents, tools] = await Promise.all([agents || App.api('GET', '/agents').catch(() => []),
                                         tools || App.api('GET', '/tools').catch(() => [])]);
    const agentsById = Object.fromEntries(agents.map(other => [other.id, other]));
    agentsById[agent.id] = agent;
    const toolsById = Object.fromEntries(tools.map(tool => [tool.id, tool]));
    const dialog = document.createElement('dialog');
    dialog.className = 'confirm-dialog agent-preview';
    const close = () => {
        render(null, dialog);
        dialog.remove();
    };
    dialog.addEventListener('close', close);
    render(html`
        <div class="d-flex justify-content-between align-items-center gap-2 mb-2">
            <h5 class="mb-0"><i class="bi bi-diagram-3"></i> ${i18n('agents.previewTitle', { name: App.agentName(agent) })}</h5>
            <button type="button" class="btn-close" aria-label=${i18n('common.close')} onClick=${() => dialog.close()}></button>
        </div>
        <div class="agent-tree"><div class="agent-node">
            <div class="agent-node-head"><i class="bi bi-robot"></i> <strong>${App.agentName(agent)}</strong>
                ${agent.model_id && html` <span class="badge text-bg-secondary">${agent.model_id}</span>`}</div>
            <${AgentTree} agent=${agent} agentsById=${agentsById} toolsById=${toolsById} path=${[agent.id]} depth=${0} />
        </div></div>`, dialog);
    document.body.append(dialog);
    dialog.showModal();
}

/** Download the agent as one file. Through fetch and not a plain link: the
 *  request must carry the API key.
 *  @param {string} id */
async function exportAgent(id) {
    try {
        const answer = await fetch(App.apiUrl(`/agents/${encodeURIComponent(id)}/export`), { headers: App.authHeaders() });
        if (!answer.ok) throw new Error(App.errorText(await answer.text()) || `HTTP ${answer.status}`);
        const url = URL.createObjectURL(await answer.blob());
        const link = Object.assign(document.createElement('a'), { href: url, download: `myagent-${id}.tar.gz` });
        document.body.append(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
        App.toast(error.message, 'danger');
    }
}
