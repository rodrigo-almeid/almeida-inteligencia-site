from fastapi import Request, APIRouter, Depends, HTTPException, status
from sqlalchemy import extract, or_, and_
from sqlalchemy.orm import Session
from typing import List, Optional
import calendar
from datetime import date

from backend.core import models, schemas
from backend.core.database import get_db
from backend.financeiro.routers.chaves import acesso, somente_jwt

router = APIRouter(prefix="/contas", tags=["Contas"])


def somar_meses(data_original: date, meses_a_somar: int) -> date:
    if meses_a_somar == 0:
        return data_original
    mes = data_original.month - 1 + meses_a_somar
    ano = data_original.year + mes // 12
    mes = mes % 12 + 1
    dia = min(data_original.day, calendar.monthrange(ano, mes)[1])
    return date(ano, mes, dia)


@router.post("/", response_model=schemas.ContaResponse, status_code=status.HTTP_201_CREATED)
def criar_conta(request: Request, conta: schemas.ContaCreate, db: Session = Depends(get_db),
                current_user: models.User = Depends(acesso("contas:criar"))):
    escopos = getattr(request.state, "escopos_chave", None)
    if escopos is not None:
        if conta.status is None:
            conta.status = "pendente"
        if conta.status not in ("pendente", "vencida", "paga"):
            raise HTTPException(400, "Status inválido")
        if conta.status == "paga" and "contas:baixar" not in escopos:
            raise HTTPException(403, "Escopo necessário: contas:baixar")
    if conta.categoria_id is not None and not db.query(models.Categoria).filter_by(
        id=conta.categoria_id, user_id=current_user.id
    ).first():
        raise HTTPException(404, "Categoria não encontrada")
    dados_conta = conta.model_dump()
    dados_conta["user_id"] = current_user.id

    tipo_rec = conta.tipo_recorrencia.lower() if conta.tipo_recorrencia else "unica"

    # Lógica de parcelamento
    if tipo_rec == "parcelada" and conta.total_parcelas and conta.total_parcelas > 1:
        primeira_conta = None
        for i in range(conta.total_parcelas):
            dados_parcela = dados_conta.copy()
            dados_parcela["parcela_atual"] = i + 1
            dados_parcela["vencimento"] = somar_meses(conta.vencimento, i)
            if conta.competencia:
                comp_base = somar_meses(date(int(conta.competencia[:4]), int(conta.competencia[5:7]), 1), i)
                dados_parcela["competencia"] = f"{comp_base.year}-{comp_base.month:02d}"

            nova_parcela = models.Conta(**dados_parcela)
            db.add(nova_parcela)
            if i == 0:
                primeira_conta = nova_parcela

        db.commit()
        db.refresh(primeira_conta)
        return primeira_conta
    else:
        nova_conta = models.Conta(**dados_conta)
        db.add(nova_conta)
        db.commit()
        db.refresh(nova_conta)
        return nova_conta


@router.post("/migrar", response_model=schemas.MigrarContasResponse)
def migrar_contas(payload: schemas.MigrarContasRequest, db: Session = Depends(get_db),
                   current_user: models.User = Depends(somente_jwt)):
    """Duplica as contas selecionadas para o mês seguinte (mesmo valor, vencimento +1 mês,
    competência +1 mês), deixando a conta original intacta no mês atual."""
    contas = db.query(models.Conta).filter(
        models.Conta.id.in_(payload.conta_ids),
        models.Conta.user_id == current_user.id
    ).all()

    if not contas:
        raise HTTPException(status_code=404, detail="Nenhuma conta encontrada para migrar")

    novas_contas = []
    for conta in contas:
        novo_vencimento = somar_meses(conta.vencimento, 1)

        nova_competencia = None
        if conta.competencia:
            comp_base = somar_meses(date(int(conta.competencia[:4]), int(conta.competencia[5:7]), 1), 1)
            nova_competencia = f"{comp_base.year}-{comp_base.month:02d}"

        nova_conta = models.Conta(
            descricao=conta.descricao,
            vencimento=novo_vencimento,
            competencia=nova_competencia,
            valor=conta.valor,
            natureza=conta.natureza,
            status="pendente",
            tipo_recorrencia=conta.tipo_recorrencia,
            parcela_atual=conta.parcela_atual,
            total_parcelas=conta.total_parcelas,
            mes_seguinte_processado=0,
            origem=conta.origem,
            forma_pagamento=conta.forma_pagamento,
            categoria_id=conta.categoria_id,
            user_id=current_user.id,
        )
        db.add(nova_conta)
        novas_contas.append(nova_conta)

    db.commit()
    for nova_conta in novas_contas:
        db.refresh(nova_conta)

    return schemas.MigrarContasResponse(migradas=len(novas_contas), novas_contas=novas_contas)


@router.get("/", response_model=list[schemas.ContaResponse])
async def listar_contas(
        mes: Optional[int] = None,
        ano: Optional[int] = None,
        db: Session = Depends(get_db),
        current_user: models.User = Depends(acesso("contas:ler"))
):
    # 1. Começa por buscar apenas as contas do utilizador logado (Segurança)
    query = db.query(models.Conta).filter(models.Conta.user_id == current_user.id)

    # 2. Filtra por competência (se preenchida) ou vencimento como fallback
    if mes and ano:
        competencia_str = f"{ano}-{mes:02d}"
        query = query.filter(
            or_(
                # Tem competência definida e bate com o mês/ano solicitado
                and_(
                    models.Conta.competencia != None,
                    models.Conta.competencia == competencia_str
                ),
                # Sem competência: usa o mês/ano do vencimento
                and_(
                    models.Conta.competencia == None,
                    extract('year', models.Conta.vencimento) == ano,
                    extract('month', models.Conta.vencimento) == mes
                )
            )
        )

    # 3. Devolve apenas as contas filtradas
    return query.all()


@router.put("/{conta_id}", response_model=schemas.ContaResponse)
def atualizar_conta(conta_id: int, conta_atualizada: schemas.ContaCreate, db: Session = Depends(get_db),
                    current_user: models.User = Depends(somente_jwt)):
    conta = db.query(models.Conta).filter(
        models.Conta.id == conta_id,
        models.Conta.user_id == current_user.id
    ).first()

    if not conta:
        raise HTTPException(status_code=404, detail="Conta não encontrada")

    for key, value in conta_atualizada.model_dump().items():
        setattr(conta, key, value)

    db.commit()
    db.refresh(conta)
    return conta


@router.delete("/{conta_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_conta(conta_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(somente_jwt)):
    conta = db.query(models.Conta).filter(
        models.Conta.id == conta_id,
        models.Conta.user_id == current_user.id
    ).first()

    if not conta:
        raise HTTPException(status_code=404, detail="Conta não encontrada")

    db.delete(conta)
    db.commit()
    return {"mensagem": "Conta eliminada com sucesso"}

@router.post("/{conta_id}/baixar", response_model=schemas.ContaResponse)
def baixar_conta(conta_id: int, db: Session = Depends(get_db),
                 current_user: models.User = Depends(acesso("contas:baixar"))):
    """Marca como paga sem alterar os demais campos. Repetir mantém a mesma baixa."""
    conta = db.query(models.Conta).filter_by(id=conta_id, user_id=current_user.id).first()
    if not conta:
        raise HTTPException(404, "Conta não encontrada")
    if conta.status != "paga":
        conta.status = "paga"
        db.commit()
        db.refresh(conta)
    return conta
