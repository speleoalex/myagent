'use strict';
/* Replies read aloud: the chat's "read replies" switch and the listen button.
 *
 * A streamed reply is cut at sentence ends and each sentence is read as soon
 * as it is complete, so the first words play while the model is still
 * writing. The language is the one the user spoke, for a reply to a voice
 * message, else the UI's. The server's Piper voice (POST /api/chat/speak)
 * when it has one for that language, the browser's own (speechSynthesis)
 * otherwise: Piper
 * sounds the same on every device, the browser's voice ranges from good
 * (Android) to espeak (Linux), but it is always there.
 *
 * Sentences are fetched at once and played in order through one AudioContext,
 * scheduled back to back so there is no gap between them. Nothing here can be
 * taken back once heard: `clear_tokens` (what streamed was thought, not
 * answer) can only silence what is still queued.
 *
 * Hands-free, someone talking over the reply holds it (`hold()`): it goes on
 * where it was if they said nothing after all, and stops if they did.
 */

// --------------------------------------------------------------- markup
//
// A port of speakable() in satellite/satellite.py, which a standalone client
// cannot import: the same rules and the same reasons, kept in step by hand.
// Every rule removes MARKUP and keeps CONTENT (code included: a command is what
// someone who asked how to run it needs to hear). Table pipes stay: a shell
// pipe in a command is likelier than a table, and mangling it corrupts it.
const SPEAK_RULES = [
    [/^[ \t]*(?:`{3,}|~{3,})[^\n]*$\n?/gm, ''],                      // fence lines
    [/^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(?:\|[ \t]*:?-{2,}:?[ \t]*)*\|?[ \t]*$\n?/gm, ''], // |---|
    [/^[ \t]{0,3}(?:[-*_][ \t]*){3,}$\n?/gm, ''],                    // horizontal rule
    [/^[ \t]{0,3}#{1,6}[ \t]+/gm, ''],                               // heading marks
    [/^[ \t]{0,3}>[ \t]?/gm, ''],                                    // quote marks
    [/^[ \t]*(?:[-*+•]|\d{1,3}[.)])[ \t]+/gm, ''],                   // list markers
    [/!?\[([^\]\n]*)\]\([^)\n]*\)/g, '$1'],                          // [words](url)
    [/`+([^`\n]+)`+/g, '$1'],                                        // `code`
];
// Emphasis, twice: **_nested_** leaves the inner pair after one pass. Double
// underscores are left alone on purpose (`__init__` looks like `__bold__`).
const SPEAK_EMPHASIS = [
    [/(?<!\*)(\*{1,3})(?!\s)([^\n]+?)(?<!\s)\1(?!\*)/g, '$2'],
    [/(?<![\w_])_(?!\s)([^_\n]+?)(?<!\s)_(?![\w_])/g, '$1'],
];
// Symbols and emoji (a reply may carry ⏳ or ✅): letters of any alphabet,
// digits and plain punctuation stay. Same range as the satellite's.
const UNSPEAKABLE = /[℀-\u{10FFFF}]/gu;

function speakable(text) {
    let out = text || '';
    for (const [pattern, to] of SPEAK_RULES) out = out.replace(pattern, to);
    for (let pass = 0; pass < 2; pass++) {
        for (const [pattern, to] of SPEAK_EMPHASIS) out = out.replace(pattern, to);
    }
    return out.replace(UNSPEAKABLE, ' ').replace(/\n{3,}/g, '\n\n').trim();
}

// A sentence ends at . ! ? … (closing quotes and brackets included) followed
// by a space, or at a line break. "3.5" and "e.g.x" do not end one.
const SENTENCE_END = /[.!?…]["'”’)\]]*\s+|\n+/g;
// Shorter pieces wait for the next: a list of short lines read one request at
// a time costs a round trip per word, and "Dr." is not a sentence.
const MIN_PIECE = 12;
// The switch is a property of the device (it has speakers, or it is muted),
// so it lives here and not on the server.
const READ_REPLIES_KEY = 'myagent_read_replies';

const Voice = {
    enabled: localStorage.getItem(READ_REPLIES_KEY) === '1',
    // Languages the server reads in (capabilities.speak); [] = browser only.
    serverLanguages: [],
    // What is being read: a message key, or null. The page redraws on change.
    current: null,
    // The language it is read in.
    _language: '',
    onchange: null,
    _context: null,
    _sources: new Set(),
    _chain: Promise.resolve(),
    _endsAt: 0,
    _pending: 0,
    _generation: 0,
    _buffer: '',
    _held: false,

    /** Whether replies in `language` can be read here at all. */
    available(language = I18n.locale) {
        return this._serverReads(language) || this._browserReads();
    },

    // A browser can expose speechSynthesis with no voice behind it (Chromium
    // on Linux without speech-dispatcher): an utterance there never ends, and
    // the listen button would stay on Stop forever.
    _browserReads() {
        return 'speechSynthesis' in window && speechSynthesis.getVoices().length > 0;
    },

    _serverReads(language = this._language) {
        return this.serverLanguages.includes(language) && 'AudioContext' in window;
    },

    setEnabled(on) {
        this.enabled = on;
        localStorage.setItem(READ_REPLIES_KEY, on ? '1' : '0');
        if (on) this.unlock();
        else this.stop();
    },

    /** Call from a click: browsers (Safari above all) only let audio start
     *  from a gesture, and the sentences of a reply arrive long after it. */
    unlock() {
        // The language of the reply is not known yet: a voice message is
        // transcribed after the gesture.
        if (!this.serverLanguages.length || !('AudioContext' in window)) return;
        this._context = this._context || new AudioContext();
        if (this._context.state === 'suspended') this._context.resume();
    },

    /** A reply starts streaming: what feed() receives is read as `key`, in
     *  `language` (the UI's when not given). */
    begin(key, language) {
        this.stop();
        this._language = language || I18n.locale;
        this.unlock();
        this._setCurrent(key);
    },

    /** A streamed delta: read every complete sentence, keep the rest. */
    feed(delta) {
        if (this.current === null) return;
        this._buffer += delta;
        let cut = 0;
        for (const match of this._buffer.matchAll(SENTENCE_END)) {
            const end = match.index + match[0].length;
            if (end - cut >= MIN_PIECE) {
                this._say(this._buffer.slice(cut, end));
                cut = end;
            }
        }
        this._buffer = this._buffer.slice(cut);
    },

    /** The reply is complete: read what is left. */
    end() {
        if (this.current === null) return;
        this._say(this._buffer);
        this._buffer = '';
        this._settle();
    },

    /** What streamed was thought: drop what is still queued, keep listening. */
    discard() {
        const key = this.current;
        this.stop();
        this._setCurrent(key);
    },

    /** Sound is coming out, or queued to: what a microphone may hear back. */
    playing() {
        return this._sources.size > 0 || ('speechSynthesis' in window && speechSynthesis.speaking);
    },

    /** Hold what is being read until resume() or stop(). */
    hold() {
        this._held = true;
        this._context?.suspend();
        if ('speechSynthesis' in window) speechSynthesis.pause();
    },

    resume() {
        if (!this._held) return;
        this._held = false;
        this._context?.resume();
        if ('speechSynthesis' in window) speechSynthesis.resume();
    },

    /** Read a finished reply (the listen button); again = stop. */
    read(key, text, language) {
        if (this.current === key) return this.stop();
        this.begin(key, language);
        this.feed(text);
        this.end();
    },

    stop() {
        this._generation++;
        this._buffer = '';
        this._pending = 0;
        this._chain = Promise.resolve();
        for (const source of this._sources) source.stop();
        this._sources.clear();
        this._endsAt = 0;
        if ('speechSynthesis' in window) speechSynthesis.cancel();
        // Chrome leaves the next utterance paused after pause() + cancel().
        this.resume();
        this._setCurrent(null);
    },

    _setCurrent(key) {
        if (this.current === key) return;
        this.current = key;
        this.onchange?.();
    },

    /** Done once nothing is queued, playing or being fetched. */
    _settle() {
        if (this._pending || this._sources.size) return;
        if ('speechSynthesis' in window && (speechSynthesis.speaking || speechSynthesis.pending)) return;
        this._setCurrent(null);
    },

    _say(text) {
        const plain = speakable(text);
        if (!/[\p{L}\p{N}]/u.test(plain)) return;
        if (!this._serverReads()) return this._browserSay(plain);
        const generation = this._generation;
        this._pending++;
        // Fetched now, scheduled in order: the next sentence synthesizes while
        // this one plays.
        const audio = fetch(App.apiUrl('/chat/speak'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...App.authHeaders() },
            body: JSON.stringify({ text: plain, language: this._language }),
        }).then(response => (response.ok ? response.arrayBuffer() : null)).catch(() => null);
        this._chain = this._chain.then(() => audio).then(async data => {
            if (generation !== this._generation) return;
            this._pending--;
            const buffer = data && await this._context.decodeAudioData(data).catch(() => null);
            if (generation !== this._generation) return;
            if (buffer) this._play(buffer);
            else this._browserSay(plain);  // the server failed this one: still heard
            this._settle();
        });
    },

    _play(buffer) {
        const context = this._context;
        const source = context.createBufferSource();
        source.buffer = buffer;
        source.connect(context.destination);
        const start = Math.max(context.currentTime + 0.05, this._endsAt);
        source.start(start);
        this._endsAt = start + buffer.duration;
        this._sources.add(source);
        source.onended = () => {
            this._sources.delete(source);
            this._settle();
        };
    },

    _browserSay(plain) {
        if (!this._browserReads()) return;
        const utterance = new SpeechSynthesisUtterance(plain);
        utterance.lang = this._language;
        const generation = this._generation;
        utterance.onend = () => { if (generation === this._generation) this._settle(); };
        speechSynthesis.speak(utterance);
    },
};

// Chrome fills the voice list after load: redraw, so the buttons appear.
if ('speechSynthesis' in window) {
    speechSynthesis.addEventListener('voiceschanged', () => Voice.onchange?.());
}
