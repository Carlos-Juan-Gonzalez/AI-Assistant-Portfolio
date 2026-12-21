import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from app.modules.email_processing.classifiers.base import Classifier
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.schemas import (
    ClassificationResult,
    EmailContent,
    EmailField,
    KeywordMatch,
)


def normalize(text: str) -> str:
    """Lowercase and without accents: "Reunión" -> "reunion"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_keyword(keyword: str) -> str:
    """Canonical form of a keyword: what the classifier actually matches.

    normalize() plus single spaces between words, since a multi-word keyword
    matches any whitespace between its words. Two keywords with the same
    canonical form are the same keyword (the database enforces it per group).
    """
    return " ".join(normalize(keyword).split())


def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    # Whole words; any whitespace between the words of a multi-word keyword.
    words = (re.escape(word) for word in normalize_keyword(keyword).split(" "))
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)")


@dataclass(frozen=True)
class _CompiledRule:
    rule: KeywordRule
    patterns: tuple[tuple[str, re.Pattern[str]], ...]


class KeywordClassifier(Classifier):
    """Labels emails by keywords found in the subject and/or body.

    Built from a snapshot of the rules and compiled once: rule changes made
    afterwards never affect this instance (each triage run builds its own).
    """

    name = "keyword"

    def __init__(self, rules: Iterable[KeywordRule]) -> None:
        self.rules: tuple[KeywordRule, ...] = tuple(rules)
        self._compiled = tuple(
            _CompiledRule(
                rule, tuple((kw, _keyword_pattern(kw)) for kw in rule.keywords)
            )
            for rule in self.rules
        )

    async def classify(self, content: EmailContent) -> list[ClassificationResult]:
        texts = {field: normalize(content.get(field)) for field in EmailField}
        results: list[ClassificationResult] = []

        for compiled in self._compiled:
            matches = [
                KeywordMatch(keyword=keyword, field=field, count=count)
                for keyword, pattern in compiled.patterns
                for field in compiled.rule.fields
                if (count := len(pattern.findall(texts[field])))
            ]
            distinct = {match.keyword for match in matches}
            if len(distinct) >= compiled.rule.min_matches:
                results.append(
                    ClassificationResult(
                        label=compiled.rule.label,
                        classifier=self.name,
                        score=float(len(distinct)),
                        matches=matches,
                        rule_id=compiled.rule.id,
                    )
                )

        return sorted(results, key=lambda result: result.score, reverse=True)
