from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base_repository import BaseRepository
from app.modules.email_processing.classifiers.keyword import normalize_keyword
from app.modules.email_processing.exceptions import (
    DuplicateKeyword,
    KeywordGroupLabelConflict,
    KeywordNotFound,
)
from app.modules.email_processing.models import (
    UQ_GROUP_KEYWORD,
    UQ_GROUP_LABEL,
    KeywordRuleGroup,
    KeywordRuleKeyword,
    TriageResult,
)
from app.modules.email_processing.rules.keyword_rules import (
    KeywordRule,
    check_group_state,
)
from app.modules.email_processing.schemas import (
    EmailField,
    TriageResultFilters,
    TriageStatus,
)

# Results that mean "Gmail was really modified": those emails are skipped by
# later runs unless they ask to reprocess.
APPLIED_STATUSES = (TriageStatus.APPLIED, TriageStatus.NEEDS_REVIEW)


def _constraint_name(exc: IntegrityError) -> str | None:
    # asyncpg exposes the violated constraint on the original exception.
    return getattr(
        getattr(exc.orig, "__cause__", None), "constraint_name", None
    ) or getattr(exc.orig, "constraint_name", None)


def _domain_error(
    exc: IntegrityError, *, label: str, group_id: int | None
) -> Exception:
    name = _constraint_name(exc)
    if name == UQ_GROUP_LABEL:
        return KeywordGroupLabelConflict(label)
    if name == UQ_GROUP_KEYWORD:
        return DuplicateKeyword(group_id)
    return exc


def _check(group: KeywordRuleGroup) -> None:
    check_group_state(
        is_active=group.is_active,
        keyword_count=len(group.keywords),
        min_matches=group.min_matches,
    )


class KeywordRuleRepository(BaseRepository[KeywordRuleGroup]):
    """Keyword rule groups and their keywords.

    Each write runs in one session: the group invariants (check_group_state)
    are checked on the state that is committed, and unique violations are
    turned into domain errors (409).
    """

    model = KeywordRuleGroup

    async def list_groups(
        self, *, active: bool | None = None
    ) -> Sequence[KeywordRuleGroup]:
        stmt = select(KeywordRuleGroup).order_by(func.lower(KeywordRuleGroup.label))
        if active is not None:
            stmt = stmt.where(KeywordRuleGroup.is_active.is_(active))
        async with self._session_factory() as session:
            return (await session.scalars(stmt)).all()

    async def get_by_label(self, label: str) -> KeywordRuleGroup | None:
        async with self._session_factory() as session:
            return await self._by_label(session, label)

    async def list_active_rules(self) -> tuple[KeywordRule, ...]:
        """Immutable snapshot of the active rules, as the classifier uses them."""
        return tuple(
            KeywordRule(
                id=group.id,
                label=group.label,
                keywords=tuple(kw.keyword for kw in group.keywords),
                fields=tuple(EmailField(field) for field in group.fields),
                min_matches=group.min_matches,
            )
            for group in await self.list_groups(active=True)
            if group.keywords  # invariant: never empty, but never crash a run on it
        )

    async def create_group(
        self,
        *,
        label: str,
        fields: Iterable[str],
        min_matches: int,
        is_active: bool,
        keywords: Iterable[str],
    ) -> KeywordRuleGroup:
        group = KeywordRuleGroup(
            label=label,
            fields=list(fields),
            min_matches=min_matches,
            is_active=is_active,
            keywords=[KeywordRuleKeyword.from_text(kw) for kw in keywords],
        )
        _check(group)
        async with self._session_factory() as session:
            session.add(group)
            await self._commit(session, label=label, group_id=None)
            return await self._reload(session, group.id)

    async def update_group(
        self, group_id: int, values: Mapping[str, Any]
    ) -> KeywordRuleGroup | None:
        async with self._session_factory() as session:
            group = await self._lock(session, group_id)
            if group is None:
                return None
            for field, value in values.items():
                setattr(group, field, value)
            _check(group)
            await self._commit(session, label=group.label, group_id=group_id)
            return await self._reload(session, group_id)

    async def add_keywords(
        self, group_id: int, keywords: Iterable[str]
    ) -> KeywordRuleGroup | None:
        """All or nothing: a duplicate (also within `keywords`) rejects them all."""
        async with self._session_factory() as session:
            group = await self._lock(session, group_id)
            if group is None:
                return None
            group.keywords.extend(KeywordRuleKeyword.from_text(kw) for kw in keywords)
            group.updated_at = datetime.now(
                UTC
            )  # a keyword change is a change of the group
            await self._commit(session, label=group.label, group_id=group_id)
            return await self._reload(session, group_id)

    async def remove_keyword(
        self, group_id: int, keyword_id: int
    ) -> KeywordRuleGroup | None:
        """Removing the last keyword deactivates the group (empty groups are inactive)."""
        async with self._session_factory() as session:
            group = await self._lock(session, group_id)
            if group is None:
                return None
            keyword = next((kw for kw in group.keywords if kw.id == keyword_id), None)
            if keyword is None:
                raise KeywordNotFound(group_id, keyword_id)
            group.keywords.remove(keyword)
            if not group.keywords:
                group.is_active = False
            _check(group)
            group.updated_at = datetime.now(UTC)
            await self._commit(session, label=group.label, group_id=group_id)
            return await self._reload(session, group_id)

    async def apply_keyword_change(
        self, label: str, *, add: Sequence[str], remove: Collection[str]
    ) -> KeywordRuleGroup | None:
        """Change of an approved proposal, in one transaction.

        Unknown label: a new active group with the `add` keywords (None if
        there are none). Keywords are compared normalized: removing "Pago"
        removes "pago", adding an existing keyword is a no-op. A group left
        without keywords is deactivated, not deleted.
        """
        removed = {normalize_keyword(kw) for kw in remove}
        async with self._session_factory() as session:
            group = await self._by_label(session, label, lock=True)
            if group is None:
                if not add:
                    return None
                group = KeywordRuleGroup(
                    label=label,
                    fields=[EmailField.SUBJECT, EmailField.BODY],
                    min_matches=1,
                    is_active=True,
                    keywords=[],
                )
                session.add(group)

            group.keywords = [
                kw for kw in group.keywords if kw.normalized_keyword not in removed
            ]
            # DELETE before INSERT: re-adding a removed keyword must not collide.
            await session.flush()
            seen = {kw.normalized_keyword for kw in group.keywords}
            for text in add:
                if (normalized := normalize_keyword(text)) not in seen:
                    group.keywords.append(KeywordRuleKeyword.from_text(text))
                    seen.add(normalized)
            if not group.keywords:
                group.is_active = False
            _check(group)
            group.updated_at = datetime.now(UTC)
            await self._commit(session, label=label, group_id=group.id)
            return await self._reload(session, group.id)

    # --- Helpers ------------------------------------------------------------------------

    async def _commit(
        self, session: AsyncSession, *, label: str, group_id: int | None
    ) -> None:
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            error = _domain_error(exc, label=label, group_id=group_id)
            if error is exc:
                raise
            raise error from exc

    async def _lock(
        self, session: AsyncSession, group_id: int
    ) -> KeywordRuleGroup | None:
        # FOR UPDATE: concurrent edits of one group are serialised, so the
        # invariants are checked against the state that gets committed.
        stmt = (
            select(KeywordRuleGroup)
            .where(KeywordRuleGroup.id == group_id)
            .with_for_update()
        )
        return await session.scalar(stmt)

    async def _by_label(
        self, session: AsyncSession, label: str, *, lock: bool = False
    ) -> KeywordRuleGroup | None:
        stmt = select(KeywordRuleGroup).where(
            func.lower(KeywordRuleGroup.label) == label.lower()
        )
        if lock:
            stmt = stmt.with_for_update()
        return await session.scalar(stmt)

    async def _reload(self, session: AsyncSession, group_id: int) -> KeywordRuleGroup:
        # Fresh state after commit: timestamps, keyword ids and order.
        stmt = (
            select(KeywordRuleGroup)
            .where(KeywordRuleGroup.id == group_id)
            .execution_options(populate_existing=True)
        )
        group = await session.scalar(stmt)
        assert group is not None
        return group


def _copy_without_group(result: TriageResult) -> TriageResult:
    values = {
        column.key: getattr(result, column.key)
        for column in TriageResult.__table__.columns
        if column.key not in {"id", "created_at", "updated_at", "rule_group_id"}
    }
    return TriageResult(**values)


class TriageResultRepository(BaseRepository[TriageResult]):
    model = TriageResult

    async def add(self, result: TriageResult) -> TriageResult:
        """Store one result. If its rule group was deleted during the run
        (the run works on a snapshot), the row is kept without the group id."""
        try:
            return await self.create(result)
        except IntegrityError:
            if result.rule_group_id is None:
                raise
        return await self.create(_copy_without_group(result))

    async def applied_gmail_ids(self, gmail_ids: Collection[str]) -> set[str]:
        """The given emails that already have a real (not dry-run) applied result."""
        if not gmail_ids:
            return set()
        stmt = (
            select(TriageResult.gmail_id)
            .where(
                TriageResult.gmail_id.in_(list(gmail_ids)),
                TriageResult.dry_run.is_(False),
                TriageResult.status.in_([status.value for status in APPLIED_STATUSES]),
            )
            .distinct()
        )
        async with self._session_factory() as session:
            return set((await session.scalars(stmt)).all())

    async def search(
        self, filters: TriageResultFilters, *, offset: int = 0, limit: int = 50
    ) -> tuple[Sequence[TriageResult], int]:
        """Newest first, with the total count for pagination."""
        conditions: list[Any] = []
        if filters.status is not None:
            conditions.append(TriageResult.status == filters.status.value)
        if filters.source is not None:
            conditions.append(TriageResult.source == filters.source.value)
        if filters.category:
            conditions.append(
                func.lower(TriageResult.category) == filters.category.lower()
            )
        if filters.dry_run is not None:
            conditions.append(TriageResult.dry_run.is_(filters.dry_run))
        if filters.batch_id:
            conditions.append(TriageResult.batch_id == filters.batch_id)
        if filters.gmail_id:
            conditions.append(TriageResult.gmail_id == filters.gmail_id)
        if filters.date_from is not None:
            conditions.append(TriageResult.created_at >= filters.date_from)
        if filters.date_to is not None:
            conditions.append(TriageResult.created_at < filters.date_to)

        items_stmt = (
            select(TriageResult)
            .where(*conditions)
            .order_by(TriageResult.created_at.desc(), TriageResult.id.desc())
            .offset(offset)
            .limit(limit)
        )
        count_stmt = select(func.count()).select_from(TriageResult).where(*conditions)
        async with self._session_factory() as session:
            items = (await session.scalars(items_stmt)).all()
            total = await session.scalar(count_stmt) or 0
        return items, total
