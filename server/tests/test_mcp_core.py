"""Ferramentas para IAs (mcp-server/gmd_core.py e gmd_cli.py) contra o servidor de testes."""
import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

PASTA = Path(__file__).resolve().parents[2] / "mcp-server"


def carregar(nome):
    sys.path.insert(0, str(PASTA))
    try:
        spec = importlib.util.spec_from_file_location(nome, PASTA / (nome + ".py"))
        modulo = importlib.util.module_from_spec(spec)
        sys.modules[nome] = modulo
        spec.loader.exec_module(modulo)
        return modulo
    finally:
        sys.path.remove(str(PASTA))


@pytest.fixture
def cli(client, headers, monkeypatch):
    core = carregar("gmd_core")
    modulo = carregar("gmd_cli")

    def api(caminho, corpo=None):
        resposta = client.post("/api/" + caminho, json=corpo, headers=headers) if corpo is not None \
            else client.get("/api/" + caminho, headers=headers)
        if resposta.status_code != 200:
            raise core.Falha(resposta.json().get("erro") or "erro")
        return resposta.json()

    monkeypatch.setattr(core, "_api", api)
    monkeypatch.setattr(core, "SOMENTE_LEITURA", False)
    return modulo


def test_cli_lanca_negocio_carga_e_estoque_com_autor(cli):
    assert cli.executar({"ferramenta": "guia"})["resultado"].startswith("CONTROLE DE CONFINAMENTO")
    item = cli.executar({"ferramenta": "insumo_criar", "args": {"nome": "Milho grão", "materia_seca": 88}, "autor": "Mateus"})
    assert item["ok"] and "obs" not in item["resultado"]["registro"]
    negocio = cli.executar({"ferramenta": "negocio_insumo", "autor": "Mateus", "args": {
        "operacao": "Compra", "item": "milho", "parte": "Grão Futura", "quantidade": 100, "kg_por_unidade": 60,
        "preco_por_unidade": 66, "obs": "Preço estimado"}})
    assert negocio["ok"], negocio
    nid = negocio["resultado"]["negocio"]["id"]
    assert negocio["resultado"]["negocio"]["obs"] == "Preço estimado [Lançado pelo Jarvis a pedido de Mateus]"
    carga = cli.executar({"ferramenta": "carga", "autor": "Mateus", "args": {
        "negocio_id": nid, "situacao": "chegou", "data": "2026-01-10", "quantidade": 3000, "frete": 200, "placa": "abc1d23"}})
    assert carga["ok"], carga
    assert carga["resultado"]["entrada_de_estoque"]["valor"] == 3000 / 60 * 66 + 200
    assert carga["resultado"]["carga"]["obs"] == "[Lançado pelo Jarvis a pedido de Mateus]"
    # peso de descarga vale para estoque e valor; peso de saída só registra a quebra; descarga soma como o frete
    pesada = cli.executar({"ferramenta": "carga", "args": {
        "negocio_id": nid, "situacao": "chegou", "data": "2026-01-11", "quantidade": 1180, "peso_saida": 1200, "frete": 100, "descarga": 50}})
    assert pesada["ok"], pesada
    assert pesada["resultado"]["carga"]["qNf"] == 1200 and pesada["resultado"]["entrada_de_estoque"]["q"] == 1180
    assert pesada["resultado"]["entrada_de_estoque"]["valor"] == 1180 / 60 * 66 + 150
    cid = pesada["resultado"]["carga"]["id"]
    mudou = cli.executar({"ferramenta": "editar", "args": {"colecao": "cargas", "registro_id": cid, "campos": {"descarga": 80, "qNf": 1190}}})
    assert mudou["ok"] and mudou["resultado"]["entradas_de_estoque_recalculadas"] == 1, mudou
    entrada = [c for c in cli.executar({"ferramenta": "listar", "args": {"colecao": "compras"}})["resultado"]["registros"] if c["id"] == "cg_" + cid][0]
    assert entrada["valor"] == 1180 / 60 * 66 + 180
    venda = cli.executar({"ferramenta": "negocio_gado", "args": {
        "operacao": "Venda", "categoria": "Boi gordo", "parte": "Frigorífico", "cabecas": 20, "peso_medio_kg": 540, "preco_arroba": 320}})
    vid = venda["resultado"]["negocio"]["id"]
    embarque = cli.executar({"ferramenta": "carga", "args": {"negocio_id": vid, "situacao": "chegou", "data": "2026-01-12", "quantidade": 20, "frete": 900}})
    assert embarque["ok"] and embarque["resultado"]["carga"]["frete"] == 900 and embarque["resultado"]["entrada_de_estoque"] is None
    eid = embarque["resultado"]["carga"]["id"]
    for peso in (548, 0):  # peso médio do embarque é opcional e pode ser limpo
        assert cli.executar({"ferramenta": "editar", "args": {"colecao": "cargas", "registro_id": eid, "campos": {"peso": peso}}})["ok"]
    nota_no_gado = cli.executar({"ferramenta": "carga", "args": {"negocio_id": vid, "situacao": "chegou", "data": "2026-01-12", "quantidade": 20, "peso_saida": 500}})
    assert nota_no_gado["ok"] is False
    resumo = cli.executar({"ferramenta": "resumo"})["resultado"]
    milho = [g for g in resumo["negocios_em_aberto"] if g["id"] == nid][0]
    assert milho["recebido"] == 4180 and resumo["papel"] == "dono"
    manejo = cli.executar({"ferramenta": "manejo", "args": {"tipo": "Pesagem", "data": "2026-12-20"}})
    assert manejo["ok"] and manejo["resultado"]["registro"]["obs"] == ""


def test_cli_recusa_pedido_invalido_sem_gravar(cli):
    assert cli.executar(None)["ok"] is False
    assert "Ferramenta desconhecida" in cli.executar({"ferramenta": "apagar"})["mensagem"]
    assert cli.executar({"ferramenta": "listar", "args": "negocios"})["ok"] is False
    faltando = cli.executar({"ferramenta": "manejo", "args": {"tipo": "Pesagem", "token": "x"}})
    assert not faltando["ok"] and "Faltou: data" in faltando["mensagem"] and "Não existe: token" in faltando["mensagem"]
    tipo = cli.executar({"ferramenta": "negocio_gado", "args": {
        "operacao": "Compra", "categoria": "Boi magro", "parte": "Fulano", "cabecas": "dez", "peso_medio_kg": 330, "preco_arroba": 360}})
    assert tipo["ok"] is False
    gado = cli.executar({"ferramenta": "negocio_gado", "args": {
        "operacao": "Compra", "categoria": "Boi magro", "parte": "Fulano", "cabecas": 10, "peso_medio_kg": 330, "preco_arroba": 360}})
    chegada = cli.executar({"ferramenta": "carga", "args": {
        "negocio_id": gado["resultado"]["negocio"]["id"], "situacao": "chegou", "data": "2026-01-10", "quantidade": 10}})
    assert chegada["ok"] is False and "aplicativo" in chegada["mensagem"]
    assert cli.executar({"ferramenta": "listar", "args": {"colecao": "cargas"}})["resultado"]["total"] == 0


def _negocio_com_carga(cli):
    cli.executar({"ferramenta": "insumo_criar", "args": {"nome": "Milho grão", "materia_seca": 88}})
    negocio = cli.executar({"ferramenta": "negocio_insumo", "args": {
        "operacao": "Compra", "item": "milho", "parte": "Grão Futura", "quantidade": 100, "kg_por_unidade": 60, "preco_por_unidade": 66}})
    nid = negocio["resultado"]["negocio"]["id"]
    carga = cli.executar({"ferramenta": "carga", "args": {"negocio_id": nid, "situacao": "chegou", "data": "2026-01-10", "quantidade": 3000}})
    return nid, carga["resultado"]["carga"]["id"]


def test_editar_so_aceita_campos_e_valores_validos(cli):
    nid, cid = _negocio_com_carga(cli)
    item = cli.executar({"ferramenta": "listar", "args": {"colecao": "insumos"}})["resultado"]["registros"][0]["id"]
    editar = lambda colecao, rid, campos: cli.executar({"ferramenta": "editar", "args": {"colecao": colecao, "registro_id": rid, "campos": campos}})
    recusados = [("insumos", item, {"un": '<img src=x onerror="x()">'}), ("insumos", item, {"cat": "<b>"}), ("insumos", item, {"ms": 0}),
                 ("insumos", item, {"nome": ""}), ("negocios", nid, {"emb": -60}), ("negocios", nid, {"pu": 0}), ("negocios", nid, {"tipo": "Venda"}),
                 ("negocios", nid, {"cab": 10}), ("negocios", nid, {"parte": 5}), ("negocios", nid, {"status": True}), ("negocios", nid, {"entrega": "2020-01-01"}),
                 ("negocios", nid, {"html": "<script>"}), ("cargas", cid, {"data": "2999-01-01"}), ("cargas", cid, {"q": -1}), ("cargas", cid, {"neg": "outro"}),
                 ("cargas", cid, {"peso": 300}), ("cargas", cid, {"st": "sumiu"})]
    for colecao, rid, campos in recusados:
        assert editar(colecao, rid, campos)["ok"] is False, campos
    assert cli.executar({"ferramenta": "listar", "args": {"colecao": "insumos"}})["resultado"]["registros"][0]["un"] == "kg"
    certo = editar("negocios", nid, {"pu": 70, "parte": "  Grão Futura Ltda ", "obs": "preço corrigido"})
    assert certo["ok"] and certo["resultado"]["registro"]["parte"] == "Grão Futura Ltda" and certo["resultado"]["entradas_de_estoque_recalculadas"] == 1
    compra = cli.executar({"ferramenta": "listar", "args": {"colecao": "compras"}})["resultado"]["registros"][0]
    assert compra["valor"] == 3000 / 60 * 70
    assert editar("manejos", "nao-existe", {"feito": "2026-12-10"})["ok"] is False


def test_conflito_de_horario_nao_deixa_negocio_e_estoque_em_versoes_diferentes(cli, client, headers):
    nid, cid = _negocio_com_carga(cli)
    estado = client.post("/api/sync", json={"since": 0, "changes": []}, headers=headers).json()
    negocio = next(c for c in estado["changes"] if c["col"] == "negocios")
    adiantado = negocio["ts"] + 2 * 60 * 1000  # outro aparelho, com o relógio dois minutos à frente, regrava o negócio
    assert client.post("/api/sync", json={"since": estado["rev"], "changes": [
        {"col": "negocios", "id": nid, "data": negocio["data"], "ts": adiantado}]}, headers=headers).status_code == 200
    editado = cli.executar({"ferramenta": "editar", "args": {"colecao": "negocios", "registro_id": nid, "campos": {"pu": 70}}})
    assert editado["ok"], editado
    final = {(c["col"], c["id"]): c["data"] for c in client.post("/api/sync", json={"since": 0, "changes": []}, headers=headers).json()["changes"]}
    assert final[("negocios", nid)]["pu"] == 70 and final[("compras", "cg_" + cid)]["valor"] == 3000 / 60 * 70


def test_cli_le_stdin_e_responde_uma_linha_ascii(cli, monkeypatch, capsys):
    entrada = io.TextIOWrapper(io.BytesIO(json.dumps({"ferramenta": "guia"}).encode("utf-8")))
    monkeypatch.setattr(sys, "stdin", entrada)
    assert cli.main() == 0
    saida = capsys.readouterr().out
    assert saida.count("\n") == 1 and saida.isascii() and json.loads(saida)["ok"] is True
