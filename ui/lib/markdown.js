/* Markdown to HTML for the chat, with LaTeX through the vendored KaTeX.
 *
 * Hand-rolled on purpose: it renders on every streamed token, so it must be
 * cheap and must cope with half-written markdown (an open table, a formula
 * whose closing delimiter has not arrived yet). Input is escaped first; only
 * the constructs below produce markup.
 */
const Markdown = {
    // ---- Math -----------------------------------------------------------
    //
    // KaTeX needs the RAW LaTeX, so math is pulled OUT of the source before
    // App.esc() runs and put back as rendered MathML at the very end, under
    // \x02 placeholders. The vendored KaTeX is MathML-only: no stylesheet and
    // no font files, the browser draws the <math> it emits.
    //
    // It is 265 KB raw (74 KB gzipped) for a formula most answers do not
    // have, so index.html does not list it: the chat asks for it when it
    // opens (preload below), always well before an answer arrives. Until it
    // is there _extractMath leaves math exactly as written — which is also
    // what a page shows when the file cannot be fetched — and mathEpoch is
    // what gets those messages drawn again once it lands.

    /** Bumped when KaTeX arrives. A rendered message is cached on its text
     *  (chat-message.js markdownOf), so the epoch is part of that key: without
     *  it a formula shown as source would stay source for good. */
    mathEpoch: 0,

    /** Fetch KaTeX once; `onLoaded` runs when it is usable, at once if it
     *  already is. One callback is enough: the chat is the only caller.
     *  A failed fetch is forgotten, so opening the chat again tries again —
     *  at the first offline start the file is not cached yet. */
    preload(onLoaded) {
        if (this._loaded) { onLoaded?.(); return; }
        if (this._asked) return;
        this._asked = true;
        const script = document.createElement('script');
        script.src = 'vendor/katex/katex.min.js';
        script.onload = () => {
            this._loaded = true;
            this.mathEpoch++;
            this._mathCache?.clear();
            onLoaded?.();
        };
        script.onerror = () => { this._asked = false; script.remove(); };
        document.head.append(script);
    },

    // Opening delimiter -> [closing, display mode]. Longest first: `$$` must
    // be tried before `$`.
    /** @type {[open: string, close: string, display: boolean][]} */
    _MATH_DELIMS: [
        ['$$', '$$', true],
        ['\\[', '\\]', true],
        ['\\(', '\\)', false],
        ['$', '$', false],
    ],

    // Rewrite `text`, replacing every math span with a \x02<n>\x02 placeholder
    // and pushing {html, display} onto `math`. Fenced blocks and code spans are
    // copied verbatim: a `$` inside code is a dollar sign, never a delimiter.
    _extractMath(text, math) {
        if (typeof katex === 'undefined' || !/[$\\]/.test(text)) return text;
        let out = '';
        let i = 0;
        // Where the current word starts, in `text` and in `out`: a bare
        // formula replaces the whole word, part of which is already in `out`.
        let word = 0, wordOut = 0;
        const placeholder = (html, display) => `\x02${math.push({ html, display }) - 1}\x02`;
        while (i < text.length) {
            if (text.startsWith('```', i) || text[i] === '`') {
                const fence = text.startsWith('```', i) ? '```' : '`';
                const end = text.indexOf(fence, i + fence.length);
                const stop = end === -1 ? text.length : end + fence.length;
                out += text.slice(i, stop); i = stop;
                word = i; wordOut = out.length; continue;
            }
            if (text[i] === '\\' && text[i + 1] === '$') { out += '$'; i += 2; continue; }
            const delim = this._MATH_DELIMS.find(d => text.startsWith(d[0], i));
            if (delim) {
                const [open, close, display] = delim;
                const span = this._mathBody(text, i + open.length, close, display);
                const html = span && this._renderMath(span.body, display);
                if (html) {
                    out += placeholder(html, display);
                    i = span.end;
                    word = i; wordOut = out.length; continue;
                }
            }
            if (text[i] === '\\' && /^[A-Za-z]{2}/.test(text.slice(i + 1, i + 3))) {
                const bare = this._bareMath(text, word, i);
                // Written like prose, so a comma after a digit is a decimal
                // comma ("0,\overline{3}"): `{,}` keeps it inside the number,
                // where a bare `,` is a separator followed by a space.
                const tex = text.slice(bare.start, bare.end).replace(/(\d),(?=[\d\\])/g, '$1{,}');
                const html = this._renderMath(tex, false, true);
                if (html) {
                    out = out.slice(0, wordOut) + text.slice(word, bare.start) + placeholder(html, false);
                    i = bare.end;
                    word = i; wordOut = out.length; continue;
                }
            }
            out += text[i]; i++;
            if (/[\s|]/.test(text[i - 1])) { word = i; wordOut = out.length; }
        }
        return out;
    },

    // LaTeX written with NO delimiters ("si scrive 5,\overline{324}"), which
    // models do: the word around the command, `at`, is the candidate formula.
    // A word ends at whitespace or a table pipe, except inside braces
    // ("\frac{a + b}{2}" is one formula), and never crosses a line. Markdown
    // and prose punctuation hugging it stay outside. Returns {start, end}.
    _bareMath(text, from, at) {
        let end = at, depth = 0;
        for (; end < text.length && text[end] !== '\n'; end++) {
            const c = text[end];
            if (c === '{') depth++;
            else if (c === '}') depth--;
            else if (depth <= 0 && /[\s|`$]/.test(c)) break;
        }
        let start = from;
        while (start < at && /[(\["'*_]/.test(text[start])) start++;
        // A closing bracket is punctuation only when nothing inside opens it.
        const opener = { ')': '(', ']': '[' };
        while (end > at) {
            const c = text[end - 1], inside = text.slice(start, end - 1);
            const stray = opener[c] && inside.split(opener[c]).length <= inside.split(c).length;
            if (!stray && !/[.,;:!?"'*]/.test(c)) break;
            end--;
        }
        return { start, end };
    },

    // Locate the closing delimiter and return {body, end}, or null when this is
    // not math after all — unterminated (which is the normal state mid-stream:
    // it stays literal text until the closing delimiter arrives) or a stray `$`
    // in prose.
    _mathBody(text, from, close, display) {
        const single = close === '$';
        // "costa $5 e $10 euro": a `$` hugging whitespace is currency, not math.
        if (single && /^\s|^$/.test(text[from] || '')) return null;
        let j = from;
        for (;;) {
            j = text.indexOf(close, j);
            if (j === -1) return null;
            if (single && text[j - 1] === '\\') { j += 1; continue; }
            break;
        }
        const body = text.slice(from, j);
        if (!body.trim()) return null;
        if (single && (/\s$/.test(body) || /\d/.test(text[j + 1] || ''))) return null;
        // Inline math never crosses a blank line.
        if (!display && /\n\s*\n/.test(body)) return null;
        return { body, end: j + close.length };
    },

    // Rendered formulas are memoized: render() re-runs on EVERY streamed
    // token, so without this a message with ten formulas re-parses all ten of
    // them hundreds of times over one answer. Keyed on the exact source, so a
    // formula still growing mid-stream simply misses until it settles.
    _mathCache: new Map(),
    _MATH_CACHE_MAX: 300,

    // `bare`: a formula found without delimiters. It renders only if KaTeX
    // parses ALL of it, so a Windows path ("C:\Users") or half a formula
    // mid-stream stays literal text instead of turning red.
    _renderMath(tex, display, bare = false) {
        const key = (bare ? 'B' : display ? 'D' : 'I') + tex;
        if (this._mathCache.has(key)) return this._mathCache.get(key);
        const html = this._renderMathUncached(tex, display, bare);
        if (this._mathCache.size >= this._MATH_CACHE_MAX) this._mathCache.clear();
        this._mathCache.set(key, html);
        return html;
    },

    _renderMathUncached(tex, display, bare) {
        try {
            const html = katex.renderToString(tex, {
                output: 'mathml',     // no CSS, no fonts: the browser renders it
                displayMode: display,
                throwOnError: bare,   // delimited bad LaTeX shows in red, never breaks the turn
                trust: false,         // \href / \includegraphics stay disabled
                strict: false,
            });
            // Wrapped, so a long equation scrolls instead of widening the bubble.
            return display ? `<div class="math-block">${html}</div>` : html;
        } catch (e) {
            return null;              // fall back to the literal source text
        }
    },

    // Inline markdown: bold, italic, strikethrough, inline code, links.
    // Operates on already HTML-escaped text.
    renderInline(s) {
        if (!s) return '';
        // Protect inline code spans so emphasis markers inside them are literal
        const codes = [];
        s = s.replace(/`([^`]+)`/g, (m, c) => {
            codes.push(c);
            return `\x01${codes.length - 1}\x01`;
        });
        s = s
            .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
            .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>')
            .replace(/~~([^~]+)~~/g, '<del>$1</del>')
            // Images: ONLY our own delivered resources (_resources/<name>, one
            // path segment, safe charset) render as <img> — the model can place
            // a tool's image inside its answer. External URLs and any other
            // path stay escaped text: no tracking pixels, no traversal.
            .replace(/!\[([^\]]*)\]\((_resources\/[A-Za-z0-9_.-]+)\)/g, (m, alt, path) =>
                `<img class="md-img" src="${App.fileUrl(path).replace(/"/g, '%22')}"` +
                ` data-path="${path}"` +
                ` alt="${alt.replace(/"/g, '&quot;')}" loading="lazy">`)
            // Links: the URL is untrusted (model/tool output). App.esc only
            // escapes <>&, NOT quotes, so a " in the URL could break out of the
            // href attribute and inject event handlers — neutralize quotes.
            .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, (m, text, url) =>
                `<a href="${url.replace(/"/g, '%22')}" target="_blank" rel="noopener">${text}</a>`);
        s = s.replace(/\x01(\d+)\x01/g, (m, n) => `<code>${codes[parseInt(n, 10)]}</code>`);
        return s;
    },

    // Block-level markdown with GitHub-style pipe tables. Renders incrementally
    // so partial markdown during token streaming still displays sensibly.
    render(text) {
        if (!text) return '';
        // Math first: it is read from the UNESCAPED source and comes back as
        // MathML at the bottom of this function.
        const math = [];
        let src = App.esc(this._extractMath(text, math));

        // Protect fenced code blocks
        const blocks = [];
        src = src.replace(/```(\w*)\n?([\s\S]*?)```/g, (m, lang, code) => {
            blocks.push(`<pre><code>${code.replace(/\n$/, '')}</code></pre>`);
            return `\x00${blocks.length - 1}\x00`;
        });

        const lines = src.split('\n');
        const out = [];
        const inline = (s) => this.renderInline(s);
        const isTableSep = (l) => l && l.includes('-') && /^\s*\|?[\s:|-]+\|?\s*$/.test(l);
        // Display math standing on its own line is a block, not a paragraph.
        const displayMath = (l) => {
            const m = (l || '').trim().match(/^\x02(\d+)\x02$/);
            return m && math[parseInt(m[1], 10)].display ? math[parseInt(m[1], 10)].html : null;
        };
        const parseRow = (r) => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
        let i = 0;

        while (i < lines.length) {
            const line = lines[i];
            const trimmed = line.trim();

            // Protected code block
            if (/^\x00\d+\x00$/.test(trimmed)) { out.push(trimmed); i++; continue; }

            // Display math on a line of its own
            const dm = displayMath(line);
            if (dm) { out.push(dm); i++; continue; }

            // Table: a row with pipes followed by a separator row
            if (line.includes('|') && isTableSep(lines[i + 1])) {
                const header = parseRow(line);
                i += 2;
                const rows = [];
                while (i < lines.length && lines[i].includes('|') && lines[i].trim() !== '') {
                    rows.push(parseRow(lines[i]));
                    i++;
                }
                let t = '<table class="md-table"><thead><tr>' +
                    header.map(h => `<th>${inline(h)}</th>`).join('') + '</tr></thead><tbody>';
                for (const row of rows) {
                    t += '<tr>' + header.map((_, c) => `<td>${inline(row[c] || '')}</td>`).join('') + '</tr>';
                }
                out.push(t + '</tbody></table>');
                continue;
            }

            // Heading
            const hm = trimmed.match(/^(#{1,6})\s+(.*)$/);
            if (hm) { out.push(`<h${hm[1].length}>${inline(hm[2])}</h${hm[1].length}>`); i++; continue; }

            // Horizontal rule
            if (/^([-*_])\1{2,}$/.test(trimmed)) { out.push('<hr>'); i++; continue; }

            // Blockquote
            if (/^\s*&gt;\s?/.test(line)) {
                const q = [];
                while (i < lines.length && /^\s*&gt;\s?/.test(lines[i])) { q.push(lines[i].replace(/^\s*&gt;\s?/, '')); i++; }
                out.push(`<blockquote>${inline(q.join(' '))}</blockquote>`);
                continue;
            }

            // A list, with its items' continuation lines and nested bullets.
            // The indented lines belong to the item above them: without that,
            // every numbered item that carries sub-bullets opened a NEW list
            // and the chat showed "1." four times down the page.
            const listBlock = (start, ordered) => {
                const marker = ordered ? /^\s*\d+[.)]\s+(.*)$/ : /^\s*[-*+]\s+(.*)$/;
                const items = [];
                let j = start;
                while (j < lines.length) {
                    const m = lines[j].match(marker);
                    if (m) { items.push(inline(m[1])); j++; continue; }
                    const raw = lines[j];
                    if (raw.trim() === '') {
                        // A blank line inside a loose list keeps it going.
                        const ahead = lines[j + 1] ?? '';
                        if (marker.test(ahead) || /^\s+\S/.test(ahead)) { j++; continue; }
                        break;
                    }
                    if (!items.length || !/^\s+\S/.test(raw)) break;
                    const t = raw.trim();
                    if (/^[-*+]\s+/.test(t)) items[items.length - 1] += '<br>• ' + inline(t.replace(/^[-*+]\s+/, ''));
                    else if (/^\d+[.)]\s+/.test(t)) items[items.length - 1] += '<br>' + inline(t);
                    else items[items.length - 1] += ' ' + inline(t);
                    j++;
                }
                const tag = ordered ? 'ol' : 'ul';
                return { html: `<${tag}>` + items.map(t => `<li>${t}</li>`).join('') + `</${tag}>`, next: j };
            };

            // Unordered list
            if (/^\s*[-*+]\s+/.test(line)) {
                const list = listBlock(i, false);
                out.push(list.html);
                i = list.next;
                continue;
            }

            // Ordered list
            if (/^\s*\d+[.)]\s+/.test(line)) {
                const list = listBlock(i, true);
                out.push(list.html);
                i = list.next;
                continue;
            }

            // Blank line
            if (trimmed === '') { i++; continue; }

            // Paragraph: gather consecutive plain lines
            const para = [];
            while (i < lines.length) {
                const l = lines[i];
                if (l.trim() === '' || /^\x00\d+\x00$/.test(l.trim()) || displayMath(l) ||
                    /^(#{1,6})\s+/.test(l.trim()) || /^\s*[-*+]\s+/.test(l) ||
                    /^\s*\d+[.)]\s+/.test(l) || /^\s*&gt;\s?/.test(l) ||
                    (l.includes('|') && isTableSep(lines[i + 1]))) break;
                para.push(l);
                i++;
            }
            out.push(`<p>${inline(para.join('<br>'))}</p>`);
        }

        let html = out.join('\n');
        html = html.replace(/\x00(\d+)\x00/g, (m, n) => blocks[parseInt(n, 10)]);
        html = html.replace(/\x02(\d+)\x02/g, (m, n) => math[parseInt(n, 10)].html);
        return html;
    },};
