# MyAgent browser extension

MyAgent's chat in the side panel of a Chromium-based browser, with the tab
you are looking at as its tools: the agent opens pages, reads them, clicks
links and fills in forms.

![MyAgent's chat in the side panel: asked for the first Beatles album, the agent opens its Wikipedia page in the tab](extension.png)

Installation and use: [docs/TOOLS.md → The browser extension](../docs/TOOLS.md#the-browser-extension).
What it reads and where that goes: [PRIVACY.md](PRIVACY.md). Publishing it
in the Chrome Web Store: [STORE.md](STORE.md).

| File | What it does |
|---|---|
| `sidepanel.js` | the chat in a frame, the six tools and the handshake that lends them to it |
| `page.js` | injected into the tab: reads the page with numbered elements, clicks, writes |
| `settings.js`, `options.js` | the addresses of MyAgent and the one in use |
| `background.js` | the toolbar button opens the panel |
| `PRIVACY.md`, `STORE.md` | privacy policy, and the texts of the store listing |

The chat's side of the handshake is in `ui/lib/device-tools.js`.
