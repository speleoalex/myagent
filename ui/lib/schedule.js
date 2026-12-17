/* A task's schedule, between the cron the server stores and the controls a
 * person uses. Nobody is asked to write cron: each preset builds the
 * expression from a friendly control and recognizes it again, so a task
 * reopens in the preset it was made with. An expression no preset matches
 * (hand-written, or written by an agent) opens as raw cron, never rewritten.
 */
const SCHEDULE_PRESETS = {
    minutes: { build: v => `*/${v.n} * * * *`, pattern: /^\*\/(\d+) \* \* \* \*$/, read: m => ({ n: +m[1] }) },
    // Every hour is written "m * * * *", the way a person (and the
    // self-check's default schedule) writes it, not "m */1 * * *".
    hours: {
        build: v => `${v.m} ${v.n === 1 ? '*' : '*/' + v.n} * * *`,
        pattern: /^(\d+) (?:\*|\*\/(\d+)) \* \* \*$/,
        read: m => ({ m: +m[1], n: +(m[2] || 1) }),
    },
    daily: { build: v => `${v.mm} ${v.hh} * * *`, pattern: /^(\d+) (\d+) \* \* \*$/, read: m => ({ mm: +m[1], hh: +m[2] }) },
    weekly: {
        build: v => `${v.mm} ${v.hh} * * ${v.days.join(',')}`,
        pattern: /^(\d+) (\d+) \* \* ([0-6](?:,[0-6])*)$/,
        read: m => ({ mm: +m[1], hh: +m[2], days: m[3].split(',').map(Number) }),
    },
};

/** { mode, values } for a task: which preset its cron is, or 'once' / 'cron'. */
function readSchedule(task) {
    if (!task.cron) return { mode: 'once', values: {} };
    for (const [mode, preset] of Object.entries(SCHEDULE_PRESETS)) {
        const match = task.cron.match(preset.pattern);
        if (match) return { mode, values: preset.read(match) };
    }
    return { mode: 'cron', values: {} };
}

const clockTime = (hh, mm) => `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`;

/** A schedule in words: a list must be readable without decoding cron. */
function describeSchedule(task) {
    const { mode, values } = readSchedule(task);
    if (mode === 'once') return i18n('tasks.once');
    if (mode === 'minutes') return i18n('tasks.everyNMin', { n: values.n });
    if (mode === 'hours') return values.n === 1 ? i18n('tasks.everyHour') : i18n('tasks.everyNHours', { n: values.n });
    if (mode === 'daily') return i18n('tasks.daily', { time: clockTime(values.hh, values.mm) });
    if (mode === 'weekly') {
        return i18n('tasks.weekly', {
            days: values.days.map(day => i18n(`tasks.day.${day}`)).join(', '),
            time: clockTime(values.hh, values.mm),
        });
    }
    return i18n('tasks.cronSchedule', { cron: task.cron });
}

/** What a task is called in a list: its prompt, or for the agent's self-check
 *  (Task.kind introspection, the "Autonomous" switch) that name first, since
 *  its prompt is usually empty, or for a task that only sends what its check
 *  prints, the check. */
function taskTitle(task) {
    if (task.kind === 'introspection') return i18n('tasks.selfCheck') + (task.prompt ? ': ' + task.prompt : '');
    if (task.prompt || !task.check) return task.prompt;
    return i18n('tasks.checkTitle', { check: [task.check.tool, JSON.stringify(task.check.args || {})].join(' ') });
}
