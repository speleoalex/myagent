/** What a RangeField is told about its number. `ctx` is what the sentences
 *  read from other fields.
 *  @typedef {Object} RangeSpec
 *  @property {string} label
 *  @property {string} [hint] beside the label
 *  @property {string} [help] the longer explanation, folded
 *  @property {number} [min]
 *  @property {number} [max]
 *  @property {number} [step]
 *  @property {number[]} [steps] the only values the slider stops on, in place of min, max and step
 *  @property {boolean} [int]
 *  @property {number} [dflt] the default, which a page's "changed" count compares with
 *  @property {(v: number, ctx: Record<string, any>) => string} fmt the value, as the badge writes it
 *  @property {(v: number, ctx: Record<string, any>) => RangeSentence} describe what the value does
 *  @property {(ctx: Record<string, any>) => boolean} [mutedWhen] the value counts for nothing now
 *  @property {boolean} [nullable] may be left to inherit (null): the next four say how
 *  @property {number} [fallback] the value shown when the stored one is null
 *  @property {string} [toggle] the label of the box that stops inheriting
 *  @property {(ctx: Record<string, any>) => string} [fmtOff]
 *  @property {(ctx: Record<string, any>) => RangeSentence} [describeOff]
 */

/** The sentence under a RangeField, alone or with how to draw it.
 *  @typedef {string | { text: string, warn?: boolean, muted?: boolean }} RangeSentence */

/** A number that explains itself: a slider to pick it, a box that holds it,
 *  and a sentence under both saying what the value does.
 *
 *  The box, not the slider, owns the value. The server stores what it is sent
 *  and checks no range, so a stored value can sit off the slider's steps or
 *  outside its ends (a wake timeout of 86400). Such a value is added to the
 *  steps and the box's min and max widen to include it, otherwise the browser
 *  would refuse to submit the form and the slider would round the value away.
 *  @param {{ spec: RangeSpec, value: number | null, onChange: (value: number | null) => void,
 *            ctx?: Record<string, any> }} props */
function RangeField({ spec, value, onChange, ctx = {} }) {
    const first = useRef(value);
    const kept = useRef(value ?? spec.fallback);
    const on = value !== null && value !== undefined;
    const v = on ? value : kept.current;
    if (on) kept.current = value;

    let steps = null;
    if (spec.steps) {
        steps = spec.steps.slice();
        const stored = first.current;
        if (stored !== null && stored !== undefined && !steps.includes(stored)) steps.push(stored);
        steps.sort((a, b) => a - b);
    }
    const index = steps && steps.reduce((best, step, i) => Math.abs(step - v) < Math.abs(steps[best] - v) ? i : best, 0);
    const [lo, hi] = steps ? [0, steps.length - 1] : [Math.min(spec.min, v), Math.max(spec.max, v)];
    const position = steps ? index : v;

    const raw = on ? spec.describe(v, ctx) : spec.describeOff?.(ctx) || '';
    const { text, warn, muted } = typeof raw === 'string' ? { text: raw } : raw;
    const idle = !!spec.mutedWhen?.(ctx);
    const plain = !on || muted || idle;
    const parse = input => spec.int ? parseInt(input, 10) : parseFloat(input);
    const id = useRef('rf' + Math.random().toString(36).slice(2)).current;

    return html`<div class=${'range-field' + (on ? '' : ' rf-off') + (idle ? ' rf-idle' : '')}>
        ${spec.nullable && html`<label class="form-check mb-1">
            <input class="form-check-input" type="checkbox" checked=${on}
                   onChange=${e => onChange(e.target.checked ? kept.current : null)} />
            <span class="form-check-label small">${spec.toggle}</span>
        </label>`}
        <div class="rf-head">
            <label class="form-label mb-0" for=${id}>${spec.label}
                ${spec.hint && html` <small class="text-secondary">${spec.hint}</small>`}</label>
            <output class=${'badge rf-value ' + (plain ? 'bg-secondary-subtle text-secondary-emphasis' : 'bg-primary-subtle text-primary-emphasis')}>
                ${on ? spec.fmt(v, ctx) : spec.fmtOff?.(ctx)}</output>
        </div>
        <div class="rf-controls">
            <input type="range" class="form-range rf-range" min=${lo} max=${hi} step=${steps ? 1 : spec.step || (spec.int ? 1 : 0.05)}
                   value=${position} disabled=${!on} aria-label=${spec.label}
                   style=${{ '--rf-pct': `${((position - lo) / (hi - lo || 1) * 100).toFixed(2)}%` }}
                   onInput=${e => onChange(steps ? steps[+e.target.value] : parse(e.target.value))} />
            <input type="number" class="form-control form-control-sm rf-num" id=${id} value=${v} disabled=${!on}
                   min=${Math.min(spec.min, v)} max=${Math.max(spec.max, v)} step=${spec.int ? 1 : 'any'}
                   inputmode=${spec.int ? 'numeric' : 'decimal'}
                   onInput=${e => { const n = parse(e.target.value); if (Number.isFinite(n)) onChange(n); }}
                   onBlur=${e => { if (!Number.isFinite(parse(e.target.value))) e.target.value = v; }} />
        </div>
        <div class="rf-ends">
            <span>${spec.fmt(steps ? steps[0] : lo, ctx)}</span>
            <span>${spec.fmt(steps ? steps[steps.length - 1] : hi, ctx)}</span>
        </div>
        <div class=${'form-text rf-desc' + (warn ? ' text-warning-emphasis' : '')}>${text}</div>
        ${spec.help && html`<details class="rf-more">
            <summary class="small text-secondary"><i class="bi bi-question-circle"></i> ${i18n('field.what')}</summary>
            <div class="form-text mt-1">${spec.help}</div>
        </details>`}
    </div>`;
}

/** How the sentences and badges write numbers, in the page's language. */
const rangeFormat = {
    num: (v, digits = 2) => Number(v).toLocaleString(I18n.getDateLocale(), { maximumFractionDigits: digits }),
    int: v => rangeFormat.num(v, 0),
    // In the coarsest unit that stays exact: "90 s", "30 min", "24 h".
    seconds(v) {
        const n = Math.round(Number(v));
        if (n >= 3600 && n % 3600 === 0) return i18n('field.dur.h', { n: rangeFormat.int(n / 3600) });
        if (n >= 60 && n % 60 === 0) return i18n('field.dur.min', { n: rangeFormat.int(n / 60) });
        if (n >= 3600) return i18n('field.dur.h', { n: rangeFormat.num(n / 3600, 1) });
        return i18n('field.dur.s', { n: rangeFormat.int(n) });
    },
    // Decimal thousands: a compaction budget is typed as 4000, not 4096.
    tokens: v => Number(v) >= 1000 ? i18n('field.tok', { n: rangeFormat.num(Number(v) / 1000, 1) })
                                   : i18n('field.tokRaw', { n: rangeFormat.int(v) }),
    perHour: v => i18n('field.perHour', { n: rangeFormat.int(v) }),
};
