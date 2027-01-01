'use strict';
/* A whole chat as one HTML file that needs nothing else: no server, no
 * network, no script of its own. It holds the conversation as it reads:
 * what was written, the pictures, the pages the agent made, the sources.
 * Reasoning and tool calls stay out (their results can carry anything a tool
 * read, and the file is made to be passed on), and any other delivered file
 * is only named.
 *
 * No URL of this server may end up in it: those carry the API key
 * (App.mediaUrl). Pictures are drawn with their address in `data-embed`, and
 * embedPictures replaces it with the bytes, or drops the picture.
 */
const EXPORT_STYLE = `
:root { color-scheme: light dark; --text: #17201a; --quiet: #5c665f; --page: #f4f6f4; --box: #fff; --line: #d5dcd6; --mine: #e3eae4; --link: #1d5fa8; }
@media (prefers-color-scheme: dark) { :root { --text: #e4e9e5; --quiet: #9aa59d; --page: #141816; --box: #1d2320; --line: #353d38; --mine: #29332d; --link: #8ab8ec; } }
* { box-sizing: border-box; }
body { margin: 0 auto; padding: 2rem 1rem 4rem; max-width: 50rem; background: var(--page); color: var(--text); font: 1rem/1.6 "Atkinson Hyperlegible Next", system-ui, sans-serif; overflow-wrap: anywhere; }
a { color: var(--link); }
header { margin-bottom: 2rem; padding-bottom: 1rem; border-bottom: 1px solid var(--line); }
header h1 { margin: 0 0 .25rem; font-size: 1.6rem; line-height: 1.25; }
header p, .who, .note, figcaption { margin: 0; color: var(--quiet); font-size: .875rem; }
article, article.note { margin: 0 0 1.75rem; }
.mine { margin-left: 15%; padding: .75rem 1rem; border-radius: .75rem; background: var(--mine); }
.who strong { color: var(--text); }
.said { white-space: pre-wrap; }
.answer { font-family: "Source Sans 3", system-ui, sans-serif; font-size: 1.125rem; }
.answer h1, .answer h2, .answer h3, .answer h4 { margin: 1.5em 0 .5em; font-size: 1.2em; line-height: 1.3; }
.answer h1 { font-size: 1.4em; }
pre { overflow-x: auto; padding: .75rem 1rem; border: 1px solid var(--line); border-radius: .5rem; background: var(--box); font-size: .875rem; overflow-wrap: normal; }
code { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: .9em; }
table { display: block; max-width: 100%; overflow-x: auto; border-collapse: collapse; overflow-wrap: normal; }
th, td { padding: .35rem .65rem; border: 1px solid var(--line); text-align: left; vertical-align: top; }
blockquote { margin: 1em 0; padding-left: 1rem; border-left: 3px solid var(--line); color: var(--quiet); }
img { display: block; max-width: 100%; height: auto; margin: .75rem 0 .25rem; border-radius: .5rem; }
figure { margin: 0; }
iframe { display: block; width: 100%; height: 26rem; resize: vertical; margin-top: .75rem; border: 1px solid var(--line); border-radius: .5rem; background: #fff; }
.sources { margin-top: 1rem; font-size: .875rem; }
.sources ol { margin: .25rem 0 0; padding-left: 1.5rem; }
@media print { body { padding: 0; max-width: none; background: none; } .mine { break-inside: avoid; } img { break-inside: avoid; } }
`;

/** A date and time in full: the file is read on another day.
 *  @param {string | null} [iso] */
function fullDate(iso) {
    const date = new Date(iso || '');
    return isNaN(date.getTime()) ? ''
        : date.toLocaleString(I18n.getDateLocale(), { dateStyle: 'medium', timeStyle: 'short' });
}

/** The bytes behind `url` as a data: URI, or null when they cannot be had.
 *  @param {string} url
 *  @returns {Promise<string | null>} */
async function dataUri(url) {
    if (url.startsWith('data:')) return url;
    try {
        const response = await fetch(url);
        if (!response.ok) return null;
        const blob = await response.blob();
        return await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result));
            reader.onerror = () => reject(reader.error);
            reader.readAsDataURL(blob);
        });
    } catch {
        return null;
    }
}

/** An answer's Markdown with its pictures still to embed. Parsed in a
 *  template, which loads nothing.
 *  @param {string} text */
function answerHtml(text) {
    const box = document.createElement('template');
    box.innerHTML = Markdown.render(text);
    for (const image of /** @type {NodeListOf<HTMLImageElement>} */ (box.content.querySelectorAll('img'))) {
        const plain = Object.assign(document.createElement('img'), { alt: image.alt });
        plain.dataset.embed = App.fileUrl(image.dataset.path);
        image.replaceWith(plain);
    }
    return box.innerHTML;
}

/** Put the bytes in every picture under `root`; one that cannot be read
 *  leaves its name.
 *  @param {Element} root */
async function embedPictures(root) {
    await Promise.all([.../** @type {NodeListOf<HTMLImageElement>} */ (root.querySelectorAll('img'))].map(async image => {
        const data = await dataUri(image.dataset.embed || '');
        delete image.dataset.embed;
        if (data) image.src = data;
        else (image.closest('figure') || image).replaceWith(`${image.alt} (${i18n('chat.resourceMissing')})`);
    }));
}

/** @param {{ title: string, src: string }} props */
const Picture = ({ title, src }) => html`<figure><img alt=${title} data-embed=${src} /><figcaption>${title}</figcaption></figure>`;

/** @param {{ resource: Delivered, pages: Map<string, string> }} props */
function ExportedResource({ resource, pages }) {
    const title = deliveredTitle(resource);
    if (resource.url) {
        const href = webUrl(resource.url);
        return html`<p>${href ? html`<a href=${href.href}>${title}</a>` : title}</p>`;
    }
    if (isImage(resource)) return html`<${Picture} title=${title} src=${App.fileUrl(resource.path)} />`;
    const page = pages.get(resource.path);
    // The same sandbox as in the chat: the page's scripts run in an origin
    // of their own.
    if (page !== undefined) return html`<iframe title=${title} sandbox="allow-scripts" srcdoc=${page}></iframe>`;
    return html`<p class="note">${i18n('chat.exportFileLeftOut', { name: title })}</p>`;
}

/** @param {{ msg: Message, name: (id: string) => string, pages: Map<string, string> }} props */
function ExportedMessage({ msg, name, pages }) {
    if (msg.role === 'user' && msg.job) return html`<article class="note">${jobOutcome(msg, name).text}</article>`;
    if (msg.role === 'user') {
        return html`<article class="mine">
            <p class="who"><strong>${i18n('chat.exportYou')}</strong> ${fullDate(msg.ts)}</p>
            ${msg.attachments.map(attachment => attachment.kind === 'image' && attachment.data
                ? html`<${Picture} title=${attachment.name} src=${attachment.data} />`
                : html`<p class="note">${i18n('chat.exportFileLeftOut', { name: attachment.name })}</p>`)}
            ${msg.text && html`<div class="said">${msg.text}</div>`}
        </article>`;
    }
    if (msg.role !== 'assistant') return html`<article class="note">${msg.text}</article>`;
    const text = answerText(msg);
    return html`<article>
        <p class="who"><strong>${name(msg.agentId || msg.turnAgent || '')}</strong> ${fullDate(msg.ts)}</p>
        ${text && html`<div class="answer" dangerouslySetInnerHTML=${{ __html: answerHtml(text) }} />`}
        ${msg.stopped && html`<p class="note">${i18n('chat.stopped')}</p>`}
        ${msg.resources.map(resource => html`<${ExportedResource} resource=${resource} pages=${pages} />`)}
        ${msg.sources.length > 0 && html`<div class="sources">${i18n('chat.sources')}
            <ol>${msg.sources.map(source => {
                const href = source.url && webUrl(source.url);
                return html`<li>${href ? html`<a href=${href.href}>${deliveredTitle(source)}</a>` : deliveredTitle(source)}
                    ${source.images.filter(image => !text.includes(image.path)).map(image =>
                        html`<${Picture} title=${image.title || deliveredTitle(source)} src=${App.fileUrl(image.path)} />`)}</li>`;
            })}</ol></div>`}
    </article>`;
}

/** The pages the answers show inline, by path. One that cannot be read is
 *  left out, and is then named like any other file.
 *  @param {Message[]} messages
 *  @returns {Promise<Map<string, string>>} */
async function inlinePages(messages) {
    const pages = new Map();
    const paths = messages.flatMap(msg => msg.role === 'assistant' ? msg.resources.filter(isInlinePage) : [])
        .map(resource => resource.path);
    await Promise.all([...new Set(paths)].map(async path => {
        const page = await fetchPage(path).catch(() => null);
        if (page !== null) pages.set(path, page);
    }));
    return pages;
}

/** Download the chat on screen as one HTML file.
 *  @param {{ title: string, agent: string, messages: Message[], name: (id: string) => string }} chat */
async function exportChat({ title, agent, messages, name }) {
    const pages = await inlinePages(messages);
    const body = document.createElement('body');
    render(html`
        <header><h1>${title}</h1><p>${agent}. ${i18n('chat.exportedOn', { date: fullDate(localIso()) })}</p></header>
        <main>${messages.map(msg => html`<${ExportedMessage} msg=${msg} name=${name} pages=${pages} />`)}</main>`, body);
    await embedPictures(body);
    const page = `<!DOCTYPE html>
<html lang="${I18n.locale}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${App.esc(title)}</title>
<style>${EXPORT_STYLE}</style>
</head>
${body.outerHTML}
</html>
`;
    render(null, body);
    const file = title.replace(/[\\/:*?"<>|\s\x00-\x1f]+/g, ' ').trim().slice(0, 60).trim();
    saveFile(new Blob([page], { type: 'text/html' }), `${file || 'chat'} ${localIso().slice(0, 10)}.html`);
}
