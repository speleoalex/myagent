/* Voice in the chat: a recorded message, transcribed on the server and sent
 * at once (the recording rides along, for a model that can hear it), and the
 * hands-free conversation (lib/microphone.js keeps the microphone open).
 * The page owns the chat and how a message leaves, so it hands them in: a
 * spoken message takes the same road as a typed one.
 */

// A voice message stops by itself here: whisper on a CPU takes about a third
// of the recording's length, and a forgotten microphone should not cost minutes.
const MAX_VOICE_SECONDS = 120;

/** @param {{ chat: any, redraw: () => void, viewing: () => boolean,
 *            skillText: (text: string) => string,
 *            send: (text: string, attachments: any[], transcribed?: boolean, language?: string) => void,
 *            interrupt: (draft: any) => void, queue: any[],
 *            api: (method: string, path: string, body?: any) => Promise<any> }} page
 *  @returns {{ record: () => Promise<void>, stopVoice: (cancel: boolean) => Promise<void>,
 *              handsFree: () => Promise<void>, stopHandsFree: () => void }} */
function voiceControl({ chat, redraw, viewing, skillText, send, interrupt, queue, api }) {
    const record = async () => {
        if (chat.voice || chat.handsFree || viewing()) return;
        // A gesture: the spoken reply to this message plays long after it.
        Voice.unlock();
        let stream;
        try {
            stream = await Microphone.open();
        } catch (error) {
            App.toast(i18n('chat.voiceDenied', { error: error.message || error.name }), 'danger');
            return;
        }
        chat.voice = { state: 'recording', stream, recording: Microphone.record(stream), started: Date.now(),
                       ticker: setInterval(redraw, 1000), limit: setTimeout(() => stopVoice(false), MAX_VOICE_SECONDS * 1000) };
        redraw();
    };
    /** Stop recording: `cancel` throws the recording away. */
    const stopVoice = async cancel => {
        const voice = chat.voice;
        if (!voice || voice.state !== 'recording') return;
        clearTimeout(voice.limit);
        clearInterval(voice.ticker);
        if (cancel) chat.voice = null;
        else voice.state = 'transcribing';
        redraw();
        const blob = await voice.recording.finish();
        stopStream(voice.stream);
        if (!cancel) transcribe(voice, blob);
    };
    /** The voice message `blob` holds: its transcript, the recording
     *  attached. null when nothing was said. */
    const voiceDraft = async (blob, extension) => {
        const data = await fileData(blob);
        // The UI's language as a hint: whisper misreads short clips
        // ("Ciao!" came out as Portuguese) unless told what to expect.
        const result = await api('POST', '/chat/transcribe', { data, language: I18n.locale });
        const text = (result?.text || '').trim();
        if (!text) return null;
        const draft = { key: messageKey(), text: skillText(text), transcribed: true, language: result.language || '', chat: chat.current?.id,
                        attachments: [{ name: `${i18n('chat.voiceFile')}.${extension}`, kind: 'audio', data, mime: blob.type.split(';')[0] }] };
        chat.skill = null;
        return draft;
    };
    const transcribe = async (voice, blob) => {
        try {
            const draft = await voiceDraft(blob, voice.recording.extension);
            if (!draft) return App.toast(i18n('chat.voiceNoSpeech'), 'warning');
            // Same road as a typed message: now, or after the answer coming.
            if (!chat.sending && chat.loaded && !viewing()) send(draft.text, draft.attachments, true, draft.language);
            else {
                queue.push(draft);
                chat.stick = true;
            }
        } catch (error) {
            App.toast(i18n('chat.voiceFailed', { error: error.message }), 'danger');
        } finally {
            if (chat.voice === voice) chat.voice = null;
            redraw();
        }
    };

    /* Hands-free: every utterance is a voice message, sent at once and
     * answered aloud. Talking over the reply holds it: if something was said,
     * the reply stops and what was said goes next; if not (a cough, a door),
     * the reply goes on. */
    const handsFree = async () => {
        if (chat.handsFree) return stopHandsFree();
        if (chat.voice || viewing()) return;
        // A gesture: the replies play long after it.
        Voice.unlock();
        // The lightbulb goes off (reasoningChoice) and comes back as it was,
        // unless switched on meanwhile.
        const hands = chat.handsFree = { listener: null, transcribing: 0, reasoning: chat.reasoning };
        chat.reasoning = null;
        redraw();
        try {
            hands.listener = await Microphone.listen({
                speaking: () => Voice.playing(),
                onSpeech: () => Voice.hold(),
                onUtterance: (blob, extension) => heard(hands, blob, extension),
                onChange: redraw,
                onEnd: stopHandsFree,
            });
        } catch (error) {
            if (chat.handsFree === hands) stopHandsFree();
            return App.toast(i18n('chat.voiceDenied', { error: error.message || error.name }), 'danger');
        }
        // Switched off while the browser was asking for the microphone.
        if (chat.handsFree !== hands) hands.listener.stop();
        redraw();
    };
    const stopHandsFree = () => {
        if (!chat.handsFree) return;
        chat.handsFree.listener?.stop();
        chat.reasoning ??= chat.handsFree.reasoning;
        chat.handsFree = null;
        Voice.resume();
        redraw();
    };
    const heard = async (hands, blob, extension) => {
        hands.transcribing++;
        redraw();
        try {
            const draft = await voiceDraft(blob, extension);
            // Switched off meanwhile: what was heard is not sent.
            if (chat.handsFree !== hands) return;
            if (!draft) return Voice.resume();
            Voice.stop();
            interrupt(draft);
        } catch (error) {
            Voice.resume();
            App.toast(i18n('chat.voiceFailed', { error: error.message }), 'danger');
        } finally {
            hands.transcribing--;
            redraw();
        }
    };

    return { record, stopVoice, handsFree, stopHandsFree };
}
