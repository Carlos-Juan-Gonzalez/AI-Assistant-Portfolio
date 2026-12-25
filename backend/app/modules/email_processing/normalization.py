"""Canonical forms used to compare rule signals with emails.

- Text: normalize_keyword() is the single normalization (case, accents, spaces).
- Senders: normalize_sender() only lowercases. Accents and other lookalike
  characters are NOT folded: "línkedin.com" must never pass for "linkedin.com".
"""

import re
import unicodedata

_DOMAIN = r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9-]{2,}"
_DOMAIN_RE = re.compile(_DOMAIN)
_ADDRESS_RE = re.compile(r"[^\s@<>\"(),;:\\]+@" + _DOMAIN)
_QUOTED_RE = re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL)
_NAME_AND_ADDRESS_RE = re.compile(r"(?P<name>.*)<(?P<address>[^<>]*)>", re.DOTALL)


def normalize(text: str) -> str:
    """Lowercase and without accents: "Reunión" -> "reunion"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_keyword(keyword: str) -> str:
    """Canonical form of a text signal: what the classifier actually matches.

    normalize() plus single spaces between words, since a multi-word phrase
    matches any whitespace between its words. Two texts with the same
    canonical form are the same signal (the database enforces it per group).
    """
    return " ".join(normalize(keyword).split())


def normalize_sender(value: str) -> str | None:
    """Canonical address ("a@b.com") or domain ("b.com"); None if it is neither."""
    value = value.strip()
    if not value.isascii():  # before lower(): it maps some lookalikes to ASCII
        return None
    value = value.lower()
    pattern = _ADDRESS_RE if "@" in value else _DOMAIN_RE
    return value if pattern.fullmatch(value) else None


def extract_sender_address(header: str | None) -> str:
    """The real address of a From header, never the display name.

    Strict on purpose: email.utils.parseaddr returns the display name for
    "a@b.com <x@evil.example>" in some Python versions. A header that is
    malformed or has several addresses gives "", which matches no signal.
    """
    header = (header or "").strip()
    if "<" in header or ">" in header:
        match = _NAME_AND_ADDRESS_RE.fullmatch(header)
        if match is None:
            return ""
        name = _QUOTED_RE.sub("", match["name"])
        if any(ch in name for ch in '<>"') or ("," in name and "@" in name):
            return ""
        header = match["address"]
    address = normalize_sender(header)
    return address if address and "@" in address else ""


def sender_matches(address: str, signal: str) -> bool:
    """`signal` (normalized): an exact address, or a domain and its subdomains."""
    if "@" in signal:
        return address == signal
    domain = address.rpartition("@")[2]
    return domain == signal or domain.endswith(f".{signal}")
