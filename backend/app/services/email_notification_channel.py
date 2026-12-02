"""Opt-in financial alerts; emails carry no balances or transaction details."""
from app.core.config import get_settings
from app.services.email_service import Email, send_email
from app.services.financial_email import layout
from app.services.notification_channels import Channel, Message, Refused
from app.services.workspace_status_service import account_write_refusal, is_suspended


class EmailNotificationChannel(Channel):
    name = "email"

    async def reaches(self, session, user) -> bool:
        return bool(get_settings().email_enabled and user.is_active and user.is_verified and user.email and not account_write_refusal(user))

    async def send(self, session, message: Message) -> None:
        if not await self.reaches(session, message.user) or await is_suspended(session, message.workspace_id):
            raise Refused("recipient_unavailable")
        pt = str(message.locale or "").lower().startswith("pt")
        titles = {
            "connection_error": ("Conexão bancária requer atenção", "Bank connection needs attention"),
            "budget_threshold": ("Alerta de orçamento", "Budget alert"),
            "recurring_failed": ("Despesa recorrente requer atenção", "Recurring transaction needs attention"),
            "flag_overdue": ("Lembretes pendentes", "Pending reminders"),
            "reconciliation_pending": ("Conciliação pendente", "Pending reconciliation"),
            "invoice_overdue": ("Fatura vencida", "Overdue invoice"),
            "group_expense": ("Nova despesa compartilhada", "Shared expense"),
            "group_settlement": ("Atualização de grupo", "Group update"),
            "backup_failed": ("Falha no backup", "Backup failed"),
            "quota_excess": ("Limite da conta", "Account limit"),
            "account_closing": ("Aviso sobre sua conta", "Account notice"),
        }
        title = titles.get(message.kind, ("Notificação financeira", "Financial notification"))[0 if pt else 1]
        description = "Acesse o Securo para verificar os detalhes e revisar suas pendências." if pt else "Sign in to Securo to review the details."
        link = get_settings().frontend_url.rstrip('/') + '/notifications'
        await send_email(Email(to=message.user.email, subject=title + " · Securo", text=f"{title}\n\n{description}\n\n{link}", html=layout(title, "Securo", f'<p style="line-height:1.6">{description}</p>', link, pt=pt)))
