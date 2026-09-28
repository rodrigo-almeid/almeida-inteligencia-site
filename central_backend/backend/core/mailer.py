"""Envio de e-mail via SMTP, configurado pelas variáveis SMTP_* do ambiente."""
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email import encoders

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SMTPNaoConfigurado(RuntimeError):
    pass


def _config() -> dict:
    user = os.getenv("SMTP_USER", "")
    return {
        "host": os.getenv("SMTP_HOST", ""),
        "port": int(os.getenv("SMTP_PORT", "587") or 587),
        "user": user,
        "password": os.getenv("SMTP_PASS", ""),
        "from": os.getenv("SMTP_FROM") or user,
    }


def smtp_configurado() -> bool:
    cfg = _config()
    return all([cfg["host"], cfg["user"], cfg["password"]])


def enviar_email(destinatario: str, assunto: str, corpo: str,
                 anexos: list[tuple[str, bytes, str]] | None = None) -> None:
    """Envia um e-mail em texto puro. `anexos` = [(nome_arquivo, bytes, mime_type)].

    Porta 465 usa SSL direto; as demais usam STARTTLS.
    Lança SMTPNaoConfigurado se faltar configuração, ou smtplib.SMTPException / OSError em falha de envio.
    """
    if not smtp_configurado():
        raise SMTPNaoConfigurado("SMTP não configurado (SMTP_HOST, SMTP_USER, SMTP_PASS)")
    cfg = _config()

    msg = MIMEMultipart()
    msg["From"] = cfg["from"]
    msg["To"] = destinatario
    msg["Subject"] = assunto
    msg.attach(MIMEText(corpo, "plain", "utf-8"))

    for nome, conteudo, mime in anexos or []:
        maintype, subtype = mime.split("/", 1)
        part = MIMEBase(maintype, subtype)
        part.set_payload(conteudo)
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f'attachment; filename="{nome}"')
        msg.attach(part)

    if cfg["port"] == 465:
        server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=30)
    else:
        server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=30)
    with server:
        if cfg["port"] != 465:
            server.ehlo()
            server.starttls()
        server.login(cfg["user"], cfg["password"])
        server.sendmail(cfg["from"], [destinatario], msg.as_string())
