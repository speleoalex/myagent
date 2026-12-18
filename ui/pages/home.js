/* The home page, and what any URL no page answers falls back to: what runs
 * on its own, then the agents to talk to, each showing whether it is working
 * right now, and last the card that makes a new one. */
{
/** One fact about the system, as a link to where it is managed or watched. */
const Tile = ({ href, icon, tone, value, label, children }) => html`
    <a href=${href} class="home-stat">
        <span class=${`home-stat-icon bg-${tone}-subtle text-${tone}-emphasis`}><i class=${icon} aria-hidden="true"></i></span>
        <span class="agent-card-text me-auto">
            <span class="home-stat-value">${value}</span>
            <span class="home-stat-label">${label}</span>
        </span>
        ${children}
    </a>`;

/** The one thing the tiles can't say: will a message get an answer? Nothing
 *  is drawn when all is well: this page is seen constantly, and a permanent
 *  green banner is noise. Driven strictly off `ready === false`, never off
 *  how many models happen to be configured. */
function Readiness({ ready }) {
    if (ready?.ready === false) return html`
        <div class="alert alert-warning">
            <strong>${i18n('home.notReady')}</strong>
            <div class="small mt-1">${ready.detail}</div>
            <div class="mt-2">
                <a href="#/models" class="btn btn-sm btn-warning">${i18n('home.notReadyModels')}</a>
                ${' '}<a href="#/settings/models" class="btn btn-sm btn-outline-secondary">${i18n('nav.settings')}</a>
            </div>
        </div>`;
    return ready?.auto && html`
        <div class="alert alert-secondary small">
            ${i18n('home.autoModel', { model: ready.model || '' })}
            ${' '}<a href="#/settings/models">${i18n('home.autoModelFix')}</a>
        </div>`;
}

// A moving icon means work in flight, and only that: whatever is idle gets a
// still one.
const SPINNER = 'spinner-border spinner-border-sm';

/** What a turn in flight is, in words (GET /system/activity). */
const turnLabel = (turn) => turn.kind === 'channel' && turn.source
    ? i18n('home.workingOn', { source: turn.source })
    : i18n('home.working.' + turn.kind);

/** An agent, as one big link into the chat with it (pages/chat.js: the
 *  current chat when it is theirs, a new one otherwise). What it is doing now
 *  is an icon over its picture, never a line of its own: a line that comes and
 *  goes would move the cards under the pointer. */
const AgentCard = ({ agent, chatting, turns }) => html`
    <div class="col-12 col-sm-6 col-lg-4">
        <a href=${'#/chat/' + encodeURIComponent(agent.id)}
           class=${'card h-100 home-agent text-decoration-none' + (chatting ? ' border-primary' : '')}>
            <div class="card-body d-flex gap-3">
                <span class="home-agent-picture">
                    <img class="agent-avatar agent-avatar-lg" src=${App.avatarUrl(agent)} alt="" />
                    ${turns.length > 0 && html`<span class="home-agent-working" title=${turns.map(turnLabel).join(', ')}>
                        <span class=${SPINNER} aria-hidden="true"></span>
                        <span class="visually-hidden">${turns.map(turnLabel).join(', ')}</span>
                    </span>`}
                </span>
                <div class="agent-card-text">
                    <div class="fw-semibold mb-1">${App.agentName(agent)}${agent.live && agentBadge('live')}</div>
                    ${agent.description && html`<div class="small text-secondary home-agent-desc">${I18n.native(agent.description)}</div>`}
                </div>
            </div>
            ${chatting && html`<div class="card-footer bg-transparent border-0 pt-0 text-end">
                <span class="badge text-bg-primary"><i class="bi bi-chat-text"></i> ${i18n('home.chatInProgress')}</span>
            </div>`}
        </a>
    </div>`;

function Home() {
    // Each answer on its own: a request that fails empties its own panel and
    // leaves the rest of the page standing.
    const [agents] = useApi('/agents?selectable=true');
    const [tasks] = useApi('/tasks');
    const [ready] = useApi('/system/ready');
    const [current] = useApi('/sessions/current');
    // Polled, because a turn starts from anywhere (a channel, a wake, a job)
    // and nothing pushes it. A failed poll shows nothing: a stale "working"
    // would be a lie.
    const [activity, reloadActivity] = useApi('/system/activity');
    useInterval(reloadActivity, 4000);
    if (agents === undefined) return html`<div class="text-center mt-5"><span class="spinner-border"></span></div>`;

    const turns = activity || [];
    const byId = Object.fromEntries((agents || []).map(agent => [agent.id, agent]));
    // The agent whose card goes back to the chat in progress: the same rule
    // pages/chat.js applies to #/chat/<agent>. An empty chat is no chat to
    // continue, and one in auto mode is nobody's.
    const chatAgent = current && !current.agent_auto && (current.messages || []).length
        ? current.agent_id : '';
    const live = (agents || []).filter(agent => agent.live);
    const nextTask = (tasks || []).filter(task => task.enabled !== false && task.next_at)
        .sort((x, y) => x.next_at.localeCompare(y.next_at))[0];
    const nextAgent = nextTask && byId[nextTask.agent_id];

    // Autonomous agents first: they work on their own, and their card is
    // where that shows. Then the ones that really delegate (call_agent and
    // someone to call): they reach every other agent. Last, the agents no
    // other agent may call (Tool Manager, Agent Manager): picked on purpose,
    // to configure. An autonomous agent is often kept out of delegation too,
    // which is why `live` is tested before `callable`.
    const delegates = (agent) => (agent.tools || []).includes('call_agent')
        && (agent.callable_agents || []).length > 0;
    const rank = (agent) => agent.live ? 0 : delegates(agent) ? 1 : agent.callable === false ? 3 : 2;
    const sorted = [...(agents || [])].sort((x, y) => rank(x) - rank(y)
        || App.agentName(x).localeCompare(App.agentName(y)));

    // The tasks tile is always drawn: it is the way into the tasks, so it
    // cannot wait for one to exist, and a tile that shows up late would push
    // the cards down under the pointer.
    return html`<div class="home-wrap mx-auto mt-3">
        <${Readiness} ready=${ready} />
        <div class="home-status">
            ${live.length > 0 && html`
                <${Tile} href="#/agents" tone="success" value=${live.length} label=${i18n('home.liveAgents')}
                         icon=${live.some(agent => turns.some(turn => turn.agent_id === agent.id)) ? SPINNER : 'bi bi-broadcast'}>
                    <span class="home-stat-avatars">${live.slice(0, 4).map(agent => html`
                        <img class="agent-avatar" key=${agent.id} src=${App.avatarUrl(agent)} alt="" title=${App.agentName(agent)} />`)}</span>
                <//>`}
            <${Tile} href="#/tasks" tone="primary"
                     icon=${turns.some(turn => turn.kind === 'task') ? SPINNER : 'bi bi-calendar-event'}
                     value=${nextTask ? formatWhen(nextTask.next_at) : tasks ? i18n('home.noTasks') : '—'}
                     label=${nextTask ? i18n('home.nextRun') + (nextAgent ? ' · ' + App.agentName(nextAgent) : '')
                                      : i18n('nav.tasks')} />
        </div>
        <h2 class="h5 mt-4 mb-3">${i18n('home.agents')}</h2>
        <div class="row g-3">
            ${sorted.map(agent => html`
                <${AgentCard} key=${agent.id} agent=${agent} chatting=${agent.id === chatAgent}
                              turns=${turns.filter(turn => turn.agent_id === agent.id)} />`)}
            <div class="col-12 col-sm-6 col-lg-4" key="+">
                <a href="#/agents/edit" class="card h-100 home-agent home-add text-decoration-none">
                    <i class="bi bi-plus-lg" aria-hidden="true"></i> ${i18n('agents.new')}
                </a>
            </div>
        </div>
    </div>`;
}

Pages.define(Home);
}
