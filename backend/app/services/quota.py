"""Persisted YouTube Data API quota budget (spec §6, §15, §31).

Budgets checked *before* every call, ledger row written right after (committed immediately so
it survives crashes/restarts):
- global units/day  <= youtube_daily_quota_units - youtube_quota_reserve_units
- global search.list calls/day <= daily_youtube_search_budget
- per-workspace units/day <= workspace.daily_youtube_quota_units
- once Google answers quotaExceeded, all calls are refused until the next Pacific day.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import TypeVar
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError
from app.integrations.youtube_data import COST, ProviderQuotaExceeded
from app.models import AppSetting, Workspace
from app.models_research import QuotaLedger

PACIFIC = ZoneInfo("America/Los_Angeles")
EXHAUSTED_KEY = "youtube_provider_quota_exhausted_day"
T = TypeVar("T")


class QuotaBudgetExceeded(AppError):
    status_code = 429
    code = "youtube_quota_budget_exceeded"


def quota_day(now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(PACIFIC).date()


def usage(session: Session, day: date | None = None, workspace_id: int | None = None) -> dict:
    day = day or quota_day()
    q = select(func.coalesce(func.sum(QuotaLedger.units), 0), func.count()).where(QuotaLedger.quota_day == day)
    if workspace_id is not None:
        q = q.where(QuotaLedger.workspace_id == workspace_id)
    units, calls = session.execute(q).one()
    sq = select(func.count()).where(QuotaLedger.quota_day == day, QuotaLedger.endpoint == "search.list")
    if workspace_id is not None:
        sq = sq.where(QuotaLedger.workspace_id == workspace_id)
    return {"units": int(units), "calls": int(calls), "search_calls": int(session.scalar(sq) or 0)}


def summary(session: Session) -> dict:
    s = get_settings()
    day = quota_day()
    g = usage(session, day)
    ex = session.get(AppSetting, EXHAUSTED_KEY)
    per_ws = []
    for ws in session.scalars(select(Workspace).order_by(Workspace.id)):
        u = usage(session, day, ws.id)
        per_ws.append({"workspace_id": ws.id, "name": ws.name, "units": u["units"], "search_calls": u["search_calls"],
                       "budget_units": ws.daily_youtube_quota_units})
    return {
        "quota_day_pacific": day.isoformat(),
        "units_used": g["units"], "calls": g["calls"],
        "units_budget": s.youtube_daily_quota_units - s.youtube_quota_reserve_units,
        "provider_limit_units": s.youtube_daily_quota_units, "reserve_units": s.youtube_quota_reserve_units,
        "search_calls": g["search_calls"], "search_budget": s.daily_youtube_search_budget,
        "provider_quota_exhausted": bool(ex and ex.value == day.isoformat()),
        "workspaces": per_ws,
    }


class QuotaGuard:
    def __init__(self, session: Session, workspace_id: int | None, *, is_mock: bool):
        self.s = session
        self.workspace_id = workspace_id
        self.is_mock = is_mock
        self.units_used = 0

    def check(self, endpoint: str) -> None:
        cfg = get_settings()
        cost = COST[endpoint]
        day = quota_day()
        ex = self.s.get(AppSetting, EXHAUSTED_KEY)
        if ex and ex.value == day.isoformat():
            raise QuotaBudgetExceeded("YouTube reported its daily quota exhausted; calls resume after midnight Pacific.",
                                      details={"quota_day_pacific": day.isoformat()})
        g = usage(self.s, day)
        if g["units"] + cost > cfg.youtube_daily_quota_units - cfg.youtube_quota_reserve_units:
            raise QuotaBudgetExceeded("Global YouTube quota budget for today is used up",
                                      details={"used": g["units"], "cost": cost})
        if endpoint == "search.list" and g["search_calls"] + 1 > cfg.daily_youtube_search_budget:
            raise QuotaBudgetExceeded("Daily search.list budget is used up",
                                      details={"search_calls": g["search_calls"], "budget": cfg.daily_youtube_search_budget})
        if self.workspace_id is not None:
            ws = self.s.get(Workspace, self.workspace_id)
            w = usage(self.s, day, self.workspace_id)
            if ws and w["units"] + cost > ws.daily_youtube_quota_units:
                raise QuotaBudgetExceeded(f"Workspace {ws.name!r} YouTube quota budget for today is used up",
                                          details={"used": w["units"], "budget": ws.daily_youtube_quota_units})

    def _record(self, endpoint: str, outcome: str) -> None:
        units = COST[endpoint]
        self.s.add(QuotaLedger(workspace_id=self.workspace_id, quota_day=quota_day(), endpoint=endpoint,
                               units=units, outcome=outcome, is_mock=self.is_mock))
        self.s.commit()
        self.units_used += units

    def call(self, endpoint: str, fn: Callable[[], T]) -> T:
        self.check(endpoint)
        try:
            result = fn()
        except ProviderQuotaExceeded:
            self._record(endpoint, "quota_exceeded")
            day = quota_day().isoformat()
            row = self.s.get(AppSetting, EXHAUSTED_KEY)
            if row is None:
                self.s.add(AppSetting(key=EXHAUSTED_KEY, value=day))
            else:
                row.value = day
            self.s.commit()
            raise
        except Exception:
            self._record(endpoint, "error")  # Google charges failed requests too
            raise
        self._record(endpoint, "ok")
        return result
