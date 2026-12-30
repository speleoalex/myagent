# MyAgent browser extension

MyAgent's chat in the side panel of a Chromium-based browser, with the tab
you opened it on as its tools: the agent opens pages, reads them, clicks
links and fills in forms. The panel's chat is its own: opening the panel never
takes the conversation open in a MyAgent tab with it.

![MyAgent's chat in the side panel: asked for the first Beatles album, the agent opens its Wikipedia page in the tab](extension.png)

https://github.com/user-attachments/assets/f30b1892-9642-491e-b674-3ac41051afc7

*With a cloud model, DeepSeek V4.1 Flash.*

https://github.com/user-attachments/assets/2a24b3a4-7a7a-48d0-8861-acf391e392d9

*With the 4B model on a laptop GPU, Qwen3.5 4B.*

Installation and use: [docs/TOOLS.md → The browser extension](../docs/TOOLS.md#the-browser-extension).
What it reads and where that goes: [PRIVACY.md](PRIVACY.md). Publishing it
in the Chrome Web Store: [STORE.md](STORE.md).

| File | What it does |
|---|---|
| `sidepanel.js` | the chat in a frame (its own slot of the chat, `#/chat?slot=`), the six tools and the handshake that lends them to it |
| `page.js` | injected into the tab: reads the page with numbered elements, clicks, writes |
| `settings.js`, `options.js` | the addresses of MyAgent and the one in use |
| `background.js` | the toolbar button opens the panel of that tab |
| `PRIVACY.md`, `STORE.md` | privacy policy, and the texts of the store listing |

The chat's side of the handshake is in `ui/lib/device-tools.js`.
