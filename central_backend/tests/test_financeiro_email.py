"""Testes do envio de e-mail do financeiro: mailer, /relatorios/email/contas e backup diário."""
import smtplib
from unittest.mock import patch, MagicMock

import pytest

SMTP_ENV = {
    "SMTP_HOST": "smtp.teste.local",
    "SMTP_PORT": "587",
    "SMTP_USER": "bot@teste.local",
    "SMTP_PASS": "segredo",
    "SMTP_FROM": "bot@teste.local",
}


@pytest.fixture
def smtp_env(monkeypatch):
    for k, v in SMTP_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("BACKUP_EMAIL_RECIPIENT", raising=False)


@pytest.fixture
def sem_smtp(monkeypatch):
    for k in SMTP_ENV:
        monkeypatch.delenv(k, raising=False)


class TestMailer:
    def test_starttls_na_587(self, smtp_env):
        from backend.core.mailer import enviar_email
        with patch("backend.core.mailer.smtplib.SMTP") as mock_smtp:
            server = mock_smtp.return_value
            enviar_email("dest@x.com", "Assunto", "Corpo", anexos=[("a.xlsx", b"abc", "application/octet-stream")])
        mock_smtp.assert_called_once_with("smtp.teste.local", 587, timeout=30)
        server.starttls.assert_called_once()
        server.login.assert_called_once_with("bot@teste.local", "segredo")
        from_addr, to_addrs, raw = server.sendmail.call_args.args
        assert to_addrs == ["dest@x.com"]
        assert 'filename="a.xlsx"' in raw

    def test_ssl_na_465(self, smtp_env, monkeypatch):
        monkeypatch.setenv("SMTP_PORT", "465")
        from backend.core.mailer import enviar_email
        with patch("backend.core.mailer.smtplib.SMTP_SSL") as mock_ssl:
            server = mock_ssl.return_value
            enviar_email("dest@x.com", "Assunto", "Corpo")
        mock_ssl.assert_called_once_with("smtp.teste.local", 465, timeout=30)
        server.starttls.assert_not_called()
        server.sendmail.assert_called_once()

    def test_sem_config_lanca(self, sem_smtp):
        from backend.core.mailer import enviar_email, SMTPNaoConfigurado
        with pytest.raises(SMTPNaoConfigurado):
            enviar_email("dest@x.com", "A", "B")


class TestEnviarContasPorEmail:
    URL = "/relatorios/email/contas?mes=6&ano=2025"

    def test_envia_para_usuario_logado(self, client, auth_headers, user, conta, smtp_env):
        with patch("backend.financeiro.routers.relatorios.enviar_email") as mock_env:
            res = client.post(self.URL, headers=auth_headers)
        assert res.status_code == 200
        assert res.json()["destinatario"] == user.email
        destinatario, assunto, _corpo = mock_env.call_args.args
        assert destinatario == user.email
        assert "Junho 2025" in assunto
        (nome, conteudo, mime), = mock_env.call_args.kwargs["anexos"]
        assert nome == "contas_2025_06.xlsx"
        assert conteudo[:2] == b"PK"  # xlsx é um zip

    def test_503_sem_smtp(self, client, auth_headers, sem_smtp):
        res = client.post(self.URL, headers=auth_headers)
        assert res.status_code == 503

    def test_502_falha_smtp(self, client, auth_headers, smtp_env):
        with patch("backend.financeiro.routers.relatorios.enviar_email",
                   side_effect=smtplib.SMTPAuthenticationError(535, b"bad auth")):
            res = client.post(self.URL, headers=auth_headers)
        assert res.status_code == 502

    def test_sem_auth(self, client):
        res = client.post(self.URL)
        assert res.status_code == 401

    def test_mes_invalido(self, client, auth_headers, smtp_env):
        res = client.post("/relatorios/email/contas?mes=13&ano=2025", headers=auth_headers)
        assert res.status_code == 422


class TestBackupDiario:
    def _rodar(self, db):
        from backend.financeiro import cron
        session = MagicMock(wraps=db)
        session.close = MagicMock()  # não fecha a sessão do teste
        with patch.object(cron, "SessionLocal", return_value=session), \
             patch.object(cron, "enviar_email") as mock_env:
            cron.enviar_backup_financeiro()
        return mock_env

    def test_envia_para_proprio_usuario_sem_recipient(self, db, user, smtp_env):
        mock_env = self._rodar(db)
        mock_env.assert_called_once()
        assert mock_env.call_args.args[0] == user.email

    def test_usa_recipient_fixo(self, db, user, smtp_env, monkeypatch):
        monkeypatch.setenv("BACKUP_EMAIL_RECIPIENT", "backup@x.com")
        mock_env = self._rodar(db)
        assert mock_env.call_args.args[0] == "backup@x.com"

    def test_recipient_fixo_envia_um_unico_email(self, db, user, user2, smtp_env, monkeypatch):
        monkeypatch.setenv("BACKUP_EMAIL_RECIPIENT", "backup@x.com")
        mock_env = self._rodar(db)
        mock_env.assert_called_once()
        assert mock_env.call_args.args[0] == "backup@x.com"
        assert len(mock_env.call_args.kwargs["anexos"]) == 2

    def test_pula_sem_smtp(self, db, user, sem_smtp):
        mock_env = self._rodar(db)
        mock_env.assert_not_called()

    def test_erro_em_um_usuario_nao_interrompe(self, db, user, user2, smtp_env):
        from backend.financeiro import cron
        session = MagicMock(wraps=db)
        session.close = MagicMock()
        with patch.object(cron, "SessionLocal", return_value=session), \
             patch.object(cron, "enviar_email", side_effect=[OSError("down"), None]) as mock_env:
            cron.enviar_backup_financeiro()
        assert mock_env.call_count == 2
