/* What the agent form (pages/agents/edit.js) stores and how it draws its
 * sliders: the stored agent as the form edits it and back, and the sentences
 * of every slider. No state here, only rules: the page holds the draft.
 */

const DELEGATION_TOOLS = ['call_agent', 'recall_delegation'];
const HIDDEN_IDS = [...DELEGATION_TOOLS, 'activate_tools'];
// Moved out of the list into their own box. Never stored as `group/*`: a
// wildcard grows with the folder, and a tool added to self_management later
// must not reach an agent nobody gave it to.
const BOXED = ['messaging', 'autonomy', 'self_management'];
const AUTO_DEFAULTS = { max_wakes_per_hour: 12, max_consecutive_errors: 5, wake_timeout_s: 600, notify_to: '' };
const NEW_AGENT = {
    id: '', name: '', description: '', model_id: 'default', system_prompt: '', tools: [], skills: [], folder: null,
    lazy_tools: false, sandbox: false, device_tools: false, sticky_tools_share: 10, date_in_prompt: false, time_in_prompt: false, timezone: '',
    max_iterations: 10, max_tool_calls: 5, temperature: 0.7, response_temperature: null, reasoning: null, enabled: true,
    // A new agent delegates to nobody until told to.
    callable: true, callable_agents: [], memory_enabled: false, memory_threshold: 4000, memory_share: 15,
    history_share: 35, schedule_others: false, background_jobs: false, autonomous: null,
};

/** The stored agent as the form edits it. */
function agentToForm(agent, tools) {
    const ids = category => tools.filter(tool => tool.category === category).map(tool => tool.id);
    // A boxed group stored as a wildcard is opened into its tools: each of
    // them is a separate choice in its box.
    const grants = (agent.tools || []).flatMap(grant => BOXED.includes(grant.slice(0, -2)) && grant.endsWith('/*') ? ids(grant.slice(0, -2)) : [grant]);
    const memory = ['memory/*', ...ids('memory')];
    const callable = agent.callable_agents || ['*'];
    return {
        ...NEW_AGENT, ...agent,
        model_id: agent.model_id || 'default',
        picked: [...new Set(grants.filter(grant => !HIDDEN_IDS.includes(grant) && !memory.includes(grant)))],
        // Read off the grant, not off callable_agents: that list defaults to
        // ["*"] and an agent file may omit it.
        delegate: grants.includes('call_agent'),
        callableAll: callable.includes('*'), callableList: callable.filter(id => id !== '*'),
        folderOn: !!agent.folder?.path, folderPath: agent.folder?.path || '',
        auto: { ...AUTO_DEFAULTS, ...agent.autonomous },
    };
}

/** The form as the server stores it. */
function formToAgent(form) {
    const { picked, delegate, callableAll, callableList, folderOn, folderPath, auto, folder_missing, skill_warnings, live, autonomous_on, ...agent } = form;
    const autoDefault = Object.keys(AUTO_DEFAULTS).every(key => auto[key] === AUTO_DEFAULTS[key]);
    const tools = [...new Set([...picked, ...(form.memory_enabled ? ['memory/*'] : []), ...(delegate ? DELEGATION_TOOLS : [])])];
    return {
        ...agent, id: form.id.trim(), name: form.name.trim(), description: form.description.trim(), timezone: form.timezone.trim(),
        tools,
        // A round usually carries one tool call: fewer rounds than calls would
        // leave part of the budget unusable, and the server refuses the pair.
        max_iterations: tools.length && form.max_iterations < form.max_tool_calls ? form.max_tool_calls : form.max_iterations,
        callable_agents: callableAll ? ['*'] : callableList,
        folder: folderOn && folderPath.trim() ? { ...form.folder, path: folderPath.trim(), index_ocr: !!form.folder?.index_ocr } : null,
        // null = every autonomy setting at its default.
        autonomous: autoDefault ? null : { ...auto, notify_to: auto.notify_to.trim() },
    };
}

// The sliders: their sentences, ends and steps.
function agentSpecs() {
    const F = rangeFormat;
    const K = 'agents.f.';
    const room = (pct, c) => c.room ? ' ' + i18n(K + 'share.room', { model: c.room.model_name, window: formatTokens(c.room.window),
                                                                     n: F.tokens(Math.floor(c.room.fit * pct / 100)) }) : '';
    return {
        max_iterations: {
            int: true, dflt: 10, min: 1, max: 50, steps: [1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 50],
            label: i18n('agents.maxIterations'), help: i18n(K + 'maxiter.help'), fmt: F.int,
            describe: (v, c) => {
                const text = i18n(K + (v <= 1 ? 'maxiter.b.one' : v <= 3 ? 'maxiter.b.low' : v <= 10 ? 'maxiter.b.mid' : 'maxiter.b.high'), { n: F.int(v) });
                if (!c.toolCount || v >= c.maxTools) return { text, warn: v <= 1 };
                return { text: text + ' ' + i18n(K + 'maxiter.b.shadowed', { n: F.int(v), m: F.int(c.maxTools) }), warn: true };
            },
        },
        max_tool_calls: {
            int: true, dflt: 5, min: 1, max: 50, steps: [1, 2, 3, 5, 8, 12, 20, 30, 50],
            label: i18n('agents.maxToolCalls'), help: i18n(K + 'maxtools.help'), fmt: F.int,
            describe: v => i18n(K + (v <= 1 ? 'maxtools.b.one' : v <= 5 ? 'maxtools.b.low' : v <= 12 ? 'maxtools.b.mid' : 'maxtools.b.high'), { n: F.int(v) }),
        },
        temperature: {
            dflt: 0.7, min: 0, max: 2, step: 0.05, label: i18n('agents.temperature'), hint: i18n('agents.temperatureHint'),
            help: i18n(K + 'temp.help'), fmt: v => F.num(v),
            describe: v => v === 0 ? i18n(K + 'temp.b.zero')
                : v > 1.2 ? { text: i18n(K + 'temp.b.wild', { v: F.num(v) }), warn: true }
                : i18n(K + (v <= 0.3 ? 'temp.b.low' : v <= 0.8 ? 'temp.b.mid' : 'temp.b.high'), { v: F.num(v) }),
        },
        // null = the temperature above, then the model's, then the provider's.
        response_temperature: {
            nullable: true, fallback: 0.4, dflt: 0.4, min: 0, max: 2, step: 0.05,
            label: i18n('agents.respTemperature'), hint: i18n('agents.respTemperatureHint'), toggle: i18n(K + 'respTemp.toggle'),
            help: i18n(K + 'respTemp.help'), fmt: v => F.num(v),
            fmtOff: c => i18n(K + 'respTemp.badgeOff', { v: F.num(c.temp) }),
            describeOff: c => ({ text: i18n(K + 'respTemp.b.off', { v: F.num(c.temp) }), muted: true }),
            // A model that calls tools as text gets this on every reply after
            // the first results; a native tool caller sees it only in the
            // final answer.
            describe: (v, c) => i18n(K + (v <= 0.3 ? 'respTemp.b.low' : v <= 0.7 ? 'respTemp.b.mid' : 'respTemp.b.high'), { v: F.num(v) })
                + (c.model ? ' ' + i18n(K + (c.model.text_tools ? 'respTemp.noteText' : 'respTemp.noteNative'), { model: c.model.name }) : ''),
        },
        memory_threshold: {
            int: true, dflt: 4000, min: 200, max: 64000, steps: [1000, 2000, 3000, 4000, 6000, 8000, 12000, 16000, 24000, 32000, 48000, 64000],
            label: i18n('agents.memoryThreshold'), help: i18n(K + 'memthreshold.help'), fmt: F.tokens,
            describe: (v, c) => {
                // The same rule as AgentExecutor.compaction_threshold.
                const quota = c.room && Math.floor(c.room.fit * c.histShare / 100);
                if (quota && quota < v) {
                    return i18n(K + 'memthreshold.b.byShare', { model: c.room.model_name, window: formatTokens(c.room.window), q: F.tokens(quota), v: F.tokens(v) });
                }
                const args = { v: F.tokens(v), half: F.tokens(Math.max(1, Math.floor(v / 2))) };
                return v > 24000 ? { text: i18n(K + 'memthreshold.b.huge', args), warn: true }
                    : i18n(K + (v <= 2000 ? 'memthreshold.b.low' : v <= 8000 ? 'memthreshold.b.mid' : 'memthreshold.b.high'), args);
            },
        },
        memory_share: {
            int: true, dflt: 15, min: 0, max: 60, step: 5, label: i18n('agents.memoryShare'), help: i18n(K + 'memshare.help'),
            fmt: v => F.int(v) + ' %',
            describe: (v, c) => v === 0 ? { text: i18n(K + 'memshare.b.zero'), warn: true } : i18n(K + 'memshare.b.on', { v: F.int(v) }) + room(v, c),
        },
        history_share: {
            int: true, dflt: 35, min: 5, max: 80, step: 5, label: i18n('agents.historyShare'), help: i18n(K + 'histshare.help'),
            fmt: v => F.int(v) + ' %',
            describe: (v, c) => {
                const sum = v + (c.memoryOn ? c.memShare : 0);
                return sum > 70 ? { text: i18n(K + 'histshare.b.crowded', { sum: F.int(sum), rest: F.int(100 - sum) }), warn: true }
                    : i18n(K + 'histshare.b.on', { v: F.int(v) }) + room(v, c);
            },
        },
        sticky_tools_share: {
            int: true, dflt: 10, min: 0, max: 50, step: 5, label: i18n('agents.stickyShare'), help: i18n(K + 'stickyshare.help'),
            fmt: v => F.int(v) + ' %',
            describe: (v, c) => v === 0 ? { text: i18n(K + 'stickyshare.b.zero'), muted: true } : i18n(K + 'stickyshare.b.on', { v: F.int(v) }) + room(v, c),
        },
        max_wakes_per_hour: {
            int: true, dflt: 12, min: 1, max: 120, steps: [1, 2, 3, 4, 6, 12, 20, 30, 60, 120], label: i18n('agents.autoMaxWakes'),
            help: i18n(K + 'maxwakes.help'), fmt: F.perHour,
            // The ceiling, i.e. the shortest interval a recurring task can keep.
            describe: v => i18n(K + 'maxwakes.b.cap', { n: F.int(v), r: F.seconds(Math.ceil(3600 / v)) }),
        },
        max_consecutive_errors: {
            // 0 would pause on the first failure, so the slider starts at 1; a
            // stored 0 is still shown, with a sentence that says so.
            int: true, dflt: 5, min: 1, max: 20, steps: [1, 2, 3, 5, 8, 10, 20], label: i18n('agents.autoMaxErrors'),
            help: i18n(K + 'maxerrors.help'), fmt: F.int,
            describe: v => v <= 0 ? { text: i18n(K + 'maxerrors.b.zero'), warn: true }
                : i18n(K + (v === 1 ? 'maxerrors.b.one' : v <= 5 ? 'maxerrors.b.mid' : 'maxerrors.b.high'), { n: F.int(v) }),
        },
        wake_timeout_s: {
            int: true, dflt: 600, min: 30, max: 3600, steps: [60, 120, 300, 600, 900, 1800, 3600], label: i18n('agents.autoTimeout'),
            help: i18n(K + 'timeout.help'), fmt: F.seconds,
            describe: (v, c) => v < 600 ? { text: i18n(K + 'timeout.b.low', { v: F.seconds(v), it: F.int(c.maxIter) }), warn: true }
                : v <= 1800 ? i18n(K + 'timeout.b.mid', { v: F.seconds(v) }) : i18n(K + 'timeout.b.high', { v: F.seconds(v), e: F.int(c.maxErrors) }),
        },
    };
}
