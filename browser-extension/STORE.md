# Publishing in the stores

The texts to paste in the Chrome Web Store developer dashboard, field by
field; [Firefox's store](#firefox) takes the same ones, with the differences at
the end. The listing's name and short description come from the extension
itself (`_locales/*/messages.json`).

## Package

Raise `version` in `shared/manifest.json` first (every upload needs a new
one), then run `python3 build.py` in this folder. The package is
`dist/myagent-browser-extension-chrome-<version>.zip`.

## Store listing

**Category:** Productivity → Tools. **Language:** English (the other four
come from `_locales`).

**Homepage URL:** <https://github.com/speleoalex/myagent/tree/main/browser-extension>
**Support URL:** <https://github.com/speleoalex/myagent/issues>

**Graphic assets:** store icon 128×128, one to five screenshots 1280×800,
small promo tile 440×280, marquee 1400×560 (optional), promo video as a
YouTube link (optional).

**Description (English):**

```text
MyAgent in your browser's side panel.

Chat with your own MyAgent assistant next to the page you are on, and let it work in the tab for you:
• open web pages
• read and summarize what is on the page
• click links and buttons
• fill in and submit forms
• look at the page, with models that can see images

You ask in words ("sign me up with my name and email", "what does this page say about prices?") and the agent goes on by itself until it is done. The element it acts on is outlined in orange for a moment, so you can follow what it does.

MyAgent is a free, open-source (MIT) AI agent platform that runs on your own computer or server, with local models (llama.cpp, Ollama) or the cloud provider you choose. This extension is its side panel, so it needs a MyAgent server: install it from https://github.com/speleoalex/myagent, then set its address in the extension's options if it is not http://127.0.0.1:8888. In MyAgent, switch on "Can use the tools of the user's device" for the agent you chat with.

Private by design
The extension has no servers of its own and no analytics. What the agent reads goes only to the MyAgent server you set, and from there to the model you chose: with a local model, nothing leaves your network. The agent touches the tab only while it answers a message you sent, and the × on the "Browser tab" label takes the tab away from it.

Made for small models
The page becomes lines of text with numbered links, buttons and fields, and the model answers with a number. A 4B model running on a Jetson Orin Nano fills in real forms this way.
```

**Description (Italian):**

```text
MyAgent nel pannello laterale del browser.

Chatta con il tuo assistente MyAgent accanto alla pagina che stai guardando e lascia che lavori nella scheda al posto tuo:
• apre pagine web
• legge e riassume il contenuto della pagina
• clicca link e pulsanti
• compila e invia moduli
• guarda la pagina, con i modelli che vedono le immagini

Chiedi a parole ("iscrivimi con il mio nome e la mia email", "cosa dice questa pagina sui prezzi?") e l'agente va avanti da solo fino alla fine. L'elemento su cui agisce si colora di arancione per un attimo, così puoi seguire cosa fa.

MyAgent è una piattaforma di agenti AI libera e open source (MIT) che gira sul tuo computer o sul tuo server, con modelli locali (llama.cpp, Ollama) o con il fornitore cloud che scegli tu. Questa estensione è il suo pannello laterale, quindi serve un server MyAgent: installalo da https://github.com/speleoalex/myagent e, se non è su http://127.0.0.1:8888, indica il suo indirizzo nelle opzioni dell'estensione. In MyAgent, accendi "Può usare gli strumenti del dispositivo dell'utente" per l'agente con cui chatti.

Privata per costruzione
L'estensione non ha server propri né statistiche. Ciò che l'agente legge va solo al server MyAgent che hai indicato, e da lì al modello che hai scelto: con un modello locale non esce niente dalla tua rete. L'agente tocca la scheda solo mentre risponde a un tuo messaggio, e la × sull'etichetta "Scheda del browser" gliela toglie.

Pensata per i modelli piccoli
La pagina diventa righe di testo con link, pulsanti e campi numerati, e il modello risponde con un numero. Un modello da 4B che gira su una Jetson Orin Nano compila così moduli veri.
```

## Privacy practices

**Single purpose:**

```text
Lets the user's own MyAgent assistant, chatting in Chrome's side panel, use the page in the tab the panel was opened on: open pages, read them, click links and buttons, fill in forms.
```

**Permission justifications:**

| Permission | Justification |
|---|---|
| `sidePanel` | The extension's whole interface is MyAgent's chat in the side panel, next to the page the agent works on. |
| `scripting` | When the agent calls a tool while answering a message the user sent, the extension injects its bundled page.js into the tab the panel was opened on, to read the page as text with numbered links, buttons and fields, and to click or type into the element the agent names. Nothing is injected otherwise. |
| `storage` | Keeps the addresses of the user's MyAgent servers, which one is in use, the names of the panel's own chats (random tokens, so opening the panel never disturbs a chat open in a MyAgent tab) and, until the browser closes, which tab has which chat and server. |
| Host permission (`<all_urls>`) | The agent works on whatever page the user has open or asks it to open, so the extension must be able to run its page reader (scripting.executeScript) and take a picture of the visible tab (tabs.captureVisibleTab) on any site. It does so only on the tab the panel was opened on, and only when the agent calls a tool while answering a message the user sent. |

**Remote code:** No. All the extension's code is in the package.

**Data usage:** tick *Website content* and *Web history* (the page's text,
pictures and address go to the user's own MyAgent server). Nothing else.
Tick the three certifications: no sale or transfer to third parties, no use
unrelated to the single purpose, no creditworthiness or lending.

**Privacy policy URL:** <https://github.com/speleoalex/myagent/blob/main/browser-extension/PRIVACY.md>

## Distribution

Free, public, all regions. *Unlisted* first is a way to try the store
version before anyone can find it.

## Test instructions (for the reviewers)

```text
The extension is the side panel of MyAgent, a self-hosted AI agent server, and needs one to do anything.

1. Install MyAgent (Linux or macOS):
   curl -fsSL https://raw.githubusercontent.com/speleoalex/myagent/main/install.sh | bash
   or with Docker: git clone https://github.com/speleoalex/myagent && cd myagent && docker compose up -d --build
   It answers at http://127.0.0.1:8888.
2. In MyAgent, Settings → Models: add a model (an OpenAI-compatible or Anthropic API key, or a local Ollama / llama.cpp).
3. Agents → the agent you will chat with (Master Agent is there by default): switch on "Can use the tools of the user's device", then Save. It is off by default: without it the extension is a chat with no access to the page.
4. Click the extension's toolbar button: MyAgent's chat opens in the side panel. Pick that same agent. The label "Browser tab" above the message box shows the tools are on.
5. Open https://httpbin.org/forms/post in the tab and write in the panel: "Fill in the form on this page for John Smith, phone 555-0142, email john@example.com: a large pizza with bacon, delivery at 19:30. Then submit it."

If the server has an API key (Settings → API key), the panel asks for it: type the key there.

About the frame in the side panel: it shows the MyAgent server's own web page (the user's server, by default on 127.0.0.1) and has no access to extension APIs. The extension gives it a MessagePort, and only when the frame's origin is the address set in the options. Through that port the page can ask for one of six actions implemented in the package (sidepanel.js, page.js): open_page, go_back, read_page, click, type_text, look_at_page. No code is fetched or evaluated: the page only picks the action and its arguments (an address, an element number, a text).
```

## Firefox

On <https://addons.mozilla.org/developers/>, with
`dist/myagent-browser-extension-firefox-<version>.zip`. The listing, the privacy
policy and the test instructions are those above, with "sidebar" for "side
panel". What differs:

- **Platform:** Firefox for desktop only. Firefox for Android has no sidebar.
- **Data:** the manifest declares *website content* and *browsing activity*
  (`data_collection_permissions`), and Firefox shows them at installation: they
  go to the user's own MyAgent server.
- **Permissions:** there is no `sidePanel`. Firefox lets the user take the web
  sites away; the sidebar then shows a button that asks for them again.
- **Source code:** answer *Yes*, because `build.py` generates `manifest.json`
  from two files; everything else is copied as it is. Upload what this makes,
  from this folder, once the version is committed:
  `git archive --format=zip -o dist/source.zip HEAD README.md PRIVACY.md build.py shared chrome firefox`
- **The extension's ID** in `firefox/manifest.json` can never change once
  published.
