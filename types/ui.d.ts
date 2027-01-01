/* What the UI gets from outside its own files, for the editor and for
 * `tsc -p jsconfig.json`. Never served and never shipped: the UI has no build
 * step, the browser reads none of this.
 *
 * The UI's own types are JSDoc, written beside the code they describe. Its
 * files are plain scripts sharing one scope, so a @typedef in one of them is
 * known to all the others, like the functions are.
 */

/** What html`...` gives back. */
interface VNode {
    type: any;
    props: Record<string, any>;
    key: any;
}

/** Whatever can be drawn. `cond && html`...`` leaves a false where it stands,
 *  and a list is drawn item by item. */
type Child = VNode | string | number | boolean | null | undefined | Child[];

/** The second half of a useState pair. */
type SetState<S> = (next: S | ((current: S) => S)) => void;

/** ui/vendor/preact/htm-preact.umd.js: the part the UI uses. */
declare const htmPreact: {
    html(strings: TemplateStringsArray, ...values: any[]): VNode;
    render(tree: Child, parent: Element | DocumentFragment): void;
    useState<S = any>(initial?: S | (() => S)): [S, SetState<S>];
    useEffect(effect: () => void | (() => void), deps?: readonly any[]): void;
    useLayoutEffect(effect: () => void | (() => void), deps?: readonly any[]): void;
    useRef<T = any>(initial?: T): { current: T };
};

declare const bootstrap: any;
declare const katex: any;

/* The pages hold HTML only, so what a selector finds is an HTML element. The
 * DOM's own types answer Element, which knows no style, dataset or focus(). */
interface ParentNode {
    querySelector(selectors: string): HTMLElement | null;
    querySelectorAll(selectors: string): NodeListOf<HTMLElement>;
}
interface Element {
    closest(selectors: string): HTMLElement | null;
}

/** Safari on iOS says this way that the page runs from the home screen. */
interface Navigator {
    standalone?: boolean;
}

/* Chromium's, and not in the DOM's own types. */
interface Document {
    featurePolicy?: { allowsFeature(feature: string): boolean };
}
