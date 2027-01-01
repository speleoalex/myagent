/** The user's message the text on screen answers, kept in sight at the top of
 *  the chat once it has scrolled away: a long answer is read next to its
 *  question. A click goes back to it. It lies over the messages and takes no
 *  room of its own, so showing it never moves the text being read.
 *  `asked` are the user's messages in the order they are drawn (`.msg-user`).
 *  @param {{ box: { current?: HTMLElement }, asked: UserMessageData[] }} props */
function AskedBar({ box, asked }) {
    const [shown, setShown] = useState(-1);
    const bubbles = () => [...box.current.querySelectorAll(':scope > .msg-user')];
    // After every draw (an answer that grows moves the text without a scroll
    // of the reader's), on scroll, and when the box changes size.
    useEffect(() => {
        const element = box.current;
        const place = () => {
            const { top } = element.getBoundingClientRect();
            const places = bubbles().map(bubble => bubble.getBoundingClientRect());
            const above = places.filter(place => place.bottom <= top).length;
            // The next question is where the bar would lie: never cover it.
            const covers = places[above]?.top < top + ASKED_ROOM;
            setShown(element.clientHeight < ASKED_MIN_HEIGHT || covers ? -1 : above - 1);
        };
        place();
        element.addEventListener('scroll', place, { passive: true });
        const observer = new ResizeObserver(place);
        observer.observe(element);
        return () => { element.removeEventListener('scroll', place); observer.disconnect(); };
    });
    const message = asked[shown];
    const text = message && (message.text || message.attachments.map(attachment => attachment.name).join(', '));
    return text && html`<div class="chat-asked">
        <button type="button" class="msg msg-user" title=${i18n('chat.backToQuestion')}
                onClick=${() => bubbles()[shown]?.scrollIntoView({ block: 'start' })}><span>${text}</span></button>
    </div>`;
}

// Below this height the chat has no room to give: two lines would cover too
// much of it (a phone on its side, the keyboard open).
const ASKED_MIN_HEIGHT = 400;
// What the bar takes at most, its distance from the top included.
const ASKED_ROOM = 80;
