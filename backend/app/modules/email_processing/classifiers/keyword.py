import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.modules.email_processing.classifiers.base import Classifier
from app.modules.email_processing.normalization import normalize, sender_matches
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.schemas import (
    ClassificationResult,
    EmailContent,
    EmailField,
    KeywordMatch,
    Signal,
    SignalStrength,
    SignalType,
)

TEXT_FIELDS = (EmailField.SUBJECT, EmailField.BODY)
# Distinct weak signals that match a group when none of them is in the subject.
MIN_WEAK_SIGNALS = 2


def _text_pattern(normalized: str) -> re.Pattern[str]:
    # Whole words; any whitespace between the words of a phrase.
    words = (re.escape(word) for word in normalized.split(" "))
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)")


@dataclass(frozen=True)
class _CompiledSignal:
    signal: Signal
    pattern: re.Pattern[str] | None  # None: sender signal

    @classmethod
    def build(cls, signal: Signal) -> "_CompiledSignal":
        is_text = signal.type == SignalType.TEXT
        return cls(signal, _text_pattern(signal.normalized) if is_text else None)

    def matches(self, sender: str, texts: dict[EmailField, str]) -> list[KeywordMatch]:
        if self.pattern is None:
            found = sender_matches(sender, self.signal.normalized)
            counts = {EmailField.SENDER: int(found)}
        else:
            counts = {f: len(self.pattern.findall(texts[f])) for f in TEXT_FIELDS}
        return [
            KeywordMatch(
                keyword=self.signal.value,
                field=field,
                count=count,
                type=self.signal.type,
                strength=self.signal.strength,
            )
            for field, count in counts.items()
            if count
        ]


def _is_match(matches: Sequence[KeywordMatch]) -> bool:
    """One strong signal anywhere, one weak text in the subject, or two
    distinct weak signals (all the weak senders count as one)."""
    if any(m.strength == SignalStrength.STRONG for m in matches):
        return True
    if any(m.field == EmailField.SUBJECT for m in matches):
        return True
    weak = {
        "sender" if m.type == SignalType.SENDER else f"text:{m.keyword}"
        for m in matches
    }
    return len(weak) >= MIN_WEAK_SIGNALS


class KeywordClassifier(Classifier):
    """Labels emails by the signals found in the sender, subject and body.

    Results come in priority order (lowest number first, then group id): the
    first one wins, however many signals the others have. Built from a
    snapshot of the rules and compiled once: rule changes made afterwards
    never affect this instance (each triage run builds its own).
    """

    name = "keyword"

    def __init__(self, rules: Iterable[KeywordRule]) -> None:
        self.rules: tuple[KeywordRule, ...] = tuple(
            sorted(rules, key=lambda rule: (rule.priority, rule.id or 0))
        )
        self._compiled = tuple(
            (rule, tuple(_CompiledSignal.build(signal) for signal in rule.signals))
            for rule in self.rules
        )

    async def classify(self, content: EmailContent) -> list[ClassificationResult]:
        texts = {field: normalize(content.get(field)) for field in TEXT_FIELDS}
        results: list[ClassificationResult] = []
        for rule, signals in self._compiled:
            found = [signal.matches(content.sender, texts) for signal in signals]
            matches = [match for group in found for match in group]
            if _is_match(matches):
                results.append(
                    ClassificationResult(
                        label=rule.label,
                        classifier=self.name,
                        score=float(sum(bool(group) for group in found)),
                        matches=matches,
                        rule_id=rule.id,
                    )
                )
        return results
