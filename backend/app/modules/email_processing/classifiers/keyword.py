import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from app.modules.email_processing.classifiers.base import Classifier
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.rules.store import KeywordRuleStore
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


def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    # Whole words; any whitespace between the words of a multi-word keyword.
    words = (re.escape(word) for word in normalize(keyword).split())
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)")


@dataclass(frozen=True)
class _CompiledRule:
    rule: KeywordRule
    patterns: tuple[tuple[str, re.Pattern[str]], ...]


class KeywordClassifier(Classifier):
    """Labels emails by keywords found in the subject and/or body."""

    name = "keyword"

    def __init__(self, rules: KeywordRuleStore | Iterable[KeywordRule]) -> None:
        # With a store, approved changes are picked up on the next classify().
        self._store = (
            rules if isinstance(rules, KeywordRuleStore) else KeywordRuleStore(rules)
        )
        self._compiled: list[_CompiledRule] = []
        self._compiled_version: int | None = None

    def _rules(self) -> list[_CompiledRule]:
        if self._compiled_version != self._store.version:
            self._compiled = [
                _CompiledRule(
                    rule, tuple((kw, _keyword_pattern(kw)) for kw in rule.keywords)
                )
                for rule in self._store.list()
            ]
            self._compiled_version = self._store.version
        return self._compiled

    async def classify(self, content: EmailContent) -> list[ClassificationResult]:
        texts = {field: normalize(content.get(field)) for field in EmailField}
        results: list[ClassificationResult] = []

        for compiled in self._rules():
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
                    )
                )

        return sorted(results, key=lambda result: result.score, reverse=True)
