'use strict';
/** A textarea for code, coloured as it is typed.
 *
 *  The textarea stays the real control: its text is transparent and a <pre>
 *  behind it, with the same box, font and wrapping, shows the coloured copy.
 *  Undo, selection, the phone keyboard and the form all keep working as on a
 *  plain field, which an editor library would have to rebuild. The cost is
 *  that both boxes must lay text out the same way (style.css, .code-field).
 *
 *  `language`: 'json', 'markdown', or omitted for a tool script, whose
 *  shebang says which interpreter runs it. `tabs`: Tab writes four spaces
 *  instead of leaving the field. */
const CodeField = (() => {
const KEYWORDS = {
    python: 'and as assert async await break class continue def del elif else except False finally for from global if import in is lambda None nonlocal not or pass raise return True try while with yield',
    bash: 'case do done elif else esac exit fi for function if in local read return set shift then until while',
    javascript: 'async await break case catch class const continue default delete do else export false for function if import in instanceof let new null of return switch this throw true try typeof undefined var while yield',
};
const words = list => `\\b(?:${list.replace(/ /g, '|')})\\b`;
const STRINGS = `"(?:\\\\.|[^"\\\\\\n])*"?|'(?:\\\\.|[^'\\\\\\n])*'?`;
const NUMBER = '\\b\\d+(?:\\.\\d+)?\\b';

// Each rule is [class, regex source without capturing groups]; the first
// that matches at a position wins, so the order is the precedence.
const RULES = {
    python: [
        ['comment', '#.*'],
        ['string', `"""[\\s\\S]*?(?:"""|$(?![\\s\\S]))|'''[\\s\\S]*?(?:'''|$(?![\\s\\S]))|${STRINGS}`],
        ['keyword', words(KEYWORDS.python)],
        ['number', NUMBER],
    ],
    bash: [
        // '#' opens a comment only at the start of a word: $# and ${#x} do not.
        ['comment', '(?<![^\\s;|&(])#.*'],
        ['string', STRINGS],
        ['variable', '\\$\\{[^}\\n]*\\}?|\\$(?:\\w+|[@#?$!*])'],
        ['keyword', words(KEYWORDS.bash)],
        ['number', NUMBER],
    ],
    javascript: [
        ['comment', '^#!.*|\\/\\/.*|\\/\\*[\\s\\S]*?(?:\\*\\/|$(?![\\s\\S]))'],
        ['string', `${STRINGS}|\`(?:\\\\.|[^\`\\\\])*\`?`],
        ['keyword', words(KEYWORDS.javascript)],
        ['number', NUMBER],
    ],
    json: [
        ['key', '"(?:\\\\.|[^"\\\\\\n])*"(?=\\s*:)'],
        ['string', '"(?:\\\\.|[^"\\\\\\n])*"?'],
        ['keyword', words('true false null')],
        ['number', '-?\\b\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?\\b'],
    ],
    markdown: [
        ['code', '^```[\\s\\S]*?(?:^```.*|$(?![\\s\\S]))|`[^`\\n]+`'],
        ['heading', '^#{1,6}\\s.*'],
        ['list', '^\\s*(?:[-*+]|\\d+[.)])(?=\\s)'],
        ['link', '\\[[^\\]\\n]*\\]\\([^)\\n]*\\)'],
        ['strong', '\\*\\*[^*\\n]+\\*\\*'],
    ],
};
const PATTERNS = Object.fromEntries(Object.entries(RULES).map(([language, rules]) =>
    [language, new RegExp(rules.map(([, source]) => `(${source})`).join('|'), 'gm')]));

const escapeHtml = text => text.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));

const scriptLanguage = script => {
    const shebang = /^#!(.*)/.exec(script)?.[1] || '';
    return /python/.test(shebang) ? 'python' : /\b(?:node|deno|bun)\b/.test(shebang) ? 'javascript' : 'bash';
};

/** The text as HTML with every token in a span: escaped, so the markup is
 *  only what this function writes. */
function highlight(text, language) {
    const rules = RULES[language];
    let out = '';
    let at = 0;
    for (const match of text.matchAll(PATTERNS[language])) {
        if (!match[0]) continue;
        const rule = rules[match.slice(1).findIndex(group => group !== undefined)];
        out += escapeHtml(text.slice(at, match.index)) + `<span class="tok-${rule[0]}">${escapeHtml(match[0])}</span>`;
        at = match.index + match[0].length;
    }
    // A final newline must still take a line in the <pre>, as in the textarea.
    return out + escapeHtml(text.slice(at)) + '\n';
}

/** @param {{ value: string, onInput: (value: string) => void, language?: 'json' | 'markdown', rows?: number, tabs?: boolean }} props */
return function CodeField({ value, onInput, language, rows = 10, tabs = false }) {
    const colours = useRef();
    const keyDown = event => {
        if (!tabs || event.key !== 'Tab' || event.shiftKey) return;
        event.preventDefault();
        const area = event.target;
        area.setRangeText('    ', area.selectionStart, area.selectionEnd, 'end');
        onInput(area.value);
    };
    return html`<div class="code-field">
        <pre class="code-field-colours" aria-hidden="true" ref=${colours}
             dangerouslySetInnerHTML=${{ __html: highlight(value, language || scriptLanguage(value)) }}></pre>
        <textarea class="form-control code-field-input" rows=${rows} spellcheck="false" value=${value}
                  autocapitalize="off" autocomplete="off"
                  onInput=${event => onInput(event.target.value)} onKeyDown=${keyDown}
                  onScroll=${event => { colours.current.scrollTop = event.target.scrollTop; }}></textarea>
    </div>`;
};
})();
