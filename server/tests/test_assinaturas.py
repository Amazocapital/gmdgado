"""Pré-contrato por link: o app cria, a outra parte assina sem conta e o servidor guarda a prova."""
import base64
import hashlib
import json
import zlib

import pytest

from server.assinaturas import documento_valido, png_valido

def png(largura=120, altura=40):
    bloco = lambda tipo, dados: len(dados).to_bytes(4, "big") + tipo + dados + zlib.crc32(tipo + dados).to_bytes(4, "big")
    linhas = b"".join(b"\0" + b"\0\0\0\0" * largura for _ in range(altura))
    return (b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", largura.to_bytes(4, "big") + altura.to_bytes(4, "big") + bytes([8, 6, 0, 0, 0]))
            + bloco(b"IDAT", zlib.compress(linhas)) + bloco(b"IEND", b""))


PNG = "data:image/png;base64," + base64.b64encode(png()).decode()


def doc(**extra):
    d = {"titulo": "Pré-contrato de compra e venda", "ref": "ABC123", "emissao": "2026-12-11", "local": "Lavras - MG",
         "emissor": "Fazenda A", "assina": "Vendedor",
         "partes": [{"papel": "Vendedor", "nome": "Grão Futura", "doc": ""}, {"papel": "Comprador", "nome": "Fazenda A", "doc": "11222333000181"}],
         "resumo": [["Produto", "Milho em grão"], ["Quantidade", "583,33 sacas de 60 kg"]],
         "clausulas": [["Objeto", "O vendedor vende e o comprador compra milho."], ["Preço", "R$ 66,00 por saca."]]}
    d.update(extra)
    return d


@pytest.fixture
def link(client, headers):
    resposta = client.post("/api/assinaturas", json={"neg": "neg_1", "doc": doc()}, headers=headers)
    assert resposta.status_code == 200, resposta.text
    return resposta.json()


def assinar(client, token, **campos):
    corpo = {"nome": "João da Silva", "cpf": "529.982.247-25", "aceite": True, "assinatura": PNG, **campos}
    return client.post("/api/publico/assinatura/" + token, json=corpo, headers={"User-Agent": "Celular de teste"})


def test_png_valido():
    assert png_valido(png())
    assert not png_valido(b"\x89PNG\r\n\x1a\n") and not png_valido(png()[:-4]) and not png_valido(png(5000, 40))
    estragado = bytearray(png())
    estragado[40] ^= 1
    assert not png_valido(bytes(estragado))


def test_documento_valido():
    assert documento_valido("52998224725") and documento_valido("11222333000181")
    assert not documento_valido("52998224724") and not documento_valido("11111111111") and not documento_valido("123")
    assert not documento_valido("11222333000182")


def test_link_assinado_guarda_prova_e_congela_o_texto(client, headers, link):
    assert link["status"] == "pendente" and len(link["token"]) >= 32
    bruto = json.dumps(doc(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert link["hash"] == hashlib.sha256(bruto.encode("utf-8")).hexdigest()
    publico = client.get("/api/publico/assinatura/" + link["token"]).json()
    assert publico["doc"]["ref"] == "ABC123" and "neg" not in publico and "assinatura" not in publico
    for errado in ({"cpf": "111.111.111-11"}, {"nome": "João"}, {"aceite": False}, {"assinatura": "data:image/png;base64,AAAA"},
                   {"assinatura": "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()},
                   {"assinatura": "data:image/svg+xml;base64,PHN2Zz4="}):
        assert assinar(client, link["token"], **errado).status_code == 422, errado
    feito = assinar(client, link["token"])
    assert feito.status_code == 200, feito.text
    corpo = feito.json()
    assert corpo["status"] == "assinado" and corpo["cpf"] == "52998224725" and corpo["aparelho"] == "Celular de teste"
    assert corpo["hash"] == link["hash"] and corpo["assinatura"] == PNG
    assert assinar(client, link["token"]).status_code == 409  # não assina duas vezes
    lista = client.get("/api/assinaturas?neg=neg_1", headers=headers).json()["assinaturas"]
    assert [a["status"] for a in lista] == ["assinado"] and lista[0]["nome"] == "João da Silva"


def test_novo_link_cancela_o_pendente_e_cancelar_funciona(client, headers, link):
    novo = client.post("/api/assinaturas", json={"neg": "neg_1", "doc": doc(ref="ABC124")}, headers=headers).json()
    assert client.get("/api/publico/assinatura/" + link["token"]).status_code == 404
    assert assinar(client, link["token"]).status_code == 404
    assert client.post("/api/assinaturas/%s/cancelar" % novo["token"], headers=headers).status_code == 200
    assert client.get("/api/publico/assinatura/" + novo["token"]).status_code == 404
    assert client.get("/api/assinaturas?neg=neg_1", headers=headers).json()["assinaturas"] == []


def test_criar_exige_conta_e_documento_no_formato(client, headers):
    assert client.post("/api/assinaturas", json={"neg": "neg_1", "doc": doc()}).status_code == 401
    dois_vendedores = [{"papel": "Vendedor", "nome": "A", "doc": ""}, {"papel": "Vendedor", "nome": "B", "doc": ""}]
    for errado in (doc(assina="Outro"), doc(partes=[]), doc(partes=dois_vendedores), doc(resumo=[]), doc(clausulas=[["Objeto"]]), doc(titulo=""),
                   doc(clausulas=[["x", "y" * 5000]]), "texto"):
        assert client.post("/api/assinaturas", json={"neg": "neg_1", "doc": errado}, headers=headers).status_code == 422, errado
    assert client.post("/api/assinaturas", json={"neg": "../x", "doc": doc()}, headers=headers).status_code == 422
    surrogate = json.dumps({"neg": "neg_1", "doc": doc(titulo="TITULO")}).replace("TITULO", "\\ud800")
    assert client.post("/api/assinaturas", content=surrogate, headers={**headers, "Content-Type": "application/json"}).status_code == 422


def test_outra_fazenda_nao_ve_nem_cancela(client, headers, link):
    outra = client.post("/api/auth/register", json={"nome": "Carlos", "login": "carlos", "senha": "senha-teste-789",
                                                    "fazenda": "Fazenda B", "chave": "chave-de-teste"}).json()
    h = {"Authorization": "Bearer " + outra["token"]}
    assert client.get("/api/assinaturas?neg=neg_1", headers=h).json()["assinaturas"] == []
    assert client.post("/api/assinaturas/%s/cancelar" % link["token"], headers=h).status_code == 404


def test_consulta_nao_cria_link(client, headers, member):
    me = client.get("/api/me", headers=headers).json()
    beto = next(m for m in me["membros"] if m["login"] == "beto")
    assert client.post("/api/farm/membros/%s/papel" % beto["id"], json={"papel": "consulta"}, headers=headers).status_code == 200
    h = {"Authorization": "Bearer " + member["token"]}
    assert client.post("/api/assinaturas", json={"neg": "neg_1", "doc": doc()}, headers=h).status_code == 403


def test_pagina_publica(client, static_root, link):
    (static_root / "assinar.html").write_text("<!doctype html><title>Assinar</title>", encoding="utf-8")
    resposta = client.get("/assinar/" + link["token"])
    assert resposta.status_code == 200 and "Assinar" in resposta.text
    assert resposta.headers["x-robots-tag"] == "noindex" and resposta.headers["referrer-policy"] == "no-referrer"
    assert client.get("/api/publico/assinatura/curto").status_code == 404
