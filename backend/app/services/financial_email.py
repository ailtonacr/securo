"""Trusted HTML email templates. No model-provided HTML or remote resources."""
from decimal import Decimal
from html import escape
from urllib.parse import urlsplit

from app.services.email_service import Email


def _safe_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Invalid application URL")
    return escape(url, quote=True)


def _money(value, currency: str, pt: bool) -> str:
    number = f"{Decimal(str(value)):,.2f}"
    if pt:
        number = number.translate(str.maketrans({",": ".", ".": ","}))
    return f"{'R$' if currency == 'BRL' else currency} {number}"


def _bar(label: str, value: str, percent: float, color: str) -> str:
    width = max(0, min(100, round(percent)))
    return (f'<tr><td style="padding:8px 0;color:#253932;font-size:14px">{escape(label)}</td>'
            f'<td align="right" style="font-size:14px;font-weight:bold">{escape(value)}</td></tr>'
            '<tr><td colspan="2" style="padding-bottom:8px"><table role="presentation" width="100%" '
            'cellspacing="0" cellpadding="0" style="background:#e9efed"><tr>'
            f'<td width="{width}%" height="8" bgcolor="{color}">&nbsp;</td>'
            f'<td width="{100-width}%" height="8">&nbsp;</td></tr></table></td></tr>')


def layout(title: str, subtitle: str, body: str, link: str, *, pt: bool) -> str:
    # `body` is assembled only from escaped values and constant markup below.
    button = "Abrir Securo" if pt else "Open Securo"
    return ('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width,initial-scale=1"></head><body style="margin:0;background:#eef1f5;'
            'font-family:Arial,sans-serif;color:#19342c"><table role="presentation" width="100%" '
            'cellspacing="0" cellpadding="0"><tr><td align="center" style="padding:20px 8px">'
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
            'style="max-width:600px;background:#ffffff;border-radius:14px;overflow:hidden">'
            '<tr><td bgcolor="#132b27" style="padding:28px;color:#ffffff">'
            '<p style="margin:0 0 20px;color:#8aefbd;font-size:24px;font-weight:bold">securo.</p>'
            f'<h1 style="font-size:28px;margin:0 0 8px">{escape(title)}</h1>'
            f'<p style="color:#b6cdc5;margin:0">{escape(subtitle)}</p></td></tr>'
            f'<tr><td style="padding:24px">{body}'
            f'<p style="margin:28px 0 0;text-align:center"><a href="{_safe_url(link)}" '
            'style="display:inline-block;background:#226e57;color:#ffffff;padding:14px 24px;'
            f'border-radius:8px;text-decoration:none;font-weight:bold">{button}</a></p></td></tr>'
            '<tr><td bgcolor="#f3f6f5" align="center" style="padding:18px;color:#62766d;font-size:12px">'
            'Securo · ' + ('Suas finanças, sob seu controle.' if pt else 'Your finances, under your control.') +
            '</td></tr></table></td></tr></table></body></html>')


def report_email(*, to: str, title: str, period: str, snapshot: dict, analysis: str, link: str,
                 language: str, detailed: bool = False) -> Email:
    pt = language.lower().startswith("pt")
    if not detailed:
        title = "Seu relatório financeiro está pronto" if pt else "Your financial report is ready"
    subtitle = period
    text = [title, period]
    body = ''
    if detailed:
        currency = snapshot["currency"]
        labels = ("Receitas", "Despesas", "Resultado") if pt else ("Income", "Expenses", "Net income")
        for key, label, color in zip(("income", "expenses", "net"), labels, ("#16865d", "#b54747", "#226e57")):
            value = _money(snapshot[key], currency, pt)
            text.append(f"{label}: {value}")
            body += (f'<p style="margin:0;color:#62766d;font-size:13px">{label}</p>'
                     f'<p style="margin:4px 0 20px;font-weight:bold;font-size:28px;color:{color}">{escape(value)}</p>')
        previous = snapshot.get("expense_change_pct")
        if previous is not None:
            label = "Variação das despesas" if pt else "Expense change"
            text.append(f"{label}: {previous:+.1f}%")
            body += f'<p style="color:#62766d">{label}: {previous:+.1f}%</p>'
        heading = "Principais despesas" if pt else "Top expenses"
        body += f'<h2 style="font-size:18px;margin:24px 0 8px">{heading}</h2><table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
        for row in snapshot.get("categories", []):
            value = _money(row["amount"], currency, pt)
            text.append(f'{row["name"]}: {value}')
            body += _bar(row["name"], value, 100 * row["amount"] / max(snapshot["expenses"], .01), "#459c7c")
        body += '</table>'
        if snapshot.get("budgets"):
            heading = "Orçamentos do mês" if pt else "Monthly budgets"
            body += f'<h2 style="font-size:18px;margin:24px 0 8px">{heading}</h2><table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
            for row in snapshot["budgets"]:
                percent = row["percent"]
                value = f'{_money(row["actual"], currency, pt)} / {_money(row["limit"], currency, pt)} ({percent:.0f}%)'
                text.append(f'{row["name"]}: {value}')
                body += _bar(row["name"], value, percent, "#b54747" if percent >= 100 else "#d7a34c" if percent >= 80 else "#459c7c")
            body += '</table>'
        heading = "Análise da IA" if pt else "AI analysis"
        # Plain text only; never execute HTML supplied by a model or a merchant.
        body += f'<h2 style="font-size:18px;margin:24px 0 8px">{heading}</h2><div style="padding:16px;background:#f1f5f4;line-height:1.6">{escape(analysis).replace(chr(10), "<br>")}</div>'
        text.extend([heading, analysis])
    else:
        msg = "Seu relatório está pronto. Acesse sua conta para ver os valores e as sugestões." if pt else "Your report is ready. Sign in to see the figures and suggestions."
        text.append(msg)
        body = f'<p style="font-size:16px;line-height:1.6">{msg}</p>'
    text.append(link)
    # Subject cannot carry user-controlled control characters.
    subject = "Relatório financeiro · Securo" if pt else "Financial report · Securo"
    return Email(to=to, subject=subject, text="\n\n".join(text), html=layout(title, subtitle, body, link, pt=pt))
