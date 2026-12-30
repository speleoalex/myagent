'use strict';
/* Injected into the user's tab by the side panel (sidepanel.js), in the
 * extension's isolated world: it shares the page's DOM, not its scripts.
 *
 * The page is read as lines of text with its links, buttons and fields
 * numbered in reading order, and a click or a field names that number. A
 * small model points at `[12] button "Send"` where, on the Desktop channel,
 * it missed a button by pixels.
 *
 * Injected again before every call: the guard keeps the numbers of the last
 * reading, which live here until the page goes away.
 */
(() => {
    if (window.__myagentPage) return;

    // One tool result: the server cuts at 4000 characters (RESULT_LIMIT in
    // server/app/engine/device_tools.py), the header included.
    const PART_SIZE = 3500;
    const NAME_SIZE = 80;
    // A page drawn by its scripts is empty, or half drawn, when the browser
    // calls it loaded: it is read once it has been still for QUIET, at most
    // DRAWN_WITHIN after its first text, and TEXT_WITHIN while it shows none.
    const QUIET = 400;
    const DRAWN_WITHIN = 3000;
    const TEXT_WITHIN = 8000;
    const OPTIONS_SHOWN = 12;
    const SKIPPED = new Set(['script', 'style', 'noscript', 'template', 'svg', 'math', 'canvas',
        'iframe', 'object', 'embed', 'head']);
    const BLOCK = /^(block|flex|grid|list-item|table|flow-root)/;
    const ROLES = { button: 'button', link: 'link', checkbox: 'checkbox', radio: 'radio', switch: 'checkbox',
        tab: 'tab', menuitem: 'button', option: 'option', textbox: 'field', searchbox: 'field', combobox: 'field' };
    const PRESSED = new Set(['submit', 'button', 'reset', 'image']);
    // Whatever kindOf numbers by its tag or role: an element that holds one of
    // these is a container, not a control.
    const INTERACTIVE = 'a[href], button, summary, select, textarea, input:not([type=hidden]), [contenteditable], '
        + Object.keys(ROLES).map(role => `[role=${role}]`).join(', ');
    // A field whose type the model needs, to write the right thing in it.
    const TYPED = new Set(['date', 'time', 'datetime-local', 'month', 'week', 'number', 'email', 'tel',
        'url', 'password', 'file', 'color', 'range']);

    let elements = [];
    let lines = [];

    const squeeze = (text, size) => {
        const out = String(text || '').replace(/\s+/g, ' ').trim();
        return out.length > size ? out.slice(0, size - 1) + '…' : out;
    };

    function kindOf(el) {
        const tag = el.localName;
        if (tag === 'a' && el.hasAttribute('href')) return 'link';
        if (tag === 'button' || tag === 'summary') return 'button';
        if (tag === 'select') return 'list';
        if (tag === 'textarea') return 'field';
        if (tag === 'input') {
            if (el.type === 'hidden') return null;
            if (PRESSED.has(el.type)) return 'button';
            return el.type === 'checkbox' || el.type === 'radio' ? el.type : 'field';
        }
        if (el.isContentEditable && !el.parentElement?.isContentEditable) return 'field';
        const role = ROLES[el.getAttribute('role')];
        // A role on a wrapper (a menu item around its submenu, a combobox
        // around its input) is not the control: what it holds is. Numbered
        // whole, a menu hid its entries and took the click where no handler
        // was.
        if (role) return el.querySelector(INTERACTIVE) ? null : role;
        return pressable(el) ? 'button' : null;
    }

    /** A plain element the page made clickable with a handler, as menus built
     *  of divs are: the pointer cursor is the only sign. Only where the cursor
     *  starts (or right under a role that was passed over) and only with a
     *  short name of its own, so a clickable card stays text with its links. */
    function pressable(el) {
        const parent = el.parentElement;
        if (!parent || el.localName === 'label') return false;
        if (!el.hasAttribute('onclick')) {
            if (getComputedStyle(el).cursor !== 'pointer') return false;
            if (getComputedStyle(parent).cursor === 'pointer' && !ROLES[parent.getAttribute('role')]) return false;
        }
        return !el.querySelector(INTERACTIVE) && el.innerText.trim().length <= NAME_SIZE && !!nameOf(el, 'button');
    }

    // The words an icon carries instead of text.
    const hint = el => el && (el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('alt'));

    function nameOf(el, kind) {
        const labelledBy = (el.getAttribute('aria-labelledby') || '').split(/\s+/)
            .map(id => id && document.getElementById(id)?.innerText).filter(Boolean).join(' ');
        // A field's own text is its value, not its name.
        const ownText = kind === 'field' || kind === 'list' ? '' : el.innerText;
        return squeeze(el.getAttribute('aria-label') || labelledBy
            || [...(el.labels || [])].map(label => label.innerText).join(' ')
            || (el.localName === 'input' && PRESSED.has(el.type) ? el.value || el.alt : '')
            || ownText || el.getAttribute('placeholder') || el.getAttribute('title')
            || hint(el.querySelector('[aria-label], [title], img[alt]')) || el.querySelector('title')?.textContent
            || el.getAttribute('name')
            // A link with no words at all: where it goes is all there is to say.
            || (kind === 'link' ? el.getAttribute('href') : ''), NAME_SIZE);
    }

    function describe(el, kind, number) {
        const out = [`[${number}] ${kind}${kind === 'field' && TYPED.has(el.type) ? ' ' + el.type : ''}`];
        const name = nameOf(el, kind);
        if (name) out.push(JSON.stringify(name));
        if (kind === 'field') {
            const value = el.isContentEditable ? el.innerText : el.value;
            if (value) out.push('= ' + JSON.stringify(el.type === 'password' ? '***' : squeeze(value, NAME_SIZE)));
        } else if (kind === 'list') {
            out.push('= ' + JSON.stringify(squeeze(el.selectedOptions[0]?.text, NAME_SIZE)));
            const options = [...el.options].map(option => squeeze(option.text, 40));
            out.push(`(options: ${options.slice(0, OPTIONS_SHOWN).join(', ')}${options.length > OPTIONS_SHOWN ? ', …' : ''})`);
        }
        if (el.checked || el.getAttribute('aria-checked') === 'true' || el.getAttribute('aria-selected') === 'true') out.push('checked');
        if (el.disabled || el.getAttribute('aria-disabled') === 'true') out.push('disabled');
        return out.join(' ');
    }

    // What is drawn: a shadow root instead of the light children, a slot's
    // assigned nodes instead of its fallback.
    const childrenOf = el => el.shadowRoot ? el.shadowRoot.childNodes
        : el.localName === 'slot' && el.assignedNodes().length ? el.assignedNodes() : el.childNodes;

    function read() {
        elements = [];
        lines = [];
        let line = '';
        // A list item's dash waits for the block the item is made of, and is
        // dropped with an empty item: alone on a line it only cost tokens.
        const flush = (opening = false) => {
            const text = line.replace(/\s+/g, ' ').trim();
            if (opening && text === '-') return;
            if (text && text !== '-') lines.push(text);
            line = '';
        };
        // A label's text is already the name of its field: read once.
        const walk = (node, labelled = false) => {
            if (node.nodeType === Node.TEXT_NODE) {
                if (!labelled) line += node.data;
                return;
            }
            if (node.nodeType !== Node.ELEMENT_NODE) return;
            if (SKIPPED.has(node.localName) || node.getAttribute('aria-hidden') === 'true') return;
            const style = getComputedStyle(node);
            if (style.display === 'none' || style.visibility === 'hidden') return;
            const block = BLOCK.test(style.display);
            if (block || node.localName === 'br') flush(true);
            const kind = kindOf(node);
            if (kind) {
                elements.push(node);
                line += ` ${describe(node, kind, elements.length)} `;
            } else {
                if (/^h[1-6]$/.test(node.localName)) line += '#'.repeat(Number(node.localName[1])) + ' ';
                else if (style.display === 'list-item' && line.trim() !== '-') line += '- ';
                else if (style.display === 'table-cell' && line.trim()) line += ' | ';
                const label = labelled || (node.localName === 'label' && !!node.control);
                for (const child of childrenOf(node)) walk(child, label);
            }
            if (block) flush();
        };
        if (document.body) walk(document.body);
        flush();
    }

    /** Resolves when the page has stopped drawing itself (see QUIET). */
    function settled() {
        return new Promise(resolve => {
            const start = Date.now();
            let changed = start;
            const observer = new MutationObserver(() => { changed = Date.now(); });
            observer.observe(document, { childList: true, subtree: true, characterData: true });
            let drawn = 0;
            const check = () => {
                const now = Date.now();
                if (!drawn && document.body?.innerText.trim()) drawn = now;
                const done = drawn ? now - changed >= QUIET || now - drawn >= DRAWN_WITHIN : now - start >= TEXT_WITHIN;
                if (!done) return setTimeout(check, 100);
                observer.disconnect();
                resolve();
            };
            check();
        });
    }

    /** The lines in parts that each fit a tool result; a longer line is cut. */
    function parts() {
        const out = [];
        let chunk = '';
        for (const each of lines) {
            for (let start = 0; start < each.length; start += PART_SIZE) {
                const piece = each.slice(start, start + PART_SIZE);
                if (chunk && chunk.length + piece.length + 1 > PART_SIZE) {
                    out.push(chunk);
                    chunk = '';
                }
                chunk += (chunk ? '\n' : '') + piece;
            }
        }
        out.push(chunk);
        return out;
    }

    async function page({ part, find } = {}) {
        const index = Math.max(1, Number(part) || 1);
        // A later part is cut from the reading its first part came from, so
        // the numbers agree with what the model has already seen.
        if (index === 1 || find || !lines.length) {
            if (!find) await settled();
            read();
        }
        const head = ['OK', 'Page: ' + squeeze(document.title, 200), 'URL: ' + squeeze(location.href, 300)];
        if (find) {
            const needle = String(find).toLowerCase();
            const found = lines.filter(each => each.toLowerCase().includes(needle));
            if (!found.length) return { result: `NOT found on the page: ${JSON.stringify(String(find))}` };
            return { result: [...head, ...found].join('\n').slice(0, PART_SIZE + 400) };
        }
        const all = parts();
        if (index > all.length) return { error: `the page has ${all.length} parts` };
        if (all.length > 1) {
            head.push(`Part ${index} of ${all.length}` + (index < all.length ? `: read_page part=${index + 1} for the next` : ''));
        }
        // Said in full: a bare "(no text)" left the model guessing between a
        // page still loading, an empty one and a refusal.
        const empty = `(no text after ${TEXT_WITHIN / 1000} s: still loading, or a page of pictures)`;
        return { result: [...head, all[index - 1] || empty].join('\n') };
    }

    function numbered(number) {
        const el = elements[Number(String(number).replace(/\D/g, '')) - 1];
        if (!el?.isConnected) throw new Error(`element ${number} is not on the page: read_page again`);
        el.scrollIntoView({ block: 'center', inline: 'center' });
        // The user watches what the agent does: the element it acts on is
        // outlined for a moment.
        const { outline, outlineOffset } = el.style;
        el.style.outline = '3px solid #e8590c';
        el.style.outlineOffset = '2px';
        setTimeout(() => Object.assign(el.style, { outline, outlineOffset }), 1500);
        return el;
    }

    // What became of the element: the model sees what it did.
    const state = el => ({ result: 'OK ' + describe(el, kindOf(el), elements.indexOf(el) + 1) });

    async function click({ element }) {
        const el = numbered(element);
        // An untrusted click cannot open a list: say which tool picks from it.
        if (el.localName === 'select') throw new Error(`element ${element} is a list: type_text with the option to choose`);
        const link = el.closest('a[href]');
        // A click that opens a new tab is not a user's gesture: the popup
        // blocker would eat it, so the panel opens the address itself.
        if (link && link.target && link.target !== '_self' && /^https?:/.test(link.href)) return { open: link.href };
        // Widgets that open on the press, not on the click, get both.
        for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup']) {
            const Event = type.startsWith('pointer') ? PointerEvent : MouseEvent;
            el.dispatchEvent(new Event(type, { bubbles: true, cancelable: true, composed: true, view: window }));
        }
        if (el instanceof HTMLElement) el.click();
        else el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, composed: true, view: window }));
        // A box changes itself, not the page; anything else is read again.
        if (kindOf(el) !== 'checkbox' && kindOf(el) !== 'radio') return {};
        // A drawn box (aria-checked) changes when the page's handler has run.
        if (!('checked' in el)) await new Promise(resolve => setTimeout(resolve, 150));
        return state(el);
    }

    function type({ element, text = '', submit = false }) {
        const el = numbered(element);
        const value = String(text);
        if (el.localName === 'select') {
            const wanted = value.trim().toLowerCase();
            const options = [...el.options];
            const option = options.find(each => each.text.trim().toLowerCase() === wanted)
                || options.find(each => each.text.toLowerCase().includes(wanted) || each.value.toLowerCase() === wanted);
            if (!option) throw new Error(`no option ${JSON.stringify(value)} in element ${element}`);
            el.value = option.value;
        } else if (el.isContentEditable) {
            el.focus();
            document.execCommand('selectAll');
            document.execCommand('insertText', false, value);
        } else if (el.localName === 'textarea' || (el.localName === 'input' && kindOf(el) === 'field')) {
            if (el.type === 'file') throw new Error('a file field cannot be filled');
            el.focus();
            // The native setter, from this world: a framework that watches the
            // property (React) sees the change at the input event.
            el.value = value;
        } else {
            throw new Error(`element ${element} is not a field: click it`);
        }
        el.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        if (submit === true || submit === 'true') {
            const enter = { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true, composed: true };
            // A page that handles Enter itself says so by cancelling it;
            // otherwise the form is sent as Enter would have.
            const handled = !el.dispatchEvent(new KeyboardEvent('keydown', enter));
            el.dispatchEvent(new KeyboardEvent('keyup', enter));
            if (!handled) (el.form || el.closest('form'))?.requestSubmit();
        }
        return state(el);
    }

    /** Every call answers, an error included: the model reads why. */
    const answering = action => async args => {
        try {
            return await action(args || {});
        } catch (error) {
            return { error: error.message || String(error) };
        }
    };
    window.__myagentPage = { read: answering(page), click: answering(click), type: answering(type) };
})();
