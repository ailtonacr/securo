"""Scheduled agent safety, deterministic reports and HTML transport."""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
import json

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.agents.config import get_agent_settings
from app.agents.models.automation import AgentAutomation, AutomationRun
from app.agents.runtime.executor import ExecutorEvent
from app.agents.services import automation_service as svc, conversation_service
from app.core.config import get_settings
from app.models.notification import Notification
from app.services import email_service
from app.services.financial_email import report_email


@pytest.fixture
def automations_on(monkeypatch):
    monkeypatch.setattr(get_agent_settings(), "enabled", True)
    monkeypatch.setattr(get_agent_settings(), "automations_enabled", True)
    monkeypatch.setattr(get_settings(), "managed_instance", False)
    return get_agent_settings()


def sample_snapshot():
    return {"currency": "BRL", "income": 4500, "expenses": 1870, "net": 2630,
            "expense_change_pct": 12.4, "categories": [{"name": "<script>merchant</script>", "amount": 680}],
            "budgets": [{"name": "Lazer", "actual": 550, "limit": 500, "percent": 110}]}


def test_calendar_and_timezones():
    now = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
    config = svc.AutomationInput(name="Review", prompt="Review", weekday=6, hour=19)
    assert svc.next_run(config, now) == datetime(2026, 12, 6, 22, tzinfo=timezone.utc)
    config.frequency = "monthly"
    assert svc.next_run(config, now) == datetime(2027, 1, 1, 22, tzinfo=timezone.utc)
    config.frequency = "after_sync"
    assert svc.next_run(config, now) is None
    assert svc.period_for("monthly", date(2026, 12, 1)) == (date(2026, 11, 1), date(2026, 11, 30))
    with pytest.raises(ValidationError):
        svc.AutomationInput(name="Review", prompt="Review", timezone="Invalid/Zone")
    with pytest.raises(ValidationError):
        svc.AutomationInput(name="Review", prompt="Review", mode="auto")


def test_email_html_escaped_and_private_by_default():
    values = dict(to="test@example.com", title="Review <script>", period="2026-11-23 — 2026-11-29",
                  snapshot=sample_snapshot(), analysis='<img src=x onerror=alert(1)>', link="https://securo.example/agents/abc", language="pt-BR")
    private = report_email(**values)
    assert private.html and "4.500" not in private.html and "onerror" not in private.html
    assert "merchant" not in private.text
    detailed = report_email(**values, detailed=True)
    assert detailed.html and "R$ 4.500,00" in detailed.html
    assert "&lt;script&gt;merchant" in detailed.html and "<script>" not in detailed.html
    assert "<img" not in detailed.html and "&lt;img" in detailed.html
    assert "110%" in detailed.html and 'width="100%"' in detailed.html
    with pytest.raises(ValueError):
        report_email(**{**values, "link": "javascript:alert(1)"})


async def test_html_transports(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "email_enabled", True)
    monkeypatch.setattr(settings, "email_provider", "resend")
    monkeypatch.setattr(settings, "email_from", "Securo <sender@example.com>")
    monkeypatch.setattr(settings, "smtp_host", "mail.example.com")
    calls = []
    def handle(req):
        calls.append(json.loads(req.content))
        return httpx.Response(200, json={"id": "test"})
    monkeypatch.setattr(email_service, "_httpx_client", lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    msg = email_service.Email(to="test@example.com", subject="Report", text="Plain", html="<p>HTML</p>")
    await email_service.send_email(msg)
    assert calls[0]["html"] == "<p>HTML</p>" and calls[0]["text"] == "Plain"
    monkeypatch.setattr(settings, "email_provider", "smtp")
    monkeypatch.setattr(settings, "smtp_security", "starttls")
    relay = MagicMock()
    monkeypatch.setattr(email_service.smtplib, "SMTP", MagicMock(return_value=relay))
    await email_service.send_email(msg)
    mime = relay.send_message.call_args.args[0]
    assert mime.get_content_type() == "multipart/alternative"
    assert mime.get_body(preferencelist=("plain",)).get_content().strip() == "Plain"
    assert mime.get_body(preferencelist=("html",)).get_content().strip() == "<p>HTML</p>"


async def test_api_isolation_manual_queue_and_execution(client, session, test_agent, test_user, auth_headers, admin_auth_headers, automations_on, monkeypatch):
    path = f"/api/agents/{test_agent.id}/automations"
    payload = {"name":"Weekly review", "prompt":"Review", "frequency":"weekly"}
    created = await client.post(path, headers=auth_headers, json=payload)
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    assert (await client.get(path, headers=auth_headers)).json()["items"][0]["id"] == aid
    assert (await client.get(path, headers=admin_auth_headers)).status_code in (403, 404)
    assert (await client.post(path + f"/{aid}/run", headers=auth_headers)).status_code == 202
    assert (await client.post(path + f"/{aid}/run", headers=auth_headers)).status_code == 409
    assert (await client.delete(path + f"/{aid}", headers=auth_headers)).status_code == 409
    monkeypatch.setattr(svc, "snapshot_for", AsyncMock(return_value=sample_snapshot()))
    monkeypatch.setattr(svc, "uses_instance_connection", AsyncMock(return_value=False))
    monkeypatch.setattr(svc.quota_service, "check_assistant_message", AsyncMock())
    class FakeExecutor:
        def __init__(self, *, mcp):
            assert mcp.server_names() == ["securo"]
            assert mcp._allow_proposals
        async def run(self, **kwargs):
            assert kwargs["channel"] == "automation"
            assert kwargs["user_id"] == test_user.id
            await conversation_service.append_message(kwargs["session"], conversation_id=kwargs["conversation_id"], role="assistant", content="Review complete")
            yield ExecutorEvent(type="done", finish_reason="stop")
    monkeypatch.setattr(svc, "AgentExecutor", FakeExecutor)
    claim = await svc.claim(session)
    assert claim is not None
    await svc.execute_run(session, *claim)
    rows = (await client.get(path + f"/{aid}/runs", headers=auth_headers)).json()
    assert rows[0]["status"] == "completed", rows
    assert rows[0]["result"] == "Review complete"
    assert rows[0]["email_status"] == "off"
    assert rows[0]["snapshot"]["net"] == 2630
    notices = (await session.scalars(select(Notification).where(Notification.kind == "automation_report"))).all()
    assert len(notices) == 1 and notices[0].user_id == test_user.id


async def test_due_slots_and_sync_cursor(session, test_agent, test_user, test_connection, automations_on):
    cfg = svc.AutomationInput(name="Daily", prompt="Review", frequency="daily")
    row = AgentAutomation(workspace_id=test_agent.workspace_id, user_id=test_user.id, agent_id=test_agent.id)
    await svc.configure(session, row, cfg)
    row.next_run_at = svc.now() - timedelta(minutes=1)
    await session.commit()
    assert await svc.enqueue_due(session) == 1
    assert await svc.enqueue_due(session) == 0
    claim = await svc.claim(session)
    assert claim
    run = await session.get(AutomationRun, claim[0])
    run.status = "completed"
    await session.commit()
    await svc.configure(session, row, svc.AutomationInput(name="Sync", prompt="Review", frequency="after_sync"))
    assert await svc.enqueue_due(session) == 0
    test_connection.last_sync_at = svc.now() + timedelta(seconds=1)
    await session.commit()
    assert await svc.enqueue_due(session) == 1
    assert await svc.enqueue_due(session) == 0


async def test_snapshot_uses_real_report_calculations(session, test_user, test_workspace, test_transactions):
    start = min(tx.date for tx in test_transactions)
    end = max(tx.date for tx in test_transactions)
    report = await svc.snapshot_for(session, test_workspace.id, test_user.id, start, end)
    assert report['income'] == pytest.approx(8150)
    assert report['expenses'] == pytest.approx(110.4)
    assert report['net'] == pytest.approx(8039.6)


async def test_email_requires_explicit_opt_in(client, test_agent, auth_headers, automations_on, monkeypatch):
    monkeypatch.setattr(get_settings(), 'email_enabled', False)
    response = await client.post(f'/api/agents/{test_agent.id}/automations', headers=auth_headers,
        json={'name':'Review','prompt':'Review','email':True})
    assert response.status_code == 400
