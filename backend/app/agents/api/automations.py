import uuid
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.agents.models.automation import AgentAutomation, AutomationRun
from app.agents.services import automation_service as svc
from app.core.config import get_settings
from app.core.database import get_async_session
from app.core.workspace_context import WorkspaceContext, current_writable_workspace

router = APIRouter(prefix="/api/agents/{agent_id}/automations", tags=["agents"])


def serialize(row):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}


async def owner(agent_id, ctx, session):
    if not svc.enabled():
        raise HTTPException(404, "Automations disabled")
    try:
        await svc.validate_owner(session, ctx.id, ctx.user_id, agent_id)
    except ValueError:
        raise HTTPException(404, "Agent not found") from None


async def find(agent_id, automation_id, ctx, session, lock=False):
    await owner(agent_id, ctx, session)
    query = select(AgentAutomation).where(AgentAutomation.id == automation_id,
        AgentAutomation.agent_id == agent_id, AgentAutomation.user_id == ctx.user_id,
        AgentAutomation.workspace_id == ctx.id)
    row = await session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, "Automation not found")
    return row


@router.get("")
async def list_automations(agent_id: uuid.UUID, ctx: WorkspaceContext = Depends(current_writable_workspace), session: AsyncSession = Depends(get_async_session)):
    await owner(agent_id, ctx, session)
    rows = (await session.scalars(select(AgentAutomation).where(AgentAutomation.agent_id == agent_id,
        AgentAutomation.user_id == ctx.user_id, AgentAutomation.workspace_id == ctx.id))).all()
    return {"email_available": bool(get_settings().email_enabled and ctx.user.is_verified), "items": [serialize(r) for r in rows]}


@router.post("", status_code=201)
async def create(agent_id: uuid.UUID, body: svc.AutomationInput, ctx: WorkspaceContext = Depends(current_writable_workspace), session: AsyncSession = Depends(get_async_session)):
    await owner(agent_id, ctx, session)
    row = AgentAutomation(agent_id=agent_id, user_id=ctx.user_id, workspace_id=ctx.id)
    try:
        return serialize(await svc.configure(session, row, body))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.put("/{automation_id}")
async def change(agent_id: uuid.UUID, automation_id: uuid.UUID, body: svc.AutomationInput, ctx: WorkspaceContext = Depends(current_writable_workspace), session: AsyncSession = Depends(get_async_session)):
    row = await find(agent_id, automation_id, ctx, session, lock=True)
    try:
        return serialize(await svc.configure(session, row, body))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.delete("/{automation_id}", status_code=204)
async def remove(agent_id: uuid.UUID, automation_id: uuid.UUID, ctx: WorkspaceContext = Depends(current_writable_workspace), session: AsyncSession = Depends(get_async_session)):
    row = await find(agent_id, automation_id, ctx, session, lock=True)
    if await session.scalar(select(AutomationRun.id).where(AutomationRun.automation_id == row.id, AutomationRun.status.in_(["running", "queued"])).limit(1)):
        raise HTTPException(409, "Automation is running or queued")
    await session.delete(row)
    await session.commit()


@router.post("/{automation_id}/run", status_code=202)
async def run_now(agent_id: uuid.UUID, automation_id: uuid.UUID, ctx: WorkspaceContext = Depends(current_writable_workspace), session: AsyncSession = Depends(get_async_session)):
    row = await find(agent_id, automation_id, ctx, session, lock=True)
    if not row.enabled:
        raise HTTPException(409, "Automation disabled")
    if await session.scalar(select(AutomationRun.id).where(AutomationRun.automation_id == row.id, AutomationRun.status.in_(["running", "queued"])).limit(1)):
        raise HTTPException(409, "Automation is running or queued")
    run = await svc.queue_run(session, row, f"manual:{uuid.uuid4()}")
    await session.commit()
    return serialize(run)


@router.get("/{automation_id}/runs")
async def runs(agent_id: uuid.UUID, automation_id: uuid.UUID, ctx: WorkspaceContext = Depends(current_writable_workspace), session: AsyncSession = Depends(get_async_session)):
    row = await find(agent_id, automation_id, ctx, session)
    items = (await session.scalars(select(AutomationRun).where(AutomationRun.automation_id == row.id,
        AutomationRun.user_id == ctx.user_id, AutomationRun.workspace_id == ctx.id).order_by(AutomationRun.created_at.desc()).limit(30))).all()
    return [serialize(r) for r in items]
