"""Turn the `data` of email parts into readable plain text.

Gmail returns `body.data` as base64url (often without padding). Here it is
decoded and, for `text/html` parts, the markup is converted to text keeping
the structure: <br> is a line break, <p>/<h1>... are paragraphs, <li> is a
bullet, etc. Only the standard library is used.
"""

import base64
import binascii
import re
from collections.abc import Iterable, Sequence
from html.parser import HTMLParser
from typing import Protocol

from app.modules.email_processing.exceptions import EmailDecodeError

PLAIN_MIME = "text/plain"
HTML_MIME = "text/html"

# Invisible characters that marketing emails use as padding (zero width, soft hyphen...).
_INVISIBLE_RE = re.compile(
    r"[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u2060-\u2064\ufeff]"
)
_WHITESPACE_RE = re.compile(r"\s+")
_TRAILING_SPACES_RE = re.compile(r"[ \t]+\n")
_EXTRA_NEWLINES_RE = re.compile(r"\n{3,}")


class EmailPartLike(Protocol):
    """Anything with the shape of an email part (EmailPart model or schemas)."""

    @property
    def mime_type(self) -> str: ...

    @property
    def data(self) -> str | None: ...


# --- Decoding -----------------------------------------------------------------------


def decode_base64(data: str, charset: str | None = None) -> str:
    """Decode base64url (Gmail) or standard base64, padded or not, into text.

    Without a known charset it tries UTF-8 and falls back to cp1252, the usual
    culprit when an email is not UTF-8.
    """
    cleaned = "".join(data.split()).rstrip("=").replace("-", "+").replace("_", "/")
    cleaned += "=" * (-len(cleaned) % 4)
    try:
        raw = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise EmailDecodeError(str(exc)) from exc

    if charset:
        try:
            return raw.decode(charset, errors="replace")
        except LookupError:  # unknown charset name: fall through to the guesses
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


# --- HTML -> text ---------------------------------------------------------------------

# Tags whose content is never visible text.
_SKIP_TAGS = frozenset(
    {"script", "style", "head", "title", "noscript", "template", "svg"}
)
# Paragraph-like blocks: separated by a blank line.
_PARAGRAPH_TAGS = frozenset(
    {"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "hr"}
)
# Other blocks: start and end on their own line.
_BLOCK_TAGS = frozenset(
    {
        "div", "section", "article", "header", "footer", "nav", "aside", "main",
        "ul", "ol", "dl", "dt", "dd", "table", "thead", "tbody", "tfoot", "tr",
        "form", "fieldset", "address", "figure", "figcaption", "center",
    }
)  # fmt: skip
_CELL_TAGS = frozenset({"td", "th"})


class _HTMLToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(
            convert_charrefs=True
        )  # &amp; &nbsp; &#8217; ... already resolved
        self._out = ""
        self._skip_depth = 0
        self._pre_depth = 0

    # Output helpers -----------------------------------------------------------

    def _ensure_newlines(self, count: int) -> None:
        """Make the output end with at least `count` line breaks (never at the start)."""
        self._out = self._out.rstrip(" \t")
        if not self._out:
            return
        missing = count - (len(self._out) - len(self._out.rstrip("\n")))
        if missing > 0:
            self._out += "\n" * missing

    def _write(self, text: str) -> None:
        if self._pre_depth:
            self._out += text
            return
        text = _WHITESPACE_RE.sub(" ", text)
        if not self._out or self._out[-1] in " \n":
            text = text.lstrip(" ")
        self._out += text

    # HTMLParser callbacks ---------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return

        if tag == "br":
            self._out = self._out.rstrip(" \t") + "\n"
        elif tag in _PARAGRAPH_TAGS:
            self._ensure_newlines(2)
            if tag == "pre":
                self._pre_depth += 1
            elif tag == "hr":
                self._out += "----------"
                self._ensure_newlines(2)
        elif tag == "li":
            self._ensure_newlines(1)
            self._out += "- "
        elif tag in _BLOCK_TAGS:
            self._ensure_newlines(1)
        elif tag in _CELL_TAGS:
            if self._out and self._out[-1] not in " \n":
                self._out += " "
        elif tag == "img":
            alt = dict(attrs).get("alt")
            if alt and alt.strip():
                self._write(f" {alt.strip()} ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # <br/>, <hr/>, <img/>: same as the open tag, but never touches the skip counter.
        if tag not in _SKIP_TAGS:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return

        if tag in _PARAGRAPH_TAGS:
            if tag == "pre":
                self._pre_depth = max(0, self._pre_depth - 1)
            self._ensure_newlines(2)
        elif tag in _BLOCK_TAGS or tag == "li":
            self._ensure_newlines(1)

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._write(data)

    def text(self) -> str:
        return self._out


def html_to_text(html: str) -> str:
    """Convert an HTML fragment or document into readable plain text."""
    parser = _HTMLToText()
    parser.feed(html)
    parser.close()
    return normalize_text(parser.text())


def normalize_text(text: str) -> str:
    """Tidy plain text: \\r\\n -> \\n, no invisible chars, at most one blank line in a row."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = _INVISIBLE_RE.sub("", text)
    text = _TRAILING_SPACES_RE.sub("\n", text)
    text = _EXTRA_NEWLINES_RE.sub("\n\n", text)
    return text.strip()


# --- Parts -> text ------------------------------------------------------------------


def part_to_text(part: EmailPartLike) -> str | None:
    """Plain text of one part; None if it has no data or is not text/plain or text/html."""
    if not part.data:
        return None
    mime_type = part.mime_type.lower()
    if mime_type == PLAIN_MIME:
        return normalize_text(decode_base64(part.data))
    if mime_type == HTML_MIME:
        return html_to_text(decode_base64(part.data))
    return None


def extract_body_text(parts: Sequence[EmailPartLike] | Iterable[EmailPartLike]) -> str:
    """Body of the email as plain text.

    text/plain parts are preferred; text/html is only converted when there is no
    plain version (in multipart/alternative both carry the same content).
    """
    parts = list(parts)
    for mime_type in (PLAIN_MIME, HTML_MIME):
        texts = [
            text
            for part in parts
            if part.mime_type.lower() == mime_type and (text := part_to_text(part))
        ]
        if texts:
            return "\n\n".join(texts)
    return ""
