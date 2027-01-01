'use strict';
/* Tools this device runs for the agent: its screen, its position, its camera.
 *
 * The user switches a tool on from the chat, and that click is the consent:
 * it opens the browser's own permission (or the screen picker) there and
 * then. The definitions of the tools that are on travel with every message
 * (`declaration()`), the server adds them to the model's, and a call comes
 * back as a `device_call` event on the turn's stream (`answer()`).
 *
 * In the side panel of the browser extension (browser-extension/ in the
 * repository) this page also has the tools of the user's tab: open, read,
 * click, write, look. The extension lends them at a handshake, with the port
 * their calls go through, and opening the panel was the consent.
 */

/** @typedef {Object} DeviceTool
 *  @property {string} name
 *  @property {string} icon
 *  @property {string} label an i18n key
 *  @property {string} description what the MODEL reads, so it is English and minimal
 *  @property {'image'} [returns]
 *  @property {boolean} [view] the picture is the current state of something (a screen), not a result:
 *      the next one replaces it, and the chat shows only the newest
 *  @property {boolean} [remembered] comes back on after a reload, since the browser keeps its permission;
 *      the screen cannot
 *  @property {() => boolean} available
 *  @property {(off: () => void) => Promise<unknown>} enable asks the permission; `off` is called if the tool
 *      goes off by itself
 *  @property {() => void} disable
 *  @property {(args: Record<string, any>, name: string) => Promise<{ result?: string, image?: string, error?: string }>} run
 *      `image` is a data: URI; a rejection becomes the error the model is told. `name` tells the tools of
 *      a group apart
 *  @property {{ name: string, description: string, parameters?: object, returns?: string, view?: boolean }[]} [tools] a group:
 *      one switch for these tools, declared in its place
 *  @property {string[]} [replaces] server tools set aside while it is on: the same job, done here
 */

const DEVICE_ID_KEY = 'myagent_device_id';
const DEVICE_TOOLS_KEY = 'myagent_device_tools';
const DEVICE_SHARED_KEY = 'myagent_device_shared';
// Whose the tools are, in the words the model reads. "The user's screen" was
// not enough: asked for "the local PC" beside a satellite's shell, a model took
// the satellite for it. lending() says the other one.
const THIS_DEVICE = 'the device the user is writing from';
const OTHER_DEVICE = 'another device of the user, not the one they are writing from';
// The longer side of a picture sent to the model: what attached pictures get.
const FRAME_SIDE = 1280;

const secureMedia = (method, feature) => window.isSecureContext && featureAllowed(feature) && !!navigator.mediaDevices?.[method];
const stopStream = stream => stream?.getTracks().forEach(track => track.stop());

/** One frame of a video stream, as a JPEG data: URI. */
async function frameFrom(stream) {
    const video = document.createElement('video');
    video.muted = true;
    video.playsInline = true;
    video.srcObject = stream;
    try {
        await video.play();
        // A camera needs a moment to expose: the first frame is black.
        await new Promise(resolve => setTimeout(resolve, 400));
        if (!video.videoWidth) throw new Error('no frame');
        const scale = Math.min(1, FRAME_SIDE / Math.max(video.videoWidth, video.videoHeight));
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(video.videoWidth * scale);
        canvas.height = Math.round(video.videoHeight * scale);
        canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
        return canvas.toDataURL('image/jpeg', 0.85);
    } finally {
        video.srcObject = null;
    }
}

const currentPosition = () => new Promise((resolve, reject) =>
    navigator.geolocation.getCurrentPosition(resolve, reject,
        { enableHighAccuracy: true, timeout: 30000, maximumAge: 60000 }));

// On a phone the camera that looks at the world, on a laptop the only one.
const openCamera = () => navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });

/** @type {(DeviceTool & { stream?: MediaStream, port?: MessagePort })[]} */
const DEVICE_TOOL_LIST = [
    {
        name: 'look_at_screen', icon: 'bi-display', label: 'chat.deviceScreen', returns: 'image', view: true,
        description: `The screen, right now, of ${THIS_DEVICE}.`,
        stream: null,
        available: () => secureMedia('getDisplayMedia', 'display-capture'),
        async enable(off) {
            this.stream = await navigator.mediaDevices.getDisplayMedia({ video: true });
            // The browser's own "stop sharing" button ends it from outside.
            this.stream.getVideoTracks()[0].addEventListener('ended', off);
        },
        disable() {
            stopStream(this.stream);
            this.stream = null;
        },
        async run() {
            return { image: await frameFrom(this.stream) };
        },
    },
    {
        name: 'get_location', icon: 'bi-geo-alt', label: 'chat.deviceLocation', remembered: true,
        description: `The position, right now, of ${THIS_DEVICE}: latitude,longitude and accuracy in metres.`,
        available: () => window.isSecureContext && featureAllowed('geolocation') && 'geolocation' in navigator,
        enable: currentPosition,
        disable() {},
        async run() {
            const { coords } = await currentPosition();
            return { result: `OK ${coords.latitude.toFixed(5)},${coords.longitude.toFixed(5)} ±${Math.round(coords.accuracy)}m` };
        },
    },
    {
        name: 'take_photo', icon: 'bi-camera', label: 'chat.deviceCamera', returns: 'image', remembered: true,
        description: `A photo taken right now with the camera of ${THIS_DEVICE}.`,
        available: () => secureMedia('getUserMedia', 'camera'),
        async enable() {
            stopStream(await openCamera());
        },
        disable() {},
        async run() {
            const stream = await openCamera();
            try {
                return { image: await frameFrom(stream) };
            } finally {
                stopStream(stream);
            }
        },
    },
    {
        // The tools of the user's tab, lent by the browser extension (below).
        name: 'browser', icon: 'bi-window', label: 'chat.deviceBrowser', description: '',
        tools: [], port: null,
        // The server's own browsers: a small model offered two picks the
        // wrong one, and mixes their element numbers.
        replaces: ['browser', 'browse_web'],
        available() {
            return !!this.port;
        },
        async enable() {},
        disable() {},
        run(args, name) {
            return new Promise(resolve => {
                const reply = new MessageChannel();
                reply.port1.onmessage = event => resolve(event.data || { error: 'no answer' });
                this.port.postMessage({ name, args }, [reply.port2]);
            });
        },
    },
    {
        // What only VS Code knows, lent by its extension (ui/lib/vscode.js).
        name: 'editor', icon: 'bi-code-square', label: 'chat.deviceEditor', description: '',
        tools: [],
        available() {
            return this.tools.length > 0;
        },
        async enable() {},
        disable() {},
        run: (args, name) => VSCode.call(name, args),
    },
];

/** A random id that tells this browser from the others on the same chat. */
function deviceId() {
    let id = localStorage.getItem(DEVICE_ID_KEY);
    if (!id) {
        id = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
        localStorage.setItem(DEVICE_ID_KEY, id);
    }
    return id;
}

const DeviceTools = {
    id: deviceId(),
    // The page redraws on change: a tool can go off by itself.
    onchange: null,
    _on: new Set(),

    /** What this browser can run at all. */
    available() {
        return DEVICE_TOOL_LIST.filter(tool => tool.available());
    },
    isOn(name) {
        return this._on.has(name);
    },
    /** The tools that are on, as they are drawn. */
    active() {
        return this.available().filter(tool => this._on.has(tool.name));
    },
    _set(tool, on) {
        if (on) this._on.add(tool.name);
        else this._on.delete(tool.name);
        localStorage.setItem(DEVICE_TOOLS_KEY, JSON.stringify(
            DEVICE_TOOL_LIST.filter(each => each.remembered && this._on.has(each.name)).map(each => each.name)));
        this.onchange?.();
    },
    /** Switch a tool on or off. Resolves to false when the user, or the
     *  browser, refused the permission it needs. */
    async toggle(name) {
        const tool = DEVICE_TOOL_LIST.find(each => each.name === name);
        if (this._on.has(name)) {
            tool.disable();
            this._set(tool, false);
            return true;
        }
        try {
            await tool.enable(() => { tool.disable(); this._set(tool, false); });
        } catch {
            return false;
        }
        this._set(tool, true);
        return true;
    },
    /** The program this page is framed in lends it a group of tools: on at once.
     *  @param {string} name the group
     *  @param {NonNullable<DeviceTool['tools']>} tools */
    lend(name, tools) {
        const group = DEVICE_TOOL_LIST.find(tool => tool.name === name);
        group.tools = tools;
        // An id of its own: a tab of MyAgent may share this page's storage,
        // and must not take the calls meant for it.
        this.id = deviceId() + '-panel';
        this._set(group, true);
    },
    /** What goes with a message: null when nothing is on. */
    declaration() {
        const active = this.active();
        const tools = active.flatMap(tool => tool.tools || [{
            name: tool.name, description: tool.description,
            parameters: { type: 'object', properties: {} }, returns: tool.returns || null,
            view: !!tool.view,
        }]);
        return tools.length ? { id: this.id, tools, replaces: active.flatMap(tool => tool.replaces || []) } : null;
    },
    /** Whether the tools that are on here serve the turns the other devices on
     *  this chat start too. Off until the user says so HERE: the agent would act
     *  on this device with nobody watching. */
    get shared() {
        return localStorage.getItem(DEVICE_SHARED_KEY) === '1';
    },
    share(on) {
        localStorage.setItem(DEVICE_SHARED_KEY, on ? '1' : '0');
        this.onchange?.();
    },
    /** What is lent to them: declaration(), or null. The position of a PC is
     *  not the user's when they write from the street: the model is told. */
    lending() {
        const own = this.shared && this.declaration();
        return own ? { ...own, tools: own.tools.map(tool => (
            { ...tool, description: tool.description.replace(THIS_DEVICE, OTHER_DEVICE) })) } : null;
    },
    /** A call from the turn of another device. */
    answerLent(call) {
        return this.answer(call, this.shared ? this.active() : []);
    },
    /** The labels of the tools another device lends, each once. VS Code's are
     *  named after their group; the others with no entry here are the browser
     *  extension's. */
    labels(names) {
        return [...new Set(names.map(name => i18n(DEVICE_TOOL_LIST.find(
            tool => tool.name === name || name.startsWith(tool.name + '_'))?.label || 'chat.deviceBrowser')))];
    },
    /** Run the tool a `device_call` event asks for and send the answer back.
     *  A call that is closed (a replayed turn) or meant for another browser
     *  is not ours to answer. */
    async answer(call, offered = this.active()) {
        if (!call.open || call.device !== this.id) return;
        const tool = offered.find(each => each.name === call.tool || each.tools?.some(one => one.name === call.tool));
        let body;
        try {
            body = tool ? await tool.run(call.arguments || {}, call.tool) : { error: 'not available' };
        } catch (error) {
            // NotAllowedError (media) and code 1 (position): the permission went.
            body = { error: error.name === 'NotAllowedError' || error.code === 1 ? 'user declined' : 'not available' };
        }
        App.api('POST', '/chat/device-result/' + encodeURIComponent(call.id), body).catch(() => null);
    },
};

try {
    const remembered = JSON.parse(localStorage.getItem(DEVICE_TOOLS_KEY) || '[]');
    for (const tool of DEVICE_TOOL_LIST) {
        if (tool.remembered && remembered.includes(tool.name)) DeviceTools._on.add(tool.name);
    }
} catch { /* a broken entry is "nothing on" */ }

/* The extension's side panel holds this page in a frame. Only an extension
 * page can be that parent: a web page that framed the chat has an http(s)
 * origin, and gets no tools of the user's tab. */
if (window.parent !== window) {
    window.addEventListener('message', event => {
        const browser = DEVICE_TOOL_LIST.find(tool => tool.name === 'browser');
        if (event.source !== window.parent || !/^(chrome|moz)-extension:\/\//.test(event.origin)
            || event.data?.type !== 'myagent-extension' || !Array.isArray(event.data.tools) || !event.ports[0]) return;
        browser.port = event.ports[0];
        DeviceTools.lend('browser', event.data.tools);
    });
    window.parent.postMessage({ type: 'myagent-ready' }, '*');
}
