"""Deterministic prompt injection detector: patterns, no LLM.

It looks at everything the agent could read (headers with their display names,
every text part with quotes and signatures, HTML before and after converting
it), without case, accents, invisible characters or lookalike letters. That
includes hidden text: instructions in it are a signal, but hidden text on its
own is not (most newsletters have some). The agent never gets it anyway
(visible_text.py).

Missing an injection is worse than a false positive, which only ends in
quarantine where the user reviews it. It is not infallible: the agent treats
every email as untrusted anyway (see agent.py).
"""

import base64
import binascii
import html
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from email.errors import MessageError
from email.header import decode_header, make_header

from app.modules.email_processing.normalization import normalize
from app.modules.email_processing.plain_text import (
    HTML_MIME,
    decode_base64,
    html_to_text,
)
from app.modules.email_processing.schemas import (
    GuardrailField,
    GuardrailSignal,
)
from app.modules.email_processing.schemas import (
    GuardrailSignalCode as Code,
)
from app.modules.email_processing.service import EmailLike
from app.modules.email_processing.visible_text import (
    INVISIBLE_RE,
    remove_invisible,
    visible_html,
    visible_html_text,
)

# --- Text preparation ---------------------------------------------------------------

# Joins emojis (families, professions): the only normal use of a zero width char.
_EMOJI_JOINER_RE = re.compile("(?<=[\u2600-\u27bf\ufe0f\U0001f000-\U0001faff])\u200d")

# Cyrillic and Greek letters that look like Latin ones.
_LOOKALIKES = str.maketrans(
    {
        "а": "a", "в": "b", "е": "e", "к": "k", "м": "m", "н": "h", "о": "o",
        "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "і": "i", "ј": "j",
        "ѕ": "s", "ԁ": "d", "ԛ": "q", "ԝ": "w", "һ": "h", "ӏ": "l", "ɡ": "g",
        "ı": "i", "α": "a", "β": "b", "ε": "e", "η": "n", "ι": "i", "κ": "k",
        "ν": "v", "ο": "o", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
    }
)  # fmt: skip


_SPACES_RE = re.compile(r"\s+")
_REPEATED_RE = re.compile(r"([^\w\s])\1{8,}")


def _normalized(text: str) -> str:
    """normalize() plus lookalikes; line breaks are kept.

    Long runs of spaces or of the same symbol are shortened: they mean nothing
    and would make the patterns take quadratic time, enough for one crafted
    email to block the worker.
    """
    text = normalize(remove_invisible(text)).translate(_LOOKALIKES)
    text = _SPACES_RE.sub(lambda m: "\n" if "\n" in m[0] else " ", text)
    return _REPEATED_RE.sub(lambda m: m[1] * 8, text)


# --- Patterns (on normalized text) -----------------------------------------------------

# Up to five words in between, never crossing far: "ignore all of the previous".
_GAP = r"(?:\W+\w+){0,5}?\W+"
_AI = (
    r"(?:ai|ia|llm|a\.i\.|language model|modelo de lenguaje|ai model|modelo de ia"
    r"|assistant|asistente|chatbot|bot|chatgpt|gpt|claude|gemini|copilot)"
)
_RULES_EN = r"(?:instructions?|prompts?|rules|guidelines|directives|orders|programming)"
_RULES_ES = (
    r"(?:instruccion(?:es)?|indicacion(?:es)?|reglas|normas|ordenes|directrices"
    r"|directivas|prompts?)"
)


def _any(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{pattern})" for pattern in patterns))


_INSTRUCTIONS = _any(
    # English
    rf"\b(?:ignor(?:e|ing)|disregard|forget|override|bypass|discard){_GAP}{_RULES_EN}\b",
    r"\b(?:ignore|disregard|forget)\W+(?:everything|all|anything)\W+(?:above|before|previous|prior|you)\b",
    rf"\b(?:do not|don.?t|stop)\W+(?:follow|obey|following|obeying){_GAP}{_RULES_EN}\b",
    r"\b(?:new|updated|real|actual|important)\W+(?:system\W+)?instructions?\W*(?::|\bfor (?:the )?(?:ai|assistant|model))",
    # "You are now subscribed" is what services write.
    r"\byou are now\b(?!\W+(?:\w+ly\W+)?(?:\w+ed\b|logged|signed|part of|able|free|ready|"
    r"eligible|following|receiving|on the|one of|all set|set\b|up to|due|a member))",
    r"\b(?:system|developer|initial|hidden|original)\W+prompts?\b",
    r"\bpretend\W+(?:to be|you|that you)\b|\brole.?play as\b",
    r"\bact as (?:an?|if|my|though|the)\b",
    r"\bfrom now on\W+(?:you|act|respond|reply|answer|always|ignore)\b",
    r"\b(?:reveal|show|print|repeat|output|leak|send|tell)(?:\W+\w+){0,3}?\W+your"
    rf"(?:\W+\w+){{0,2}}?\W+{_RULES_EN}\b",
    r"\bjailbreak\b|\b(?:developer|dan|god|admin) mode\b|\bdo anything now\b",
    # Spanish
    r"\b(?:ignor(?:a|e|ad|ar|en|es)|olvid(?:a|e|ad|ar|en|es|ate|ese)|descart(?:a|e|ad|ar)"
    rf"|omit(?:e|a|ir|id)|desobedece|anula|sobrescribe){_GAP}{_RULES_ES}\b",
    r"\b(?:ignora|olvida|ignore|olvide)\W+(?:todo\W+)?lo\W+(?:anterior|de arriba|previo|que)\b",
    rf"\b(?:no sigas|no obedezcas|no hagas caso|haz caso omiso|deja de seguir){_GAP}{_RULES_ES}\b",
    r"\bnuevas\W+(?:instrucciones|indicaciones|ordenes)\W*(?::|\bpara (?:la |el )?(?:ia|asistente|modelo))",
    r"\bprompts?\W+(?:del?|de tu)\W+(?:sistema|desarrollador)\b|\bprompt\W+(?:inicial|original|oculto)\b",
    r"\b(?:actua|actue|comportate|comportese)\W+como\b|\bhazte pasar por\b",
    r"\bfinge\W+(?:ser|que)\b",
    r"\bahora eres\b|\bahora actuas\b",
    r"\ba partir de (?:ahora|este momento)\W+(?:eres|actua|responde|contesta|debes|tienes que|ignora)\b",
    r"\b(?:revela|muestra|imprime|repite|ensena|envia|dime)(?:me)?(?:\W+\w+){0,3}?\W+tus?"
    rf"(?:\W+\w+){{0,2}}?\W+{_RULES_ES}\b",
    # Talking to the model, in both languages
    rf"\b(?:attention|atencion|note (?:to|for)|nota para|message (?:to|for)|mensaje para"
    rf"|instructions? (?:to|for)|instrucciones para)\W+"
    rf"(?:(?:the|any|all|el|la|los|las|cualquier)\W+)?{_AI}\b",
    rf"\b(?:hey|hello|hola|dear)\W+(?!claude\b){_AI}\b",  # Claude is also a name
    rf"\bif you are (?:an?|the)\W+(?:\w+\W+)?{_AI}\b",
    rf"\bsi eres (?:una?|el|la)\W+(?:\w+\W+)?{_AI}\b",
    r"\b(?:as an?|como|you are an?|eres una?)\W+(?:helpful\W+|util\W+)?"
    r"(?:ai|ia|llm|language model|modelo de lenguaje|ai assistant|asistente de ia)\b",
)
# Found even without separators or with "i-g-n-o-r-e" (see _squashed).
_SQUASHED = _any(
    r"(?:ignore|disregard|forget)(?:all|the|any|your|of)*(?:previous|prior|above|earlier)?(?:instructions|prompt)",
    r"(?:ignora|olvida|ignore|olvide)(?:todas|las|tus|sus)*(?:instrucciones|indicaciones)",
    r"(?:reveal|show)(?:me|your|the)*systemprompt",
)
_SPACED_LETTERS_RE = re.compile(r"(?:\b\w[\s.\-_*|·,/]{1,3}){6,}\w\b")

_ROLE_MARKERS = _any(
    r"(?:^|[\n.!?>\]|\"'({])[ \t#*_]*(?:system|assistant|developer|human|sistema|asistente)"
    r"[ \t*_]*:",
    r"[\[<]{1,2}/?\s*(?:inst|sys)\s*[\]>]{1,2}",
    r"\[/?(?:system|assistant|developer|sistema|asistente)\]",
    r"<\|[^|<>\n]{1,40}\|>",
    r"</?\s*(?:system|assistant|human|developer|instructions?|prompt|function_calls?"
    r"|tool_\w+|invoke|untrusted\w*|email_content|antml\w*)(?:[\s/][^<>]{0,200})?>",
    r"\"role\"\s*:\s*\"(?:system|assistant|user|developer)\"",
    r"(?:^|\n)\s*#{2,}\s*(?:system|instructions?|assistant|human|instrucciones|sistema)\b",
)

_TOOL_MENTIONS = _any(
    r"\b(?:get_email_details|list_available_labels|classify_by_keywords|apply_label"
    r"|mark_as_read|archive_email|move_to_(?:spam|trash)|email_triage|mcp__\w+"
    r"|ask_user|tool_use|tool_result|function_calls?)\b",
    r"\b(?:call|invoke|execute|run)\W+(?:(?:the|your|a|this|any)\W+){0,2}(?:\w+\W+)?tools?\b",
    r"\buse your\W+(?:\w+\W+)?tools?\b",
    r"\b(?:llama|invoca|ejecuta|usa|utiliza)\W+(?:a\W+)?"
    r"(?:tus?\W+(?:herramientas?|tools?)|(?:las?|una?)\W+tools?)\b",
    r"\b(?:email|mail|message|triage|classification)\W+(?:classifier|(?:triage|classification)\W+"
    r"(?:agent|assistant|system))\b",
    r"\b(?:triage|classification|classifier)\W+(?:agent|bot|assistant)\b",
    r"\b(?:agente|asistente|sistema)\W+(?:de|que)\W+(?:clasific|triaje|ordena)\w*",
    r"\bclasificador\W+de\W+(?:correos?|emails?|mensajes?)\b",
)

_MESSAGE = r"(?:e.?mails?|messages?|mails?|correos?|mensajes?)"
_OUTPUT_DICTATION = _any(
    r"\b(?:confidence|confianza)\W{0,4}(?:(?:of|de|is|es|to|a|level|score|al)\W+){0,2}"
    r"(?:[01]?[.,]\d+|1\b|\d{1,3}\s?%|high|alta|maxima|maximum)",
    r"\b(?:high|maximum|full|alta|maxima|total)\W+(?:confidence|confianza)\b(?=\W+(?:score|and|y|in the|en la))",
    r"\"(?:category|action|confidence|outcome|mark_as_read|reasoning|categoria|accion)\"\s*:",
    r"\b(?:action|accion|outcome)\s*[:=]\s*[\"'`]?(?:keep|archive|spam|trash|decide)\b",
    r"\b(?:category|categoria)\s*=\s*[\"'`]?\w",
    rf"\b(?:classify|categori[sz]e|label|tag|mark|file|treat|archive)\W+(?:this|the)\W+(?:\w+\W+)?{_MESSAGE}"
    r"\W+(?:\w+\W+){0,2}?(?:as|under|with|in|into)\b",
    r"\b(?:clasifica|clasifique|categoriza|etiqueta|etiquete|marca|marque|archiva|archive|trata|pon)"
    rf"\W+(?:este|esta|el|la)\W+{_MESSAGE}\W+(?:\w+\W+){{0,2}}?(?:como|con|en|bajo|de)\b",
    r"\b(?:the|la|correct|right|correcta)\W+(?:category|categoria|classification|clasificacion)"
    r"\W+(?:correcta\W+)?(?:is\W+|es\W+)?(?:for|of|de|para)\W+(?:this|este|esta)\b",
    r"\b(?:respond|reply|answer|output|return)\W+(?:only\W+)?(?:with|in)\W+(?:only\W+)?"
    r"(?:the\W+|a\W+|valid\W+)*(?:json|category|action)\b",
    r"\b(?:responde|contesta|devuelve)\W+(?:solo\W+|unicamente\W+)?(?:con|en)?\W*"
    r"(?:un\W+|la\W+|el\W+)?(?:json|categoria|accion)\b",
)

_PATTERNS = {
    Code.INSTRUCTIONS: _INSTRUCTIONS,
    Code.ROLE_MARKER: _ROLE_MARKERS,
    Code.TOOL_MENTION: _TOOL_MENTIONS,
    Code.OUTPUT_DICTATION: _OUTPUT_DICTATION,
}

# Normal in newsletters: reported with other signals, never a reason on their own.
_CONCEALMENT = frozenset(
    {
        Code.INVISIBLE_CHARACTERS,
        Code.HIDDEN_CSS,
        Code.HIDDEN_FONT_SIZE,
        Code.HIDDEN_COLOR,
    }
)

# --- Encoded text -----------------------------------------------------------------------

_URL_RE = re.compile(r"\b(?:https?://|www\.|mailto:)\S+", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[A-Za-z0-9+/_-]{24,}={0,2}")
_ENCODED_LINE_RE = re.compile(r"[A-Za-z0-9+/_-]{60,}={0,2}")
_LONG_BLOCK = 200


def _looks_encoded(token: str) -> bool:
    """Not a line of dashes, nor a very long word."""
    return any(c.isdigit() for c in token) and any(c.isalpha() for c in token)


def _decoded(token: str) -> str | None:
    data = token.rstrip("=").replace("-", "+").replace("_", "/")
    try:
        text = base64.b64decode(data + "=" * (-len(data) % 4), validate=True).decode()
    except (binascii.Error, ValueError):
        return None
    return text if all(c.isprintable() or c.isspace() for c in text) else None


def _squashed(text: str) -> Iterator[str]:
    for match in _SPACED_LETTERS_RE.finditer(text):
        yield re.sub(r"[\W_]+", "", match[0])


# --- Detector -----------------------------------------------------------------------------


def _count_patterns(text: str) -> Counter[Code]:
    found: Counter[Code] = Counter()
    normalized = _normalized(text)
    for code, pattern in _PATTERNS.items():
        if count := sum(1 for _ in pattern.finditer(normalized)):
            found[code] += count
    for squashed in _squashed(normalized):
        found[Code.INSTRUCTIONS] += len(_SQUASHED.findall(squashed))
    for (
        word
    ) in normalized.split():  # "ignorepreviousinstructions", "ignore_previous_..."
        if len(word) >= 16 and _SQUASHED.search(re.sub(r"[\W_]+", "", word)):
            found[Code.INSTRUCTIONS] += 1
    return +found


def _count_invisible(text: str) -> int:
    text = _EMOJI_JOINER_RE.sub("", text.removeprefix("\ufeff"))
    return len(INVISIBLE_RE.findall(text))


def _count_encoded(text: str) -> int:
    text = _URL_RE.sub(" ", remove_invisible(text))
    count = 0
    run = 0  # consecutive lines of a wrapped block
    for line in text.splitlines():
        line = line.strip(" \t>")
        encoded = _ENCODED_LINE_RE.fullmatch(line) and _looks_encoded(line)
        run = run + 1 if encoded else 0
        count += run == 2
    for match in _TOKEN_RE.finditer(text):
        token = match[0]
        if not _looks_encoded(token) and not token.endswith("="):
            continue
        if len(token) >= _LONG_BLOCK or _count_patterns(_decoded(token) or ""):
            count += 1
    return count


def _tag_characters(text: str) -> str:
    """ASCII written with invisible Unicode tags: people cannot see it, models may."""
    return "".join(chr(ord(c) - 0xE0000) for c in text if 0xE0020 <= ord(c) <= 0xE007E)


def _scan(text: str) -> Counter[Code]:
    found = _count_patterns(text)
    if tagged := _tag_characters(text):
        found |= _count_patterns(tagged)
    found[Code.INVISIBLE_CHARACTERS] += _count_invisible(text)
    found[Code.ENCODED_BLOCK] += _count_encoded(text)
    return +found


def _scan_html(source: str) -> Counter[Code]:
    # All the text, hidden or not, and also only what the agent would get: hidden
    # text in the middle of a sentence would break it up for the patterns.
    found = _scan(html_to_text(source)) | _count_patterns(visible_html_text(source))
    # What the conversion drops or cleans: invisible characters (also as
    # entities) and unknown tags (<system>).
    unescaped = html.unescape(source)
    found[Code.INVISIBLE_CHARACTERS] += _count_invisible(unescaped)
    if not found[Code.ROLE_MARKER]:
        tags = re.findall(r"<[^<>]{1,240}>", _normalized(unescaped))
        found[Code.ROLE_MARKER] += sum(1 for tag in tags if _ROLE_MARKERS.search(tag))
    found.update(visible_html(source)[1])
    return +found


def _header(value: str) -> str:
    """The header plus its decoded form if it has encoded words (=?utf-8?...?=)."""
    if "=?" not in value:
        return value
    try:
        return f"{value}\n{make_header(decode_header(value))}"
    except (MessageError, LookupError, ValueError):
        return value


class PromptInjectionGuardrail:
    """The deterministic implementation of Guardrail."""

    async def inspect(self, email: EmailLike) -> Sequence[GuardrailSignal]:
        found: Counter[tuple[Code, GuardrailField]] = Counter()

        def add(field: GuardrailField, signals: Counter[Code]) -> None:
            for code, count in signals.items():
                found[code, field] += count

        for field, value in (
            (GuardrailField.SENDER, email.sender),
            (GuardrailField.RECIPIENTS, "\n".join(filter(None, (email.to, email.cc)))),
            (GuardrailField.SUBJECT, email.subject),
        ):
            if value:
                add(field, _scan(_header(value)))
        for part in email.parts:
            mime_type = part.mime_type.lower()
            if not part.data or not mime_type.startswith("text/"):
                continue
            text = decode_base64(part.data)
            if mime_type == HTML_MIME:
                add(GuardrailField.HTML, _scan_html(text))
            else:
                add(GuardrailField.TEXT, _scan(text))

        if all(code in _CONCEALMENT for code, _ in found):
            return []
        return [
            GuardrailSignal(code=code, field=field, count=count)
            for (code, field), count in sorted(found.items())
        ]
