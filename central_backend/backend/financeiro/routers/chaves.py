import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.models import ChaveFinanceira, User
from backend.core.security import get_current_user, require_perfil

Escopo = Literal["contas:ler", "contas:criar", "contas:baixar", "cartao:ler",
                 "cartao:lancar", "cartao:pagar"]
somente_jwt = require_perfil("automacao_financeira")
api_key = APIKeyHeader(name="X-API-Key", scheme_name="ChaveFinanceira", auto_error=False)
bearer = OAuth2PasswordBearer(tokenUrl="auth/login", auto_error=False, scheme_name="JwtFinanceiro")
router = APIRouter(prefix="/chaves-financeiras", tags=["Chaves financeiras"])
log = logging.getLogger("uvicorn.error")


def agora():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def digest(valor: str):
    return hashlib.sha256(valor.encode()).hexdigest()


def acesso(escopo: Escopo):
    def validar(request: Request, db: Session = Depends(get_db),
                chave: str = Depends(api_key), token: str = Depends(bearer)):
        if "x-api-key" not in request.headers:
            if not token:
                raise HTTPException(401, "Não autenticado", headers={"WWW-Authenticate": "Bearer"})
            return somente_jwt(token, db)
        if "authorization" in request.headers or len(request.headers.getlist("x-api-key")) != 1:
            raise HTTPException(400, "Use apenas uma credencial")
        registro = db.query(ChaveFinanceira).filter(
            ChaveFinanceira.digest == digest(chave or ""),
            ChaveFinanceira.revogada_em.is_(None),
            ChaveFinanceira.expira_em > agora(),
        ).first()
        if not registro:
            raise HTTPException(401, "Chave inválida, expirada ou revogada")
        usuario = db.get(User, registro.user_id)
        if not usuario or not any(p.nome == "automacao_financeira" for p in usuario.perfis):
            raise HTTPException(403, "Perfil financeiro necessário")
        if escopo not in registro.escopos.split(","):
            raise HTTPException(403, "Escopo necessário: " + escopo)
        request.state.escopos_chave = registro.escopos.split(",")
        log.info("chave_financeira=%s usuario=%s operacao=%s rota=%s",
                 registro.id, usuario.id, escopo, request.url.path)
        return usuario
    return validar


class CriarChave(BaseModel):
    nome: str = Field(min_length=1, max_length=80, pattern=r"\S")
    escopos: list[Escopo] = Field(min_length=1, max_length=6)
    dias: int = Field(default=90, ge=1, le=365)


class DadosChave(BaseModel):
    id: int
    nome: str
    escopos: list[Escopo]
    criada_em: datetime
    expira_em: datetime
    revogada_em: datetime | None


class ChaveEmitida(DadosChave):
    chave: str


def dados(row):
    return dict(id=row.id, nome=row.nome, escopos=row.escopos.split(","),
                criada_em=row.criada_em.replace(tzinfo=timezone.utc),
                expira_em=row.expira_em.replace(tzinfo=timezone.utc),
                revogada_em=row.revogada_em.replace(tzinfo=timezone.utc) if row.revogada_em else None)


@router.post("/", response_model=ChaveEmitida, status_code=201)
def emitir_chave(body: CriarChave, response: Response, db: Session = Depends(get_db),
                 usuario: User = Depends(somente_jwt)):
    valor = "afi_" + secrets.token_urlsafe(32)
    inicio = agora()
    row = ChaveFinanceira(user_id=usuario.id, nome=body.nome.strip(), digest=digest(valor),
                          escopos=",".join(sorted(set(body.escopos))), criada_em=inicio,
                          expira_em=inicio + timedelta(days=body.dias))
    db.add(row)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    log.info("chave_emitida=%s usuario=%s", row.id, usuario.id)
    return dict(dados(row), chave=valor)


@router.get("/", response_model=list[DadosChave])
def listar_chaves(db: Session = Depends(get_db), usuario: User = Depends(get_current_user)):
    rows = db.query(ChaveFinanceira).filter_by(user_id=usuario.id).order_by(ChaveFinanceira.id.desc())
    return [dados(row) for row in rows]


@router.delete("/{chave_id}", status_code=204)
def revogar_chave(chave_id: int, db: Session = Depends(get_db),
                  usuario: User = Depends(get_current_user)):
    row = db.query(ChaveFinanceira).filter_by(id=chave_id, user_id=usuario.id).first()
    if not row:
        raise HTTPException(404, "Chave não encontrada")
    if not row.revogada_em:
        row.revogada_em = agora()
        db.commit()
        log.info("chave_revogada=%s usuario=%s", chave_id, usuario.id)
