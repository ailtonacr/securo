"""Durable, opt-in scheduled agent runs. A slot is claimed at most once.

Financial mutations remain proposals except the separately authorized,
restricted automatic categorization path.
Never give an unattended agent an external MCP server or an apply token.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import get_agent_settings
from app.agents.mcp.client import MCPRegistry
from app.agents.models.agent import Agent
from app.agents.models.automation import AgentAutomation, AutomationRun
from app.agents.models.conversation import Message
from app.agents.runtime.executor import AgentExecutor, uses_instance_connection
from app.agents.services import conversation_service
from app.core.app_clock import use_resolved_timezone
from app.core.config import get_settings
from app.core.row_security import bind_workspace, in_session_workspace
from app.core.shared_scope import bound_to_workspace
from app.core.workspace_context import resolve_workspace
from app.models.bank_connection import BankConnection
from app.models.notification import Notification
from app.models.user import User
from app.services import budget_service, quota_service, report_service, email_service
from app.services.financial_email import report_email
from app.services.fx_rate_service import stored_rates_only
from app.services.workspace_status_service import hold_active, in_active_workspace

logger = logging.getLogger(__name__)


class AutomationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=4000)
    frequency: Literal["daily", "weekly", "monthly", "after_sync"] = "weekly"
    weekday: int = Field(0, ge=0, le=6)
    hour: int = Field(8, ge=0, le=23)
    minute: int = Field(0, ge=0, le=59)
    timezone: str = Field("America/Sao_Paulo", max_length=80)
    mode: Literal["read", "proposal", "auto_category"] = "proposal"
    email: bool = False
    detailed_email: bool = False
    enabled: bool = True

    @model_validator(mode="after")
    def category_without_email(self):
        if self.mode == "auto_category" and (self.email or self.detailed_email):
            raise ValueError("Automatic categorization does not send email")
        return self

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Invalid IANA timezone") from None
        return value


def enabled() -> bool:
    settings = get_agent_settings()
    return settings.enabled and settings.automations_enabled and not get_settings().managed_instance


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def next_run(config, after: datetime) -> datetime | None:
    if not config.enabled or config.frequency == "after_sync":
        return None
    zone = ZoneInfo(config.timezone)
    local = aware(after).astimezone(zone)
    # First valid calendar slot strictly after now. Monthly means day one.
    # UTC conversion makes a repeated DST hour execute only once.
    for offset in range(370):
        day = local.date() + timedelta(days=offset)
        if config.frequency == "weekly" and day.weekday() != config.weekday:
            continue
        if config.frequency == "monthly" and day.day != 1:
            continue
        slot = datetime(day.year, day.month, day.day, config.hour, config.minute, tzinfo=zone).astimezone(timezone.utc)
        if slot > aware(after):
            return slot
    raise ValueError("No next schedule slot")


def period_for(frequency: str, today: date) -> tuple[date, date]:
    yesterday = today - timedelta(days=1)
    if frequency == "monthly":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if frequency == "daily":
        return yesterday, yesterday
    if frequency == "after_sync":
        return today - timedelta(days=6), today
    return today - timedelta(days=7), yesterday


async def latest_sync(session, workspace_id, user_id):
    return await session.scalar(select(func.max(BankConnection.last_sync_at)).where(
        BankConnection.workspace_id == workspace_id, BankConnection.user_id == user_id,
        BankConnection.status == "active",
    ))


async def validate_owner(session, workspace_id, user_id, agent_id):
    user = await session.get(User, user_id, populate_existing=True)
    if user is None or not user.is_active or user.suspended_at is not None:
        raise ValueError("Inactive account")
    ctx = await resolve_workspace(str(workspace_id), user, session)
    ctx.require_write()
    agent = await session.scalar(select(Agent).where(Agent.id == agent_id,
        Agent.workspace_id == workspace_id, Agent.user_id == user_id,
        Agent.is_archived.is_(False), Agent.is_managed.is_(False)).execution_options(populate_existing=True))
    if agent is None:
        raise ValueError("Only your active agents can be scheduled")
    return user, agent


async def configure(session, row: AgentAutomation, config: AutomationInput):
    user, _ = await validate_owner(session, row.workspace_id, row.user_id, row.agent_id)
    if config.email and not (get_settings().email_enabled and user.is_verified and user.email):
        raise ValueError("Enable instance email and verify your account email first")
    if row.id is not None:
        active = await session.scalar(select(AutomationRun.id).where(AutomationRun.automation_id == row.id,
            AutomationRun.status.in_(["queued", "running"])).limit(1))
        if active:
            raise ValueError("Wait for the current run before changing its settings")
    for key, value in config.model_dump().items():
        setattr(row, key, value)
    row.next_run_at = next_run(row, now())
    row.sync_cursor = await latest_sync(session, row.workspace_id, row.user_id) if row.frequency == "after_sync" else None
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def queue_run(session, row: AgentAutomation, slot: str) -> AutomationRun:
    run = AutomationRun(workspace_id=row.workspace_id, user_id=row.user_id, automation_id=row.id,
                        slot=slot, status="queued", created_at=now(), email_status="off")
    session.add(run)
    await session.flush()
    return run


async def enqueue_due(session: AsyncSession, *, limit: int = 100) -> int:
    stamp = now()
    # A crash after claim cannot safely be retried automatically: the email
    # may already have been accepted by the relay. Surface it in history.
    await session.execute(update(AutomationRun).where(
        in_session_workspace(session, AutomationRun.workspace_id), in_active_workspace(AutomationRun.workspace_id),
        AutomationRun.status == "running", AutomationRun.started_at < stamp - timedelta(minutes=15),
    ).values(status="failed", error="interrupted", finished_at=stamp))
    latest = select(func.max(BankConnection.last_sync_at)).where(
        BankConnection.workspace_id == AgentAutomation.workspace_id, BankConnection.user_id == AgentAutomation.user_id,
        BankConnection.status == "active",
    ).correlate(AgentAutomation).scalar_subquery()
    rows = (await session.scalars(select(AgentAutomation).where(
        in_session_workspace(session, AgentAutomation.workspace_id), in_active_workspace(AgentAutomation.workspace_id),
        AgentAutomation.enabled.is_(True),
        or_(AgentAutomation.next_run_at <= stamp, and_(AgentAutomation.frequency == "after_sync", latest.is_not(None),
            or_(AgentAutomation.sync_cursor.is_(None), latest > AgentAutomation.sync_cursor))),
    ).order_by(AgentAutomation.next_run_at.asc().nulls_last(), AgentAutomation.id).limit(limit).with_for_update(skip_locked=True))).all()
    count = 0
    for row in rows:
        if await session.scalar(select(AutomationRun.id).where(AutomationRun.automation_id == row.id,
                AutomationRun.status.in_(["queued", "running"])).limit(1)):
            continue
        if row.frequency == "after_sync":
            latest = await latest_sync(session, row.workspace_id, row.user_id)
            if latest is None or (row.sync_cursor is not None and aware(latest) <= aware(row.sync_cursor)):
                continue
            row.sync_cursor = latest
            slot = "sync:" + aware(latest).isoformat()
        elif row.next_run_at is not None and aware(row.next_run_at) <= stamp:
            slot = "time:" + aware(row.next_run_at).isoformat()
            row.next_run_at = next_run(row, stamp)
        else:
            continue
        await queue_run(session, row, slot)
        count += 1
    await session.commit()
    return count


async def claim(session: AsyncSession):
    run = await session.scalar(select(AutomationRun).where(
        in_session_workspace(session, AutomationRun.workspace_id), in_active_workspace(AutomationRun.workspace_id),
        AutomationRun.status == "queued",
    ).order_by(AutomationRun.created_at, AutomationRun.id).limit(1).with_for_update(skip_locked=True))
    if run is None:
        await session.rollback()
        return None
    run.status, run.started_at = "running", now()
    await session.commit()
    return run.id, run.workspace_id, run.user_id


async def snapshot_for(session, workspace_id, user_id, start, end):
    with stored_rates_only():
        report = await report_service.get_income_expenses_report(session, workspace_id, user_id,
            start_date=start, end_date=end, interval="daily")
        span = end - start + timedelta(days=1)
        previous = await report_service.get_income_expenses_report(session, workspace_id, user_id,
            start_date=start-span, end_date=start-timedelta(days=1), interval="daily")
        budgets = await budget_service.get_budget_vs_actual(session, workspace_id, user_id, month=end.replace(day=1))
    totals = {b.key: b.value for b in report.summary.breakdowns}
    old = next((b.value for b in previous.summary.breakdowns if b.key == "expenses"), 0)
    expenses = totals.get("expenses", 0)
    return {"currency": report.meta.currency, "income": totals.get("income", 0), "expenses": expenses,
            "net": totals.get("netIncome", 0), "expense_change_pct": (expenses-old)/old*100 if old > 0 else None,
            "categories": [{"name": r.label, "amount": abs(r.value)} for r in sorted(
                (x for x in report.composition if x.group == "expenses"), key=lambda x: abs(x.value), reverse=True)[:8]],
            "budgets": [{"name": b.category_name, "actual": float(b.actual_amount), "limit": float(b.budget_amount),
                         "percent": float(b.percentage_used or 0)} for b in budgets if b.budget_amount and b.budget_amount > 0][:12]}


async def execute_run(session: AsyncSession, run_id, workspace_id, user_id):
    await bind_workspace(session, workspace_id, user_id)
    try:
        run = await session.get(AutomationRun, run_id)
        if run is None or run.status != "running":
            return
        row = await session.get(AgentAutomation, run.automation_id)
        if row is None:
            return
        user, agent = await validate_owner(session, workspace_id, user_id, row.agent_id)
        if not row.enabled or not enabled():
            raise ValueError("Disabled automation")
        if row.mode == "auto_category":
            from app.agents.services.automatic_categorization import classify
            async def guard():
                await validate_owner(session, workspace_id, user_id, row.agent_id)
                if not enabled():
                    raise ValueError("Automations disabled")
            with bound_to_workspace(workspace_id):
                await classify(session, run, row, agent, user, guard=guard)
            return
        zone = ZoneInfo(row.timezone)
        start, end = period_for(row.frequency, now().astimezone(zone).date())
        period = f"{start.isoformat()} — {end.isoformat()}"
        with use_resolved_timezone(zone), bound_to_workspace(workspace_id):
            data = await snapshot_for(session, workspace_id, user_id, start, end)
            instance_llm = await uses_instance_connection(session, agent)
            await quota_service.check_assistant_message(session, workspace_id, instance_llm=instance_llm)
            if workspace_id not in await hold_active(session, [workspace_id]):
                raise ValueError("Workspace suspended")
            conv = await conversation_service.create_conversation(session, workspace_id=workspace_id,
                user_id=user_id, agent_id=agent.id, channel="automation", title=row.name)
            run.conversation_id = conv.id
            await session.commit()
            prompt = (f"Scheduled financial review. Exact reporting dates: {period}. "
                      "Use only this workspace. The following actuals are calculated by Securo; do not change or invent them. "
                      "Offer suggestions only, never say changes were applied. Do not include external links. "
                      "Respond in the account's preferred language.\n" + json.dumps(data, ensure_ascii=False) + "\n" + row.prompt)
            registry = MCPRegistry(builtin_only=True, allow_proposals=row.mode == "proposal")
            executor = AgentExecutor(mcp=registry)
            finished = False
            async def execution_guard():
                await validate_owner(session, workspace_id, user_id, row.agent_id)
                if not enabled():
                    raise ValueError("Automation disabled")
            async with asyncio.timeout(180):
                async for ev in executor.run(session=session, agent=agent, user_id=user_id, workspace_id=workspace_id,
                    conversation_id=conv.id, user_message=prompt, channel="automation", instance_llm=instance_llm, execution_guard=execution_guard):
                    if ev.type == "error":
                        raise RuntimeError("agent_error")
                    if ev.type == "done":
                        finished = ev.finish_reason == "stop"
            if not finished:
                raise RuntimeError("incomplete_report")
            result = await session.scalar(select(Message.content).where(Message.conversation_id == conv.id,
                Message.role == "assistant", Message.content.is_not(None)).order_by(Message.ordinal.desc()).limit(1))
            if not result or not result.strip():
                raise RuntimeError("empty_report")
            user, _ = await validate_owner(session, workspace_id, user_id, row.agent_id)
            if workspace_id not in await hold_active(session, [workspace_id]):
                raise ValueError("Workspace suspended")
            run.snapshot = {**data, "period": period}
            run.result = result[:16000]
            run.status, run.finished_at = "completed", now()
            run.email_status = "pending" if row.email else "off"
            session.add(Notification(workspace_id=workspace_id, user_id=user_id, kind="automation_report",
                dedup_key=f"automation:{run.id}", data={"name": row.name, "agent_id": str(row.agent_id)},
                notified_at=now(), created_at=now()))
            await session.commit()
            # Send only to the verified account address, never a prompt-supplied
            # destination. A lost acknowledgement is not automatically retried.
            if row.email:
                try:
                    user, _ = await validate_owner(session, workspace_id, user_id, row.agent_id)
                    if not user.is_verified or not get_settings().email_enabled or workspace_id not in await hold_active(session, [workspace_id]):
                        raise ValueError("Email delivery unavailable")
                    message = report_email(to=user.email, title=row.name, period=period, snapshot=data,
                        analysis=run.result, link=get_settings().frontend_url.rstrip('/') + f'/agents/{row.agent_id}',
                        language=str((user.preferences or {}).get("language") or "en"), detailed=row.detailed_email)
                    await email_service.send_email(message)
                    run.email_status = "sent"
                except Exception:
                    run.email_status = "failed"
                    logger.warning("Automation email failed: %s", run_id)
                await session.commit()
    except Exception as exc:
        await session.rollback()
        # A held workspace receives no further writes. Keep the original claim
        # for recovery once it becomes active again.
        if workspace_id in await hold_active(session, [workspace_id]):
            await session.execute(update(AutomationRun).where(AutomationRun.id == run_id,
                AutomationRun.user_id == user_id, AutomationRun.workspace_id == workspace_id,
                AutomationRun.status == "running").values(status="failed", error=type(exc).__name__[:64], finished_at=now()))
            await session.commit()
        logger.warning("Automation run failed: %s (%s)", run_id, type(exc).__name__)
