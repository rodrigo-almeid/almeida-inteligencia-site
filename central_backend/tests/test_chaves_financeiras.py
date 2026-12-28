from datetime import datetime
from backend.core.models import ChaveFinanceira


def emitir(client, headers, *escopos):
    res = client.post("/chaves-financeiras/", headers=headers,
                      json={"nome": "Teste", "escopos": escopos})
    assert res.status_code == 201, res.text
    assert res.headers["cache-control"] == "no-store"
    return {"X-API-Key": res.json()["chave"]}, res.json()["id"]


def test_fluxo(client, db, auth_headers, auth_headers2):
    key, n = emitir(client, auth_headers, "contas:ler", "contas:criar", "contas:baixar")
    assert key["X-API-Key"] != db.get(ChaveFinanceira, n).digest
    assert key["X-API-Key"] not in client.get("/chaves-financeiras/", headers=auth_headers).text
    assert client.get("/chaves-financeiras/", headers=key).status_code == 401
    assert client.delete(f"/chaves-financeiras/{n}", headers=auth_headers2).status_code == 404
    body = dict(descricao="Teste", vencimento="2026-05-10", valor=1, status="pendente")
    conta = client.post("/contas/", headers=key, json=body).json()
    assert client.get("/contas/", headers=key).json() == [conta]
    url = "/contas/" + str(conta["id"])
    assert client.post(url+"/baixar", headers=auth_headers2).status_code == 404
    for _ in range(2):
        assert client.post(url+"/baixar", headers=key).json() == dict(conta, status="paga")
    assert client.delete(url, headers=key).status_code == 401
    assert client.put(url, headers=key, json=body).status_code == 401
    assert client.delete(f"/chaves-financeiras/{n}", headers=auth_headers).status_code == 204
    assert client.get("/contas/", headers=key).status_code == 401


def test_limites(client, db, auth_headers, user):
    key, n = emitir(client, auth_headers, "contas:ler")
    assert client.post("/contas/1/baixar", headers=key).status_code == 403
    assert client.get("/cartoes/", headers=key).status_code == 403
    assert client.get("/contas/", headers={**key, **auth_headers}).status_code == 400
    assert client.get("/contas/", headers={"X-API-Key": "invalida"}).status_code == 401
    user.perfis.clear()
    db.commit()
    assert client.get("/contas/", headers=key).status_code == 403
    db.get(ChaveFinanceira, n).expira_em = datetime(2000, 1, 1)
    db.commit()
    assert client.get("/contas/", headers=key).status_code == 401


def test_cartao(client, auth_headers):
    cartao = client.post("/cartoes/", headers=auth_headers, json=dict(
        nome="Teste", dia_fechamento=5, dia_vencimento=10)).json()
    url = f"/faturas/?cartao_id={cartao['id']}&ano=2026&mes=5"
    leitura, _ = emitir(client, auth_headers, "cartao:ler")
    assert client.get(url, headers=leitura).status_code == 404
    key, _ = emitir(client, auth_headers, "cartao:ler", "cartao:lancar", "cartao:pagar")
    fid = client.get(url, headers=key).json()["id"]
    assert client.get(url, headers=leitura).json()["id"] == fid
    assert client.post("/itens-fatura/", headers=key, json=dict(
        fatura_id=fid, descricao="Teste", data_compra="2026-05-01", valor=1)).status_code == 201
    assert client.post("/pagamentos-fatura/", headers=key, json=dict(
        fatura_id=fid, data_pagamento="2026-05-02", valor=1)).status_code == 201


def test_criar_sem_baixa(client, auth_headers):
    key, _ = emitir(client, auth_headers, "contas:criar")
    body = dict(descricao="Teste", valor=2, vencimento="2026-05-02")
    assert client.post("/contas/", headers=key, json=body).json()["status"] == "pendente"
    assert client.post("/contas/", headers=key, json=dict(body, status="paga")).status_code == 403
    assert client.post("/chaves-financeiras/", headers=key, json={
        "nome": "Teste", "escopos": ["contas:baixar"]}).status_code == 401
