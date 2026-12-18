/* The code on trial (server/boot_guard.py), on every page: how long is left
 * to keep the change, and the two answers. Mounted once by the frame. Shown
 * only for a timed trial whose server is up: the guard at boot needs nobody. */

function TrialBar() {
    const [state, reload] = useApi('/restore/trial');
    const [left, setLeft] = useState(null);
    const [phase, setPhase] = useState('');   // '' | undoing | expired | timeout
    const timer = useRef();
    useEffect(() => () => clearTimeout(timer.current), []);
    const trial = state && state.trial;
    const seconds = trial ? trial.remaining_s : null;
    // The deadline as this browser's clock sees it, set again at every answer.
    useEffect(() => {
        if (seconds === null || seconds === undefined) return setLeft(null);
        const end = Date.now() + seconds * 1000;
        const tick = () => setLeft(Math.max(0, Math.round((end - Date.now()) / 1000)));
        tick();
        const every = setInterval(tick, 1000);
        return () => clearInterval(every);
    }, [state]);
    // Kept or undone from another tab, or by the agent: the bar follows.
    useInterval(reload, left !== null && !phase ? 30000 : 0);
    useEffect(() => {
        if (left !== 0 || phase) return;
        setPhase('expired');
        reloadAfterRestart(state.boot_id, timer, () => setPhase('timeout'));
    }, [left]);
    if (left === null && !phase) return null;

    const keep = async () => {
        try {
            await App.api('POST', '/restore/trial/keep');
            App.toast(i18n('trial.kept'), 'success');
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };
    const undo = async () => {
        if (!await confirmDialog({ text: i18n('trial.undoConfirm'), action: i18n('trial.undo'), danger: true })) return;
        try {
            const answer = await App.api('POST', '/restore/trial/undo');
            if (!answer.restarting) return App.toast(i18n('trial.restartNeeded'), 'warning');
            setPhase('undoing');
            reloadAfterRestart(answer.boot_id, timer, () => setPhase('timeout'));
        } catch (error) {
            App.toast(error.message, 'danger');
            reload();
        }
    };
    const clock = `${Math.floor((left || 0) / 60)}:${String((left || 0) % 60).padStart(2, '0')}`;
    const text = phase ? i18n('trial.' + phase) : html`${i18n('trial.text', { time: clock })}
        ${trial.reason && html` <small class="text-secondary">(${trial.reason})</small>`}`;
    return html`<${NoticeBar} icon="bi-hourglass-split" text=${text} edge>
        ${!phase && html`
            <button type="button" class="btn btn-sm btn-success" onClick=${keep}>${i18n('trial.keep')}</button>
            <button type="button" class="btn btn-sm btn-outline-danger" onClick=${undo}>${i18n('trial.undo')}</button>`}
    <//>`;
}
