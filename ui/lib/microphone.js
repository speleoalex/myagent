'use strict';
/* The chat's microphone: the voice message (the mic button) and the
 * hands-free conversation, where the microphone stays open and every
 * utterance becomes a voice message by itself.
 *
 * The end of an utterance is found here, the way the voice satellite finds it
 * (Microphone in satellite/satellite.py): a level well above the room's, then
 * SILENCE_MS of quiet. Nothing new on the server: an utterance goes through
 * POST /chat/transcribe like any voice message.
 *
 * The recording runs all the time and starts over after RESTART_MS without
 * speech: the level crosses the threshold only after the first syllable, which
 * a recording started there would lose. The silence it carries in front,
 * whisper's VAD drops.
 *
 * A reply read aloud comes back through the microphone, as much as the
 * browser's echo cancellation leaves of it, which on some systems is all of
 * it. The threshold follows the recent peaks of what is not speech, and the
 * first ECHO_MS of sound from the speakers only feeds it: the reply does not
 * interrupt itself, and a voice louder than its echo does.
 */

// What MediaRecorder can produce, in order of preference: Chrome and Firefox
// record webm/opus, Safari mp4/aac. The name's extension follows the container.
const VOICE_TYPES = [['audio/webm;codecs=opus', 'webm'], ['audio/ogg;codecs=opus', 'ogg'], ['audio/mp4', 'm4a']];

// The level is the RMS of the samples (-1..1), one value per LEVEL_MS.
const LEVEL_MS = 50;
// Nothing quieter is speech, however quiet the room: about -40 dBFS, with
// the browser's gain control on.
const MIN_LEVEL = 0.01;
// Speech is louder than RATIO times the floor, the recent peaks of the rest.
const RATIO = 2;
// Per LEVEL_MS: the floor rises to a louder sound at once and halves in a second.
const FLOOR_DECAY = 0.97;
// This long above the threshold before it counts: a click or a knock does not.
const ONSET_MS = 150;
// This much quiet ends an utterance (the satellite's silence_ms).
const SILENCE_MS = 700;
// A sound that never stops (music, a fan starting) is cut here, and becomes the floor.
const MAX_UTTERANCE_MS = 30000;
const RESTART_MS = 3000;
const ECHO_MS = 1000;

// Runs on the audio thread: a background tab fires timers once a second at
// best, and the end of an utterance has to be heard to the tenth.
const LEVEL_WORKLET = `registerProcessor('level', class extends AudioWorkletProcessor {
    sum = 0;
    count = 0;
    process([input]) {
        const samples = input[0] || [];
        for (const sample of samples) this.sum += sample * sample;
        this.count += samples.length;
        if (this.count >= sampleRate * ${LEVEL_MS} / 1000) {
            this.port.postMessage(Math.sqrt(this.sum / this.count));
            this.sum = this.count = 0;
        }
        return true;
    }
});`;

/** @typedef {Object} Recording
 *  @property {string} extension of the file, after the container
 *  @property {() => Promise<Blob>} finish stops it (again: same blob) */

/** @typedef {Object} ListenHooks
 *  @property {() => boolean} speaking the page is playing sound the microphone may hear back
 *  @property {() => void} onSpeech someone started talking
 *  @property {(blob: Blob, extension: string) => void} onUtterance and stopped
 *  @property {() => void} onChange `state` changed
 *  @property {() => void} onEnd the microphone went away by itself (unplugged, permission withdrawn) */

/** @typedef {{ state: 'listening' | 'hearing', stop: () => void }} Listener */

/** Whether the page that frames this one, if any, lets it use `feature`: VS Code
 *  refuses its tabs the microphone, the camera, the screen and the position.
 *  Only Chromium can say; elsewhere the browser's own refusal does.
 *  @param {string} feature */
const featureAllowed = feature => document.featurePolicy?.allowsFeature(feature) !== false;

const Microphone = {
    /** Whether this page may record: the browser allows it on https or localhost only. */
    available() {
        return window.isSecureContext && featureAllowed('microphone') && !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== 'undefined';
    },

    /** Whether it can also listen hands-free. */
    canListen() {
        return this.available() && 'AudioWorkletNode' in window;
    },

    open() {
        return navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    },

    /** Start recording `stream`.
     *  @param {MediaStream} stream
     *  @returns {Recording} */
    record(stream) {
        const type = VOICE_TYPES.find(([mime]) => MediaRecorder.isTypeSupported(mime));
        // 32 kbps is plenty for speech, as voice notes use; Chrome's default of
        // 128 kbps made every message four times heavier in the session file.
        const recorder = new MediaRecorder(stream, { audioBitsPerSecond: 32000, ...(type ? { mimeType: type[0] } : {}) });
        /** @type {Blob[]} */
        const chunks = [];
        recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
        /** @type {Promise<Blob>} */
        const done = new Promise(resolve => {
            recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType || (type ? type[0] : 'audio/webm') }));
        });
        recorder.start();
        return {
            extension: type ? type[1] : 'webm',
            finish: () => {
                if (recorder.state !== 'inactive') recorder.stop();
                return done;
            },
        };
    },

    /** Listen until stopped, telling `hooks` when someone talks.
     *  @param {ListenHooks} hooks
     *  @returns {Promise<Listener>} */
    async listen(hooks) {
        const stream = await this.open();
        const context = new AudioContext();
        /** @type {AudioWorkletNode} */
        let meter;
        try {
            await context.audioWorklet.addModule(URL.createObjectURL(new Blob([LEVEL_WORKLET], { type: 'text/javascript' })));
            meter = new AudioWorkletNode(context, 'level');
        } catch (error) {
            stopStream(stream);
            context.close();
            throw error;
        }
        // Chrome runs only what reaches the speakers; the meter writes silence.
        context.createMediaStreamSource(stream).connect(meter).connect(context.destination);
        stream.getAudioTracks()[0]?.addEventListener('ended', () => hooks.onEnd());

        let recording = this.record(stream);
        let recordedFrom = performance.now();
        let floor = 0, loud = 0, quiet = 0, heard = 0, echoFrom = -Infinity, spoke = -Infinity;
        /** @type {Listener} */
        const listener = {
            state: 'listening',
            stop: () => {
                meter.port.onmessage = null;
                recording.finish();
                stopStream(stream);
                context.close().catch(() => null);
            },
        };
        meter.port.onmessage = ({ data: level }) => {
            const now = performance.now();
            if (hooks.speaking()) {
                if (now - spoke > ECHO_MS) echoFrom = now;
                spoke = now;
            }
            const above = level >= Math.max(MIN_LEVEL, floor * RATIO);
            if (listener.state === 'listening') {
                if (above && now - echoFrom >= ECHO_MS) loud += LEVEL_MS;
                else {
                    loud = 0;
                    floor = Math.max(level, floor * FLOOR_DECAY);
                }
                if (loud >= ONSET_MS) {
                    listener.state = 'hearing';
                    heard = loud;
                    quiet = 0;
                    hooks.onSpeech();
                    hooks.onChange();
                } else if (!loud && now - recordedFrom > RESTART_MS) {
                    recording.finish();
                    recording = this.record(stream);
                    recordedFrom = now;
                }
                return;
            }
            heard += LEVEL_MS;
            quiet = above ? 0 : quiet + LEVEL_MS;
            if (quiet < SILENCE_MS && heard < MAX_UTTERANCE_MS) return;
            if (quiet < SILENCE_MS) floor = level;
            const done = recording;
            recording = this.record(stream);
            recordedFrom = now;
            listener.state = 'listening';
            loud = 0;
            done.finish().then(blob => hooks.onUtterance(blob, done.extension));
            hooks.onChange();
        };
        return listener;
    },
};
