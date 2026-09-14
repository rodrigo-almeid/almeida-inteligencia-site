import os
import io
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email import encoders
from datetime import date

import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import extract, or_, and_

from backend.core.database import SessionLocal
from backend.core import models


MESES = [
    "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
]


def _fmt_brl(v: float) -> str:
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {s}" if v >= 0 else f"- R$ {s}"


def _gerar_excel(db, user, mes: int, ano: int) -> bytes:
    comp = f"{ano}-{mes:02d}"
    contas = (
        db.query(models.Conta)
        .filter(
            models.Conta.user_id == user.id,
            or_(
                and_(models.Conta.competencia != None, models.Conta.competencia == comp),
                and_(
                    models.Conta.competencia == None,
                    extract("year",  models.Conta.vencimento) == ano,
                    extract("month", models.Conta.vencimento) == mes,
                ),
            ),
        )
        .order_by(models.Conta.natureza, models.Conta.vencimento)
        .all()
    )

    cats = {
        c.id: c.nome
        for c in db.query(models.Categoria)
        .filter(models.Categoria.user_id == user.id)
        .all()
    }

    titulo = f"{MESES[mes - 1]} {ano}"
    output = io.BytesIO()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Contas"

    ws.merge_cells("A1:G1")
    ws["A1"] = f"Almeida Inteligência — {titulo}"
    ws["A1"].font = Font(bold=True, size=14, color="3DDB82", name="Calibri")
    ws["A1"].fill = PatternFill("solid", fgColor="0A0F0A")
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 34

    ws.merge_cells("A2:G2")
    ws["A2"] = f"Backup diário — {date.today().strftime('%d/%m/%Y')}  ·  {user.email}"
    ws["A2"].font = Font(size=9, color="A8B8AA", name="Calibri")
    ws["A2"].fill = PatternFill("solid", fgColor="0A0F0A")
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 18
    ws.row_dimensions[3].height = 6

    headers = ["Descrição", "Vencimento", "Competência", "Categoria", "Natureza", "Status", "Valor (R$)"]
    green_bottom = Border(bottom=Side(style="medium", color="3DDB82"))
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=4, column=col, value=h)
        cell.font = Font(bold=True, color="FFFFFF", name="Calibri", size=10)
        cell.fill = PatternFill("solid", fgColor="1A241C")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = green_bottom
    ws.row_dimensions[4].height = 22

    receitas_total = 0.0
    despesas_total = 0.0
    thin = Border(bottom=Side(style="thin", color="D4E2D6"))

    for i, c in enumerate(contas, 5):
        alt_fill = PatternFill("solid", fgColor="F0F4F1") if i % 2 == 0 else None
        row_data = [
            c.descricao,
            c.vencimento.strftime("%d/%m/%Y") if c.vencimento else "",
            c.competencia or "",
            cats.get(c.categoria_id, "") if c.categoria_id else "",
            c.natureza or "",
            c.status or "",
            float(c.valor),
        ]
        for col, val in enumerate(row_data, 1):
            cell = ws.cell(row=i, column=col, value=val)
            cell.font = Font(name="Calibri", size=10)
            cell.border = thin
            if alt_fill:
                cell.fill = alt_fill
            if col == 7:
                cell.number_format = '"R$" #,##0.00'
                cell.alignment = Alignment(horizontal="right")
            else:
                cell.alignment = Alignment(horizontal="left")
            if col == 5:
                cell.font = Font(name="Calibri", size=10,
                                 color="3DDB82" if val == "receita" else "E24B4A")
            if col == 6:
                clr = {"paga": "3DDB82", "pendente": "F5A623", "vencida": "E24B4A"}.get(val, "A8B8AA")
                cell.font = Font(name="Calibri", size=10, color=clr)

        if c.natureza == "receita":
            receitas_total += float(c.valor)
        else:
            despesas_total += float(c.valor)

    tr = 4 + len(contas) + 2
    saldo = receitas_total - despesas_total
    saldo_cor = "18A558" if saldo >= 0 else "E24B4A"

    for offset, label, val, cor in [
        (0, "TOTAL RECEITAS", receitas_total, "18A558"),
        (1, "TOTAL DESPESAS", despesas_total, "E24B4A"),
        (2, "SALDO",           saldo,          saldo_cor),
    ]:
        top = Border(top=Side(style="medium" if offset == 0 else "thin", color="D4E2D6"))
        lbl = ws.cell(row=tr + offset, column=6, value=label)
        lbl.font = Font(bold=True, size=10, color=cor, name="Calibri")
        lbl.border = top
        lbl.alignment = Alignment(horizontal="right")
        vl = ws.cell(row=tr + offset, column=7, value=val)
        vl.font = Font(bold=True, size=10 if offset < 2 else 12, color=cor, name="Calibri")
        vl.number_format = '"R$" #,##0.00'
        vl.border = top
        vl.alignment = Alignment(horizontal="right")

    for col, w in enumerate([42, 14, 14, 22, 12, 12, 16], 1):
        ws.column_dimensions[get_column_letter(col)].width = w

    ws.sheet_view.showGridLines = False
    wb.save(output)
    return output.getvalue()


def enviar_backup_financeiro():
    smtp_host      = os.getenv("SMTP_HOST", "")
    smtp_port      = int(os.getenv("SMTP_PORT", "587"))
    smtp_user      = os.getenv("SMTP_USER", "")
    smtp_pass      = os.getenv("SMTP_PASS", "")
    smtp_from      = os.getenv("SMTP_FROM", smtp_user)
    recipient      = os.getenv("BACKUP_EMAIL_RECIPIENT", "")

    if not all([smtp_host, smtp_user, smtp_pass, recipient]):
        print("[cron] backup financeiro: SMTP não configurado, pulando")
        return

    hoje = date.today()
    mes, ano = hoje.month, hoje.year

    db = SessionLocal()
    try:
        usuarios = (
            db.query(models.User)
            .join(models.User.perfis)
            .filter(models.Perfil.nome == "automacao_financeira")
            .all()
        )

        if not usuarios:
            print("[cron] backup financeiro: nenhum usuário financeiro encontrado")
            return

        for user in usuarios:
            try:
                excel_bytes = _gerar_excel(db, user, mes, ano)
                fname = f"backup_financeiro_{ano}_{mes:02d}_{hoje.strftime('%d')}.xlsx"

                msg = MIMEMultipart()
                msg["From"]    = smtp_from
                msg["To"]      = recipient
                msg["Subject"] = (
                    f"[Backup] Financeiro — {MESES[mes - 1]} {ano} "
                    f"— {hoje.strftime('%d/%m/%Y')}"
                )

                body = (
                    f"Backup automático das contas financeiras.\n\n"
                    f"Usuário: {user.email}\n"
                    f"Competência: {MESES[mes - 1]} {ano}\n"
                    f"Gerado em: {hoje.strftime('%d/%m/%Y')}\n\n"
                    f"---\nAlmeida Inteligência · Backup Diário"
                )
                msg.attach(MIMEText(body, "plain", "utf-8"))

                part = MIMEBase(
                    "application",
                    "vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
                part.set_payload(excel_bytes)
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", f'attachment; filename="{fname}"')
                msg.attach(part)

                with smtplib.SMTP(smtp_host, smtp_port) as server:
                    server.ehlo()
                    server.starttls()
                    server.login(smtp_user, smtp_pass)
                    server.sendmail(smtp_from, recipient, msg.as_string())

                print(f"[cron] backup financeiro enviado: {user.email} → {recipient}")

            except Exception as e:
                print(f"[cron] erro backup financeiro user {user.email}: {e}")

    finally:
        db.close()
