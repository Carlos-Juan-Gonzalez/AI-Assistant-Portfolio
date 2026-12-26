"""What a person sees of an email: the text the classification agent gets.

Hidden text (preheaders of newsletters, zero width padding...) is normal, so on
its own it is no reason for quarantine. But nobody would notice what it says,
so the agent never gets it; the guardrail reads it all (see guardrails/).

HTML is judged on a phone and on a desktop: text is hidden if neither shows it.
This is not a browser. When in doubt it drops text rather than showing the
agent something the user cannot see. See _selectors for the CSS it understands.
"""

import html
import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from typing import NamedTuple

from app.modules.email_processing.plain_text import (
    HTML_MIME,
    PLAIN_MIME,
    EmailPartLike,
    decode_base64,
    extract_body_text,
    html_to_text,
)
from app.modules.email_processing.schemas import GuardrailSignalCode as Code

# Zero width, soft hyphen, bidirectional controls, fillers, Unicode tags...
INVISIBLE_RE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3164\ufeff\uffa0\ufff9-\ufffb"
    "\U000e0000-\U000e007f\U000e0100-\U000e01ef]"
)
_COMMENT_RE = re.compile(r"/\*.*?(?:\*/|\Z)", re.DOTALL)
_ESCAPE_RE = re.compile(r"\\([0-9a-fA-F]{1,6})\s?")
_BRACE_RE = re.compile(r"([{}])")
_NUMBER_RE = re.compile(r"^-?\d*\.?\d+")
_RGB_RE = re.compile(r"^rgba?\(([^)]*)\)")
_MEDIA_WIDTH_RE = re.compile(
    r"(min|max)-(?:device-)?width\s*:\s*(\d{1,6})(?:\.\d+)?\s*(r?em)?"
)
# States and generated content: they say nothing about the text of the element.
_IGNORED_PSEUDO_RE = re.compile(r":(?:hover|active|focus|visited|:|before|after)")
_CLASS_ATTRIBUTE_RE = re.compile(r"\[(class|id)[~|^$*]?=[\"']?([\w-]+)[\"']?\]")
_PSEUDO_RE = re.compile(r":[\w-]+(?:\([^)]{0,100}\))?")
_COMPOUND_RE = re.compile(r"^([\w-]*|\*)((?:[.#][\w-]+)*)$")

_VOID_TAGS = frozenset(
    {
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr",
    }
)  # fmt: skip
_NOT_TEXT = frozenset({"script", "style", "title", "template", "noscript"})
_TABLE_TAGS = frozenset({"table", "thead", "tbody", "tfoot", "tr", "td", "th"})
_CELLS = frozenset({"td", "th"})
# Opening one closes the previous one if it was left open.
_IMPLIED_END = frozenset({"p", "li", "tr", "td", "th"})
# Deeper than any real email; what comes after it is dropped.
_MAX_DEPTH = 500
_VIEWPORTS = (375, 1024)
_COLORS = {
    "white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0),
    "green": (0, 128, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0),
    "gray": (128, 128, 128), "grey": (128, 128, 128), "silver": (192, 192, 192),
    "whitesmoke": (245, 245, 245), "snow": (255, 250, 250),
    "ivory": (255, 255, 240), "ghostwhite": (248, 248, 255),
}  # fmt: skip
# Per channel: closer than this cannot be read.
_SAME_COLOR = 16
# Pixels (or points): nobody reads this.
_MIN_FONT_SIZE = 2.0

Color = tuple[int, int, int]


def remove_invisible(text: str) -> str:
    return INVISIBLE_RE.sub("", text)


# --- CSS ----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Declarations:
    normal: Mapping[str, str]
    important: Mapping[str, str]


def _declarations(css: str) -> _Declarations:
    css = _COMMENT_RE.sub("", css)
    css = _ESCAPE_RE.sub(lambda m: _char(m[1]), css).replace("\\", "").lower()
    normal: dict[str, str] = {}
    important: dict[str, str] = {}
    for declaration in css.split(";"):
        name, separator, value = declaration.partition(":")
        if separator:
            value, mark, _ = value.partition("!")
            (important if mark else normal)[name.strip()] = value.strip()
    return _Declarations(normal, important)


def _char(code: str) -> str:
    number = int(code, 16)
    return chr(number) if 0 < number <= 0x10FFFF else ""


def _number(value: str | None) -> float | None:
    match = _NUMBER_RE.match(value or "")
    return float(match[0]) if match else None


def _is_zero(value: str | None) -> bool:
    return _number(value) == 0


def _hides(css: Mapping[str, str]) -> bool:
    indent = _number(css.get("text-indent"))
    offsets = [_number(css.get(side)) for side in ("left", "top", "right")]
    return (
        css.get("display") == "none"
        or css.get("visibility") in ("hidden", "collapse")
        or _is_zero(css.get("opacity"))
        or css.get("clip-path", "").startswith(("inset(100%", "inset(50%", "circle(0"))
        or css.get("clip", "").startswith("rect(0")
        or (indent is not None and indent <= -500)
        or (
            css.get("position") in ("absolute", "fixed")
            and any(offset is not None and offset <= -500 for offset in offsets)
        )
        or (
            css.get("overflow") == "hidden"
            and any(
                _is_zero(css.get(size))
                for size in ("height", "width", "max-height", "max-width")
            )
        )
    )


def _color(value: str) -> Color | None:
    """None when it is not a plain colour (gradients, variables...)."""
    value = value.strip().lower()
    if value in _COLORS:
        return _COLORS[value]
    if match := _RGB_RE.match(value):
        channels = [_number(c.strip()) for c in re.split(r"[,\s/]+", match[1].strip())]
        rgb = [int(min(c, 255)) for c in channels[:3] if c is not None]
        return (rgb[0], rgb[1], rgb[2]) if len(rgb) == 3 else None
    digits = value.removeprefix("#")
    if len(digits) in (3, 4):
        digits = "".join(c * 2 for c in digits)
    if len(digits) in (6, 8) and re.fullmatch(r"[0-9a-f]+", digits):
        return int(digits[:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)
    return None


def _is_transparent(value: str) -> bool:
    if value == "transparent":
        return True
    match = _RGB_RE.match(value)
    channels = re.split(r"[,\s/]+", match[1].strip()) if match else []
    return len(channels) == 4 and _is_zero(channels[3])


def _media_applies(prelude: str, width: int) -> bool:
    """Unknown conditions count as met."""
    return any(_query_applies(query, width) for query in prelude.split(","))


def _query_applies(query: str, width: int) -> bool:
    if "print" in query or re.search(r"color-scheme\s*:\s*dark", query):
        return "not " in query
    return all(
        width >= size if bound == "min" else width <= size
        for bound, value, unit in _MEDIA_WIDTH_RE.findall(query)
        for size in (int(value) * (16 if unit else 1),)
    )


@dataclass(frozen=True)
class _Rules:
    """Declarations by simple selector: a tag, .class, #id or tag.class."""

    simple: dict[str, _Declarations] = field(default_factory=dict)
    # `.a p`: by tag and ancestor.
    nested: dict[str, dict[str, _Declarations]] = field(default_factory=dict)

    def add(self, ancestor: str, target: str, new: _Declarations) -> None:
        rules = self.nested.setdefault(target, {}) if ancestor else self.simple
        key = ancestor or target
        known = rules.get(key, _Declarations({}, {}))
        rules[key] = _Declarations(
            {**known.normal, **new.normal}, {**known.important, **new.important}
        )


def _rules(css: str) -> list[_Rules]:
    """The rules that apply on each viewport."""
    result = [_Rules() for _ in _VIEWPORTS]
    applies = [[True] * len(_VIEWPORTS)]  # by open block
    blocks: list[str] = []
    tokens = _BRACE_RE.split(_COMMENT_RE.sub("", css))
    for text, brace in zip(tokens[::2], tokens[1::2], strict=False):
        if brace == "{":
            block = text.rpartition(";")[2].strip().lower()
            blocks.append(block)
            current = applies[-1]
            if block.startswith("@media"):
                current = [
                    outer and _media_applies(block, width)
                    for outer, width in zip(current, _VIEWPORTS, strict=True)
                ]
            elif block.startswith("@") and not block.startswith(
                ("@supports", "@layer", "@container", "@scope")
            ):
                current = [False] * len(_VIEWPORTS)  # @font-face, @keyframes...
            applies.append(current)
        elif blocks:
            block = blocks.pop()
            active = applies.pop()
            if block.startswith("@"):
                continue
            found = _declarations(text)
            for ancestor, target in _selectors(block):
                for rules, applied in zip(result, active, strict=True):
                    if applied:
                        rules.add(ancestor, target, found)
    return result


def _selectors(selectors: str) -> Iterator[tuple[str, str]]:
    """The elements each selector applies to: (ancestor or "", target).

    With a class or an id only that counts: `.x td.a.b` is `td.b`, which may
    reach more elements than it should. A bare tag needs its closest ancestor
    (`.x p`), and is ignored after a sibling (`img + div`): alone it would reach
    the whole email.
    """
    for selector in selectors.split(","):
        selector = _CLASS_ATTRIBUTE_RE.sub(
            lambda m: ("." if m[1] == "class" else "#") + m[2], selector
        )
        if _IGNORED_PSEUDO_RE.search(selector):
            continue
        selector = _PSEUDO_RE.sub("", selector).strip()
        compounds = re.split(r"[\s>+~]+", selector)
        target = _simplified(compounds[-1])
        if target is None:
            continue
        if len(compounds) == 1 or "." in target or "#" in target:
            yield "", target
        elif not re.search(r"[+~]", selector) and (
            ancestor := _simplified(compounds[-2])
        ):
            yield ancestor, target


def _simplified(compound: str) -> str | None:
    match = _COMPOUND_RE.match(compound)
    if match is None or not compound:
        return None  # attributes, etc.
    names = re.findall(r"[.#][\w-]+", match[2])
    tag = "" if match[1] == "*" and names else match[1]
    return tag + (names[-1] if names else "")


def _names(tag: str, attrs: Mapping[str, str]) -> list[str]:
    """The simple selectors that match an element, from less to more specific."""
    names = [f".{name}" for name in attrs.get("class", "").lower().split()]
    if element_id := attrs.get("id"):
        names.append(f"#{element_id.lower()}")
    return ["*", tag, *names, *(f"{tag}{name}" for name in names)]


@dataclass(frozen=True)
class _Style:
    """What an element inherits, on one viewport."""

    hidden: bool = False
    tiny: bool = False
    transparent: bool = False
    color: Color | None = (0, 0, 0)
    # None: unknown (an image, a gradient): nothing can be said about it.
    background: Color | None = (255, 255, 255)

    @property
    def concealed(self) -> Code | None:
        if self.hidden:
            return Code.HIDDEN_CSS
        if self.tiny:
            return Code.HIDDEN_FONT_SIZE
        if self.transparent or (
            self.color is not None
            and self.background is not None
            and all(
                abs(text - back) <= _SAME_COLOR
                for text, back in zip(self.color, self.background, strict=True)
            )
        ):
            return Code.HIDDEN_COLOR
        return None


def _cascade(
    rules: _Rules,
    names: Sequence[str],
    ancestors: AbstractSet[str],
    inline: _Declarations,
) -> dict[str, str]:
    found = [rules.simple[name] for name in names if name in rules.simple]
    for target in names[:2]:  # "*" and the tag
        if nested := rules.nested.get(target):
            found += [nested[name] for name in sorted(nested.keys() & ancestors)]
    found.append(inline)
    css: dict[str, str] = {}
    for declarations in found:
        css |= declarations.normal
    for declarations in found:
        css |= declarations.important
    return css


def _styled(style: _Style, css: Mapping[str, str], attrs: Mapping[str, str]) -> _Style:
    if ("hidden" in attrs and "display" not in css) or _hides(css):
        style = replace(style, hidden=True)
    size = css.get("font-size", "")
    if (number := _number(size)) is not None:
        # Relative sizes (em, %) of 0 are 0 too; the rest are readable.
        absolute = size.endswith(("px", "pt")) or number == 0
        style = replace(style, tiny=absolute and number < _MIN_FONT_SIZE)
    if text := css.get("color") or attrs.get("color", "").lower():
        style = replace(style, color=_color(text), transparent=_is_transparent(text))
    background = css.get("background-color") or attrs.get("bgcolor")
    shorthand = css.get("background", "")
    if "background" in attrs or "url(" in shorthand or "background-image" in css:
        style = replace(style, background=None)
    elif (
        (value := background or shorthand)
        and value != "none"
        and not _is_transparent(value.lower())
    ):
        style = replace(style, background=_color(value.split()[0]))
    return style


class _StyleSheets(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._media: str | None = None
        self._parts: list[str] = []

    @property
    def css(self) -> str:
        return "\n".join(self._parts)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._media = (dict(attrs).get("media") or "all") if tag == "style" else None

    def handle_endtag(self, tag: str) -> None:
        self._media = None

    def handle_data(self, data: str) -> None:
        if self._media is not None:
            self._parts.append(f"@media {self._media} {{{data}}}")


class _Open(NamedTuple):
    """An open element: its style on each viewport, and its names and ancestors'."""

    tag: str
    styles: tuple[_Style, ...]
    names: frozenset[str]


class _VisibleHTML(HTMLParser):
    """Copies the HTML without the text nobody sees."""

    def __init__(self, rules: Sequence[_Rules]) -> None:
        super().__init__(convert_charrefs=True)
        self._rules = rules
        self._stack = [_Open("", tuple(_Style() for _ in rules), frozenset())]
        self._skip = 0
        self._too_deep = False
        self.out: list[str] = []
        self.found: Counter[Code] = Counter()

    def _conceals(self, styles: Sequence[_Style]) -> bool:
        reasons = [style.concealed for style in styles]
        if self._too_deep or all(reasons):
            self.found[reasons[0] or Code.HIDDEN_CSS] += 1
            return True
        return False

    def _open(self, tag: str, attributes: list[tuple[str, str | None]]) -> _Open:
        attrs = {name: value or "" for name, value in attributes}
        parent = self._stack[-1]
        names = _names(tag, attrs)
        inline = _declarations(attrs.get("style", ""))
        styles = tuple(
            _styled(style, _cascade(rules, names, parent.names, inline), attrs)
            for style, rules in zip(parent.styles, self._rules, strict=True)
        )
        shown = tag not in _NOT_TEXT and not self._skip
        # `alt` is the only text in an attribute that html_to_text reads.
        if shown and not (attrs.get("alt", "").strip() and self._conceals(styles)):
            self.out.append(self.get_starttag_text() or "")
        return _Open(tag, styles, parent.names.union(names))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _IMPLIED_END and self._stack[-1].tag == tag:
            self._stack.pop()
        element = self._open(tag, attrs)
        if tag in _NOT_TEXT:
            self._skip += 1
        if tag in _VOID_TAGS:
            return
        if len(self._stack) >= _MAX_DEPTH:
            self._too_deep = True
            return
        self._stack.append(element)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Browsers ignore the slash of <div/>.
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in _NOT_TEXT:
            self._skip = max(0, self._skip - 1)
        elif not self._skip:
            self.out.append(f"</{tag}>")
        for position in range(len(self._stack) - 1, 0, -1):
            opened = self._stack[position].tag
            if opened == tag:
                del self._stack[position:]
                return
            if opened in _CELLS and tag not in _TABLE_TAGS:
                return  # as browsers do: it cannot close anything outside its cell

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if not data.strip():
            self.out.append(data)
        elif not self._conceals(self._stack[-1].styles):
            self.out.append(html.escape(data, quote=False))


# --- Public -------------------------------------------------------------------------


def visible_html(source: str) -> tuple[str, Counter[Code]]:
    """The HTML without its hidden text, and how many texts were hidden and how."""
    sheets = _StyleSheets()
    sheets.feed(source)
    sheets.close()
    parser = _VisibleHTML(_rules(sheets.css))
    parser.feed(source)
    parser.close()
    return "".join(parser.out), parser.found


def visible_html_text(source: str) -> str:
    return remove_invisible(html_to_text(visible_html(source)[0]))


def visible_body_text(parts: Sequence[EmailPartLike]) -> str:
    """Body of the email as a person sees it.

    The HTML goes first, as in Gmail: a different plain version would be as
    unnoticed as hidden text. Without visible HTML, the plain text.
    """
    texts = [
        visible_html_text(decode_base64(part.data))
        for part in parts
        if part.data and part.mime_type.lower() == HTML_MIME
    ]
    if body := "\n\n".join(text for text in texts if text.strip()):
        return body
    plain = [part for part in parts if part.mime_type.lower() == PLAIN_MIME]
    return remove_invisible(extract_body_text(plain)).strip()
