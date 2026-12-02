import json
import uuid
from datetime import date
from unittest.mock import AsyncMock
from types import SimpleNamespace

import pytest

from app.agents.models.automation import AgentAutomation
from app.agents.providers.base import ChatResponse
from app.agents.services import automation_service as svc, automatic_categorization as auto
from app.models.rule import Rule
from app.models.transaction import Transaction
from app.services import email_service, rule_service
from tests.test_agent_automations import automations_on  # noqa: F401


async def make_tx(session, user, account, name, *, category=None, day=1, **kwargs):
    tx = Transaction(user_id=user.id, workspace_id=account.workspace_id, account_id=account.id,
        description=name, amount=10, currency="BRL", date=date(2026, 11, day), type="debit",
        category_id=category, source=kwargs.pop("source", "sync"), **kwargs)
    session.add(tx)
    await session.flush()
    return tx


async def run_auto(session, agent, user, row=None):
    if row is None:
        row = AgentAutomation(workspace_id=agent.workspace_id, user_id=user.id, agent_id=agent.id)
        await svc.configure(session, row, svc.AutomationInput(name="Auto", prompt="Categorize", frequency="after_sync", mode="auto_category"))
    run = await svc.queue_run(session, row, f"manual:{uuid.uuid4()}")
    await session.commit()
    claimed = await svc.claim(session)
    assert claimed[0] == run.id
    await svc.execute_run(session, *claimed)
    await session.refresh(run)
    return row, run


async def test_auto_classifies_learns_and_audits_without_email(session, test_agent, test_user, test_account, test_categories, automations_on, monkeypatch):
    cat = test_categories[0].id
    a = await make_tx(session, test_user, test_account, "SUPERMERCADO EXEMPLO", day=1)
    b = await make_tx(session, test_user, test_account, "SUPERMERCADO EXEMPLO", day=2)
    manual = await make_tx(session, test_user, test_account, "MANUAL", category=test_categories[1].id, source="manual")
    split = await make_tx(session, test_user, test_account, "SPLIT", has_category_lines=True)
    transfer = await make_tx(session, test_user, test_account, "PIX RECEBIDO")
    unclear = await make_tx(session, test_user, test_account, "UNKNOWN")
    await session.commit()
    async def chat(messages, **kwargs):
        assert kwargs['tools'] is None
        payload = json.loads(messages[-1].content)['data']
        assert {r['id'] for r in payload['transactions']} == {str(a.id), str(b.id), str(unclear.id)}
        return ChatResponse(content=json.dumps({'decisions': [
            {'transaction_id':str(t.id),'category_id':str(cat),'confidence':'high','learn_rule':True} for t in (a,b)
        ] + [{'transaction_id':str(unclear.id),'category_id':None,'confidence':'uncertain','reason':'Unknown merchant'}]}))
    provider = SimpleNamespace(name='test', chat=chat)
    monkeypatch.setattr(auto, '_provider_and_model_for', AsyncMock(return_value=(provider,'test-model')))
    sender = AsyncMock()
    monkeypatch.setattr(email_service, 'send_email', sender)
    row, run = await run_auto(session, test_agent, test_user)
    assert run.status == 'completed', run.error
    assert run.email_status == 'off' and len(run.snapshot['categorized']) == 2
    assert len(run.snapshot['rules_created']) == 1
    assert {x['id'] for x in run.snapshot['needs_review']} == {str(transfer.id),str(unclear.id)}
    assert a.category_id == b.category_id == cat
    assert manual.category_id == test_categories[1].id and split.category_id is None and transfer.category_id is None
    sender.assert_not_awaited()
    rule = await session.get(Rule, uuid.UUID(run.snapshot['rules_created'][0]['id']))
    assert rule.actions == [{'op':'set_category','value':str(cat)}]
    future = await make_tx(session,test_user,test_account,'SUPERMERCADO EXEMPLO',day=3)
    await rule_service.apply_rules_to_transaction(session,test_user.id,future)
    assert future.category_id == cat
    future.category_id = test_categories[1].id
    await rule_service.apply_rules_to_transaction(session,test_user.id,future)
    assert future.category_id == test_categories[1].id


async def test_invalid_model_ids_fail_closed(session,test_agent,test_user,test_account,test_categories,automations_on,monkeypatch):
    tx = await make_tx(session,test_user,test_account,'MARKET')
    await session.commit()
    response = ChatResponse(content=json.dumps({'decisions':[{'transaction_id':str(tx.id),'category_id':str(uuid.uuid4()),'confidence':'high'}]}))
    monkeypatch.setattr(auto,'_provider_and_model_for',AsyncMock(return_value=(SimpleNamespace(name='test',chat=AsyncMock(return_value=response)),'test')))
    _, run = await run_auto(session,test_agent,test_user)
    assert run.status == 'failed'
    await session.refresh(tx)
    assert tx.category_id is None


async def test_rechecks_category_after_inference(session,test_agent,test_user,test_account,test_categories,automations_on,monkeypatch):
    tx = await make_tx(session,test_user,test_account,'MARKET')
    await session.commit()
    async def chat(*args, **kwargs):
        tx.category_id = test_categories[1].id
        await session.commit()
        return ChatResponse(content=json.dumps({'decisions':[{'transaction_id':str(tx.id),'category_id':str(test_categories[0].id),'confidence':'high'}]}))
    monkeypatch.setattr(auto,'_provider_and_model_for',AsyncMock(return_value=(SimpleNamespace(name='test',chat=chat),'test')))
    _,run = await run_auto(session,test_agent,test_user)
    assert run.status == 'completed' and not run.snapshot['categorized']
    assert tx.category_id == test_categories[1].id


async def test_auto_email_rejected(client,test_agent,auth_headers,automations_on):
    path=f'/api/agents/{test_agent.id}/automations'
    response=await client.post(path,headers=auth_headers,json={'name':'Auto','prompt':'Classify','mode':'auto_category','email':True})
    assert response.status_code == 422
