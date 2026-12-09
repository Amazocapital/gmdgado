"""Níveis de acesso: dono, membro, tratador (só manejo) e consulta (só leitura)."""

import pytest

from server import manage


def auth(token):
    return {"Authorization": "Bearer " + token}


def change(col, record_id="r1", ts=100):
    return {"col": col, "id": record_id, "data": {"id": record_id, "v": 1}, "ts": ts}


def set_role(client, headers, user_id, role):
    return client.post("/api/farm/membros/%s/papel" % user_id, headers=headers, json={"papel": role})


def push(client, token, changes):
    return client.post("/api/sync", headers=auth(token), json={"since": 0, "changes": changes})


def test_convite_cria_membro_que_grava_tudo(client, headers, member):
    assert member["user"]["papel"] == "membro"
    response = push(client, member["token"], [change("lotes"), change("compras")])
    assert response.status_code == 200
    assert response.json()["papel"] == "membro"


@pytest.mark.parametrize("col", ["pesagens", "tratos", "leituras", "sanidade", "manejos"])
def test_tratador_grava_manejo(client, headers, member, col):
    assert set_role(client, headers, member["user"]["id"], "tratador").json() == {"ok": True}
    response = push(client, member["token"], [change(col)])
    assert response.status_code == 200, response.text
    assert response.json()["papel"] == "tratador"


@pytest.mark.parametrize("col", ["lotes", "compras", "despesas", "saidas", "cfg", "baias", "insumos", "dietas",
                                 "negocios", "cargas", "silos"])
def test_tratador_nao_grava_o_resto_e_nada_e_aplicado(client, headers, member, col):
    set_role(client, headers, member["user"]["id"], "tratador")
    record_id = "cfg" if col == "cfg" else "r1"
    response = push(client, member["token"], [change("tratos", "t1"), change(col, record_id)])
    assert response.status_code == 403
    assert "erro" in response.json()
    pulled = push(client, member["token"], []).json()
    assert pulled["changes"] == [] and pulled["rev"] == 0


def test_consulta_so_le(client, headers, member):
    push(client, headers["Authorization"].split()[1], [change("lotes", "l1")])
    set_role(client, headers, member["user"]["id"], "consulta")
    assert push(client, member["token"], [change("tratos")]).status_code == 403
    pulled = push(client, member["token"], [])
    assert pulled.status_code == 200
    body = pulled.json()
    assert body["papel"] == "consulta" and [c["id"] for c in body["changes"]] == ["l1"]
    me = client.get("/api/me", headers=auth(member["token"])).json()
    assert me["user"]["papel"] == "consulta"


def test_papel_vale_na_hora_sem_revogar_token(client, headers, member):
    set_role(client, headers, member["user"]["id"], "consulta")
    assert push(client, member["token"], [change("lotes")]).status_code == 403
    set_role(client, headers, member["user"]["id"], "membro")
    assert push(client, member["token"], [change("lotes")]).status_code == 200


def test_regras_da_rota_de_papel(client, headers, owner, member, other_farm):
    member_id = member["user"]["id"]
    assert set_role(client, auth(member["token"]), owner["user"]["id"], "consulta").status_code == 403
    assert set_role(client, headers, owner["user"]["id"], "membro").status_code == 400
    assert set_role(client, headers, member_id, "dono").status_code == 400
    assert set_role(client, headers, member_id, "qualquer").status_code == 400
    assert client.post("/api/farm/membros/%s/papel" % member_id, headers=headers, json={}).status_code == 400
    assert set_role(client, headers, "nao-existe", "membro").status_code == 404
    assert set_role(client, auth(other_farm["token"]), member_id, "consulta").status_code == 404
    assert client.post("/api/farm/membros/%s/papel" % member_id, json={"papel": "membro"}).status_code == 401
    client.post("/api/farm/membros/%s/remover" % member_id, headers=headers)
    assert set_role(client, headers, member_id, "membro").status_code == 404


def test_cli_definir_papel(client, headers, member, database, monkeypatch, capsys):
    monkeypatch.setenv("GMD_DB", str(database))
    assert manage.main(["definir-papel", "beto", "tratador"]) == 0
    assert push(client, member["token"], [change("lotes")]).status_code == 403
    with pytest.raises(SystemExit) as stop:
        manage.main(["definir-papel", "ana", "membro"])
    assert stop.value.code == 1
    assert client.get("/api/me", headers=headers).json()["user"]["papel"] == "dono"


def test_cli_criar_usuario_com_senha_de_seis_digitos(client, headers, database, monkeypatch):
    monkeypatch.setenv("GMD_DB", str(database))
    assert manage.main(["criar-usuario", "Mateus", "--nome", "Mateus", "--papel", "dono", "--senha", "623076"]) == 0
    response = client.post("/api/auth/login", json={"login": "mateus", "senha": "623076"})
    assert response.status_code == 200 and response.json()["user"]["papel"] == "dono"
    assert response.json()["farm"]["nome"] == "Fazenda A"
    with pytest.raises(SystemExit):
        manage.main(["criar-usuario", "outro", "--nome", "Outro", "--senha", "12345"])
