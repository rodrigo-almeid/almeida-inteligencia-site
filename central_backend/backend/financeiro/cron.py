import os
from datetime import date

from backend.core.database import SessionLocal
from backend.core import models
from backend.core.mailer import enviar_email, smtp_configurado, XLSX_MIME
from backend.financeiro.routers.relatorios import gerar_excel_contas, MESES


def enviar_backup_financeiro():
    """Envia diariamente o Excel de contas do mês corrente de cada usuário financeiro.

    Destinatário: BACKUP_EMAIL_RECIPIENT, se definido; caso contrário, o e-mail do próprio usuário.
    """
    if not smtp_configurado():
        print("[cron] backup financeiro: SMTP não configurado, pulando")
        return

    recipient_fixo = os.getenv("BACKUP_EMAIL_RECIPIENT", "")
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

        # Agrupa por destinatário: com BACKUP_EMAIL_RECIPIENT definido, todos os
        # usuários caem no mesmo endereço e devem gerar UM único e-mail por dia.
        por_destinatario: dict[str, list] = {}
        for user in usuarios:
            por_destinatario.setdefault(recipient_fixo or user.email, []).append(user)

        assunto = f"[Backup] Financeiro — {MESES[mes - 1]} {ano} — {hoje.strftime('%d/%m/%Y')}"
        for recipient, users in por_destinatario.items():
            try:
                anexos = []
                for user in users:
                    excel_bytes = gerar_excel_contas(db, user, mes, ano, subtitulo="Backup diário —")
                    sufixo = f"_{user.email.split('@')[0]}" if len(users) > 1 else ""
                    fname = f"backup_financeiro_{ano}_{mes:02d}_{hoje.strftime('%d')}{sufixo}.xlsx"
                    anexos.append((fname, excel_bytes, XLSX_MIME))

                lista = "\n".join(f"  - {u.email}" for u in users)
                body = (
                    f"Backup automático das contas financeiras.\n\n"
                    f"Usuários:\n{lista}\n"
                    f"Competência: {MESES[mes - 1]} {ano}\n"
                    f"Gerado em: {hoje.strftime('%d/%m/%Y')}\n\n"
                    f"---\nAlmeida Inteligência · Backup Diário"
                )
                enviar_email(recipient, assunto, body, anexos=anexos)
                print(f"[cron] backup financeiro enviado: {len(users)} usuário(s) → {recipient}")

            except Exception as e:
                print(f"[cron] erro backup financeiro para {recipient}: {e}")

    finally:
        db.close()
