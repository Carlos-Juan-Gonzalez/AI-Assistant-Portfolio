from collections.abc import (
    AsyncGenerator,
    Collection,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base_repository import BaseRepository
from app.modules.email_processing.exceptions import (
    DuplicateSignal,
    KeywordGroupLabelConflict,
    SignalNotFound,
)
from app.modules.email_processing.models import (
    UQ_GROUP_LABEL,
    UQ_GROUP_SIGNAL,
    KeywordRuleGroup,
    KeywordRuleSignal,
    PendingDecision,
    TriageResult,
)
from app.modules.email_processing.rules.keyword_rules import (
    KeywordRule,
    check_group_state,
)
from app.modules.email_processing.schemas import (
    DecisionSource,
    DecisionStatus,
    Signal,
    SignalRef,
    TriageResultFilters,
    TriageStatus,
)

# Results that mean "Gmail was really modified": those emails are skipped by
# later runs unless they ask to reprocess.
APPLIED_STATUSES = (
    TriageStatus.APPLIED,
    TriageStatus.NEEDS_REVIEW,
    TriageStatus.QUARANTINED,
)
# First key of the advisory lock that serialises the results of one email.
EMAIL_LOCK_KEY = 7_214_002


# Gap left after the last group when no priority is given.
PRIORITY_STEP = 10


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
    if name == UQ_GROUP_SIGNAL:
        return DuplicateSignal(group_id)
    return exc


def _check(group: KeywordRuleGroup) -> None:
    check_group_state(
        is_active=group.is_active,
        signals=[signal.to_signal() for signal in group.signals],
    )


class KeywordRuleRepository(BaseRepository[KeywordRuleGroup]):
    """Keyword rule groups and their signals.

    Each write runs in one session: the group invariants (check_group_state)
    are checked on the state that is committed, and unique violations are
    turned into domain errors (409).
    """

    model = KeywordRuleGroup

    async def list_groups(
        self, *, active: bool | None = None
    ) -> Sequence[KeywordRuleGroup]:
        """In priority order (the order in which triage decides)."""
        stmt = select(KeywordRuleGroup).order_by(
            KeywordRuleGroup.priority, KeywordRuleGroup.id
        )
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
                priority=group.priority,
                signals=tuple(signal.to_signal() for signal in group.signals),
            )
            for group in await self.list_groups(active=True)
            if group.signals  # invariant: never empty, but never crash a run on it
        )

    async def create_group(
        self,
        *,
        label: str,
        is_active: bool,
        signals: Iterable[Signal],
        priority: int | None = None,
    ) -> KeywordRuleGroup:
        """Without `priority` the group goes after the existing ones."""
        group = KeywordRuleGroup(
            label=label,
            is_active=is_active,
            signals=[KeywordRuleSignal.from_signal(signal) for signal in signals],
        )
        _check(group)
        async with self._session_factory() as session:
            group.priority = priority or await self._last_priority(session)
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

    async def add_signals(
        self, group_id: int, signals: Iterable[Signal]
    ) -> KeywordRuleGroup | None:
        """All or nothing: a duplicate (also within `signals`) rejects them all."""
        async with self._session_factory() as session:
            group = await self._lock(session, group_id)
            if group is None:
                return None
            group.signals.extend(KeywordRuleSignal.from_signal(s) for s in signals)
            # A signal change is a change of the group.
            group.updated_at = datetime.now(UTC)
            await self._commit(session, label=group.label, group_id=group_id)
            return await self._reload(session, group_id)

    async def remove_signal(
        self, group_id: int, signal_id: int
    ) -> KeywordRuleGroup | None:
        """Removing the last signal deactivates the group (empty groups are inactive)."""
        async with self._session_factory() as session:
            group = await self._lock(session, group_id)
            if group is None:
                return None
            signal = next((s for s in group.signals if s.id == signal_id), None)
            if signal is None:
                raise SignalNotFound(group_id, signal_id)
            group.signals.remove(signal)
            if not group.signals:
                group.is_active = False
            _check(group)
            group.updated_at = datetime.now(UTC)
            await self._commit(session, label=group.label, group_id=group_id)
            return await self._reload(session, group_id)

    async def apply_signal_change(
        self, label: str, *, add: Sequence[Signal], remove: Collection[SignalRef]
    ) -> KeywordRuleGroup | None:
        """Change of an approved proposal, in one transaction.

        Unknown label: a new active group, last in priority, with the `add`
        signals (None if there are none). Signals are compared by type and
        normalized value; adding an existing one only updates its strength. A
        group left without signals is deactivated, not deleted.
        """
        removed = {ref.key for ref in remove}
        async with self._session_factory() as session:
            group = await self._by_label(session, label, lock=True)
            if group is None:
                if not add:
                    return None
                group = KeywordRuleGroup(
                    label=label,
                    priority=await self._last_priority(session),
                    is_active=True,
                    signals=[],
                )
                session.add(group)

            group.signals = [
                s for s in group.signals if s.to_signal().key not in removed
            ]
            # DELETE before INSERT: re-adding a removed signal must not collide.
            await session.flush()
            current = {s.to_signal().key: s for s in group.signals}
            for signal in add:
                if (row := current.get(signal.key)) is None:
                    row = current[signal.key] = KeywordRuleSignal.from_signal(signal)
                    group.signals.append(row)
                row.strength = signal.strength.value
            if not group.signals:
                group.is_active = False
            _check(group)
            group.updated_at = datetime.now(UTC)
            await self._commit(session, label=label, group_id=group.id)
            return await self._reload(session, group.id)

    # --- Helpers ------------------------------------------------------------------------

    async def _last_priority(self, session: AsyncSession) -> int:
        highest = await session.scalar(select(func.max(KeywordRuleGroup.priority)))
        return (highest or 0) + PRIORITY_STEP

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
        # Fresh state after commit: timestamps, signal ids and order.
        stmt = (
            select(KeywordRuleGroup)
            .where(KeywordRuleGroup.id == group_id)
            .execution_options(populate_existing=True)
        )
        group = await session.scalar(stmt)
        assert group is not None
        return group


# --- Triage results ---------------------------------------------------------------------


def _applied() -> ColumnElement[bool]:
    return and_(
        TriageResult.dry_run.is_(False),
        TriageResult.status.in_([status.value for status in APPLIED_STATUSES]),
    )


def _dry_result() -> ColumnElement[bool]:
    return and_(
        TriageResult.dry_run.is_(True),
        TriageResult.status != TriageStatus.FAILED.value,
    )


def _from(sources: Collection[DecisionSource]) -> ColumnElement[bool]:
    return TriageResult.source.in_([source.value for source in sources])


class TriageResultRepository(BaseRepository[TriageResult]):
    model = TriageResult

    async def applied_gmail_ids(self, gmail_ids: Collection[str]) -> set[str]:
        """The given emails that already have a real (not dry-run) applied result."""
        if not gmail_ids:
            return set()
        stmt = (
            select(TriageResult.gmail_id)
            .where(
                TriageResult.gmail_id.in_(list(gmail_ids)),
                _applied(),
            )
            .distinct()
        )
        async with self._session_factory() as session:
            return set((await session.scalars(stmt)).all())

    async def settled_gmail_ids(
        self, gmail_ids: Collection[str], dry_sources: Collection[DecisionSource]
    ) -> set[str]:
        """The given emails that a worker pass has nothing left to do with.

        Applied in Gmail, or with a dry result of an origin that is still in
        dry run (`dry_sources`, see RunMode).
        """
        if not gmail_ids:
            return set()
        stmt = select(TriageResult.gmail_id).where(
            TriageResult.gmail_id.in_(list(gmail_ids)),
            or_(_applied(), and_(_dry_result(), _from(dry_sources))),
        )
        async with self._session_factory() as session:
            return set((await session.scalars(stmt)).all())

    async def outdated_dry_ids(
        self, dry_sources: Collection[DecisionSource]
    ) -> set[str]:
        """Emails never applied, with a dry result of an origin that may write now."""
        applied = select(TriageResult.gmail_id).where(_applied())
        stmt = select(TriageResult.gmail_id).where(
            _dry_result(),
            ~_from(dry_sources),
            TriageResult.gmail_id.not_in(applied),
        )
        async with self._session_factory() as session:
            return set((await session.scalars(stmt)).all())

    async def failed_attempts(
        self, dry_sources: Collection[DecisionSource]
    ) -> dict[str, int]:
        """Failures per email in the current mode of their origin, only of
        emails still not settled."""
        failed = (
            select(TriageResult.gmail_id, func.count().label("attempts"))
            .where(
                TriageResult.status == TriageStatus.FAILED.value,
                TriageResult.dry_run == _from(dry_sources),
            )
            .group_by(TriageResult.gmail_id)
        )
        async with self._session_factory() as session:
            attempts = {
                row.gmail_id: row.attempts for row in await session.execute(failed)
            }
        settled = await self.settled_gmail_ids(attempts, dry_sources)
        return {id: count for id, count in attempts.items() if id not in settled}

    async def save(
        self, result: TriageResult, decision: PendingDecision | None = None
    ) -> PendingDecision | None:
        """The result and its question for the user, together.

        A new result makes the open question of the same email out of date,
        except that a dry run never touches a question of a real one: then the
        dry question is not stored either, and None is returned.
        """
        async with self._session_factory() as session:
            session.add(result)
            if result.status != TriageStatus.FAILED:
                await session.execute(
                    select(
                        func.pg_advisory_xact_lock(
                            EMAIL_LOCK_KEY, func.hashtext(result.gmail_id)
                        )
                    )
                )
                outdated = (
                    update(PendingDecision)
                    .where(
                        PendingDecision.gmail_id == result.gmail_id,
                        PendingDecision.status == DecisionStatus.PENDING.value,
                    )
                    .values(status=DecisionStatus.SUPERSEDED.value)
                )
                if result.dry_run:
                    outdated = outdated.where(PendingDecision.dry_run.is_(True))
                await session.execute(outdated)
            if decision is not None:
                still_open = await session.scalar(
                    select(PendingDecision.id).where(
                        PendingDecision.gmail_id == result.gmail_id,
                        PendingDecision.status == DecisionStatus.PENDING.value,
                    )
                )
                if still_open is not None:
                    decision = None
                else:
                    await session.flush()
                    decision.result_id = result.id
                    session.add(decision)
            await session.commit()
            await session.refresh(result)
            if decision is not None:
                await session.refresh(decision)
            return decision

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


@dataclass
class DecisionClaim:
    """A decision locked for the user's answer (None: it does not exist)."""

    decision: PendingDecision | None
    _session: AsyncSession

    async def resolve(self, result: TriageResult) -> PendingDecision:
        """Stores the answer and its result together, and releases the lock."""
        decision = self.decision
        assert decision is not None
        self._session.add(result)
        await self._session.flush()
        decision.status = DecisionStatus.RESOLVED.value
        decision.resolved_at = datetime.now(UTC)
        decision.resolution_category = result.category
        decision.resolution_action = result.action
        decision.resolution_mark_as_read = result.mark_as_read
        decision.resolution_dry_run = result.dry_run
        decision.resolution_result_id = result.id
        await self._session.commit()
        await self._session.refresh(decision)
        return decision


class PendingDecisionRepository(BaseRepository[PendingDecision]):
    """Questions are created with their result (TriageResultRepository.save)."""

    model = PendingDecision

    async def search(
        self, status: DecisionStatus | None, *, offset: int = 0, limit: int = 50
    ) -> tuple[Sequence[PendingDecision], int]:
        """Newest first, with the total count for pagination."""
        stmt = select(PendingDecision)
        count = select(func.count()).select_from(PendingDecision)
        if status is not None:
            stmt = stmt.where(PendingDecision.status == status.value)
            count = count.where(PendingDecision.status == status.value)
        stmt = stmt.order_by(
            PendingDecision.created_at.desc(), PendingDecision.id.desc()
        )
        async with self._session_factory() as session:
            items = (await session.scalars(stmt.offset(offset).limit(limit))).all()
            total = await session.scalar(count) or 0
        return items, total

    @asynccontextmanager
    async def claim(self, decision_id: int) -> AsyncGenerator[DecisionClaim]:
        """Locks the decision (FOR UPDATE) until resolve() or the end of the
        block; without resolve() nothing changes."""
        stmt = (
            select(PendingDecision)
            .where(PendingDecision.id == decision_id)
            .with_for_update()
        )
        async with self._session_factory() as session:
            yield DecisionClaim(await session.scalar(stmt), session)
