"""An HTML file as Markdown: pandoc when installed, else the text alone."""
import re
from html.parser import HTMLParser
from pathlib import Path

from readerkit import count, Document, ReaderError, Section, have, lines, run_cmd

BLOCKS = {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
          "section", "article", "header", "footer", "table", "ul", "ol", "pre"}
SKIPPED = {"script", "style", "head", "noscript", "svg"}


class _Text(HTMLParser):
    """The fallback: visible text, a line per block element."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIPPED:
            self.skip += 1
        elif tag in BLOCKS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIPPED and self.skip:
            self.skip -= 1
        elif tag in BLOCKS:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def read(path: Path, ctx) -> Document:
    text = None
    if have("pandoc"):
        rc, out, _ = run_cmd(["pandoc", "-f", "html", "-t", "gfm", "--wrap=none", str(path)],
                             timeout=60)
        if rc == 0:
            # An embedded picture is kilobytes of base64 the model cannot see.
            text = re.sub(r"!\[([^\]]*)\]\(data:[^)]*\)", r"![\1](embedded picture)",
                          out.decode(errors="replace"))
    if text is None:
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise ReaderError(f"cannot open {path.name} ({e.strerror or e})") from e
        parser = _Text()
        parser.feed(raw)
        text = "\n".join(" ".join(line.split()) for line in "".join(parser.out).split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    numbered = lines(text)
    return Document(kind="html", sections=[Section(load=lambda: numbered)],
                    summary=f"web page, {count(len(numbered), 'line')}")
