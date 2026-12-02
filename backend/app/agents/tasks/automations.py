import asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.agents.services import automation_service as svc
from app.core.config import get_settings
from app.core.row_security import workspace_makers
from app.worker import celery_app


async def tick():
    if not svc.enabled():
        return {"queued": 0, "executed": 0}
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    queued = executed = 0
    try:
        for scoped in await workspace_makers(maker):
            async with scoped() as session:
                queued += await svc.enqueue_due(session)
            for _ in range(4):
                async with scoped() as session:
                    claimed = await svc.claim(session)
                    if claimed is None:
                        break
                    await svc.execute_run(session, *claimed)
                    executed += 1
        return {"queued": queued, "executed": executed}
    finally:
        await engine.dispose()


@celery_app.task(name="app.agents.tasks.automations.tick")
def automation_tick():
    return asyncio.run(tick())
