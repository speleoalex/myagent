# MyAgent browser extension: privacy policy

Last updated: 30 December 2026

The MyAgent extension shows a chat of your own MyAgent server in the
browser's side panel, and lets the agent you chat with use the page in your
tab. This page says what it reads, where that goes and what it keeps.

## What the extension reads

Only when the agent calls one of its tools, during the answer to a message
you sent in the panel, the extension reads the tab you opened the panel on, also
while you are looking at another one:

- the page's address and title;
- the page's visible text, with its links, buttons and form fields numbered
  so the agent can point at them. A field's current value is included;
  a password field's value never is (it reads `***`);
- with `look_at_page`, a picture of the visible part of the page.

It reads nothing from other tabs, and nothing while no answer is running. The label **Browser tab** above the message box
shows the tools are on; its **×** takes them away from the agent.

## Where it goes

To the MyAgent server in use, chosen among those you added in the
extension's options (`http://127.0.0.1:8888`, your own computer, unless you
change it), and to no one else. The extension has no servers of its own, no analytics and no
tracking. The developers of MyAgent receive nothing.

Your MyAgent server passes what it reads to the language model you chose in
MyAgent. With a local model (llama.cpp, Ollama) nothing leaves your machine or
network. With a cloud provider, that provider's privacy policy applies to what
it receives. MyAgent keeps your chats, tool results included, on your server,
where you can delete them.

## What it keeps

In the browser's extension storage: the addresses of the MyAgent servers you
added, which one is in use, the random names of the panel's own chats and,
until the browser closes, which tab has which chat and server. Nothing else. (The chats
themselves live on your MyAgent server, with your other chats.)

## What it does on a page

It clicks, types in fields and opens addresses only when the agent asks, while
answering you. It acts as you, with your logins, so give tasks you would do
yourself.

## Use of data

Data read from your pages is used only to answer the request you made in the
chat. It is not sold, not shared with third parties, not used for advertising
or to determine creditworthiness, and not used for anything outside the
extension's single purpose. In Firefox the installation prompt names it as
website content and browsing activity. This follows the Chrome Web Store
[User Data Policy](https://developer.chrome.com/docs/webstore/program-policies/user-data-faq),
including its [Limited Use](https://developer.chrome.com/docs/webstore/program-policies/limited-use)
requirements.

## Contact

Questions and requests: <https://github.com/speleoalex/myagent/issues>.
The source code of the extension is public:
<https://github.com/speleoalex/myagent/tree/main/browser-extension>.
