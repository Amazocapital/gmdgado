"""Assinatura simples do pré-contrato por link.

O aplicativo congela o texto do pré-contrato e cria um link. A outra parte abre o link sem conta, confere o texto,
informa nome e CPF/CNPJ, desenha a assinatura e aceita. O servidor guarda a prova: o texto congelado com o hash
SHA-256, a data e a hora, o IP, o aparelho e o desenho. É uma assinatura eletrônica simples (MP 2.200-2/2001,
art. 10, § 2º): vale entre as partes que aceitam o meio, sem certificado digital.
"""

import base64
import hashlib
import json
import re
import secrets
import zlib

from fastapi import Request

from .auth import authenticate, error, text_field
from .db import connect, now_ms, transaction

TOKEN = re.compile(r"[A-Za-z0-9_-]{32,64}\Z")
NEG_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")
MAX_DOC_BYTES = 32 * 1024
MAX_IMAGEM_BYTES = 300 * 1024
PNG = "data:image/png;base64,"


def _limpo(valor, campo, maximo):
    if not isinstance(valor, str) or len(valor) > maximo:
        error(422, "Pré-contrato inválido: %s." % campo)
    return valor.strip()


def validar_doc(doc):
    """Formato montado pelo aplicativo (contratoDoc). Só textos e listas curtas: a página pública não interpreta HTML."""
    if not isinstance(doc, dict):
        error(422, "Envie o pré-contrato.")
    try:
        bruto = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        tamanho = len(bruto.encode("utf-8"))
    except (TypeError, ValueError, UnicodeError):
        error(422, "Pré-contrato inválido.")
    if tamanho > MAX_DOC_BYTES:
        error(422, "Pré-contrato grande demais.")
    for campo in ("titulo", "ref", "emissao", "local", "assina", "emissor"):
        _limpo(doc.get(campo, ""), campo, 300)
    if not doc.get("titulo") or doc.get("assina") not in ("Vendedor", "Comprador"):
        error(422, "Pré-contrato inválido: título ou parte que assina.")
    partes = doc.get("partes")
    if not isinstance(partes, list) or len(partes) != 2:
        error(422, "Pré-contrato inválido: partes.")
    for p in partes:
        if not isinstance(p, dict) or p.get("papel") not in ("Vendedor", "Comprador"):
            error(422, "Pré-contrato inválido: partes.")
    if {p["papel"] for p in partes} != {"Vendedor", "Comprador"}:
        error(422, "Pré-contrato inválido: precisa de um vendedor e um comprador.")
    for p in partes:
        _limpo(p.get("nome", ""), "nome da parte", 200)
        _limpo(p.get("doc", ""), "documento da parte", 40)
    for lista, maximo in (("resumo", 12), ("clausulas", 20)):
        itens = doc.get(lista)
        if not isinstance(itens, list) or not itens or len(itens) > maximo:
            error(422, "Pré-contrato inválido: %s." % lista)
        for item in itens:
            if not isinstance(item, list) or len(item) != 2:
                error(422, "Pré-contrato inválido: %s." % lista)
            _limpo(item[0], lista, 120)
            _limpo(item[1], lista, 4000)
    return bruto


def png_valido(png):
    """PNG inteiro: assinatura, cabeçalho IHDR com tamanho razoável, blocos com CRC certo e fim IEND."""
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    pos, tipos = 8, []
    while pos + 12 <= len(png):
        tamanho = int.from_bytes(png[pos:pos + 4], "big")
        tipo, dados = png[pos + 4:pos + 8], png[pos + 8:pos + 8 + tamanho]
        if len(dados) != tamanho or pos + 12 + tamanho > len(png):
            return False
        if zlib.crc32(tipo + dados) != int.from_bytes(png[pos + 8 + tamanho:pos + 12 + tamanho], "big"):
            return False
        if not tipos:
            if tipo != b"IHDR" or tamanho != 13:
                return False
            largura, altura = int.from_bytes(dados[:4], "big"), int.from_bytes(dados[4:8], "big")
            if not (20 <= largura <= 2000 and 10 <= altura <= 2000):
                return False
        tipos.append(tipo)
        pos += 12 + tamanho
        if tipo == b"IEND":
            return pos == len(png) and b"IDAT" in tipos
    return False


def documento_valido(numero):
    """CPF (11 dígitos) ou CNPJ (14) com dígitos verificadores certos."""
    d = [int(c) for c in numero]
    if len(set(numero)) == 1:
        return False
    if len(d) == 11:
        for n in (9, 10):
            soma = sum(d[i] * (n + 1 - i) for i in range(n))
            if (soma * 10 % 11) % 10 != d[n]:
                return False
        return True
    if len(d) == 14:
        for n in (12, 13):
            pesos = list(range(n - 7, 1, -1)) + list(range(9, 1, -1))
            resto = sum(d[i] * pesos[i] for i in range(n)) % 11
            if (0 if resto < 2 else 11 - resto) != d[n]:
                return False
        return True
    return False


def _ip(request):
    ip = request.client.host if request.client else ""
    if ip in ("127.0.0.1", "::1", ""):  # atrás do nginx: o endereço real vem no cabeçalho
        encaminhado = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0]
        ip = encaminhado.strip()[:64] or ip
    return ip or "desconhecido"


def _publico(linha, completo):
    """Dados do link. completo inclui o desenho e a prova; a página pública só os vê depois de assinado."""
    dados = {"token": linha["token"], "neg": linha["neg_id"], "status": linha["status"],
             "criado_em": linha["criado_em"], "doc": json.loads(linha["doc"]), "hash": linha["hash"]}
    if linha["status"] == "assinado":
        dados.update(assinado_em=linha["assinado_em"], nome=linha["nome"], cpf=linha["cpf"])
        if completo:
            dados.update(assinatura=linha["assinatura"], ip=linha["ip"], aparelho=linha["aparelho"])
    return dados


def registrar(application, database_path):
    @application.post("/api/assinaturas")
    async def criar(request: Request):
        body = await _json(request)
        neg = body.get("neg")
        if not isinstance(neg, str) or not NEG_ID.fullmatch(neg):
            error(422, "Negócio inválido.")
        bruto = validar_doc(body.get("doc"))
        with connect(database_path) as conn, transaction(conn):
            user, _ = authenticate(request, conn)
            if user["papel"] not in ("dono", "membro"):
                error(403, "Seu acesso não permite enviar pré-contrato.")
            # um link pendente por negócio: o anterior deixa de valer
            conn.execute("UPDATE assinaturas SET status = 'cancelado' WHERE farm_id = ? AND neg_id = ? AND status = 'pendente'",
                         (user["farm_id"], neg))
            token = secrets.token_urlsafe(24)
            conn.execute("""INSERT INTO assinaturas(token, farm_id, neg_id, doc, hash, status, criado_por, criado_em)
                            VALUES (?, ?, ?, ?, ?, 'pendente', ?, ?)""",
                         (token, user["farm_id"], neg, bruto, hashlib.sha256(bruto.encode("utf-8")).hexdigest(),
                          user["id"], now_ms()))
            linha = conn.execute("SELECT * FROM assinaturas WHERE token = ?", (token,)).fetchone()
            return _publico(linha, True)

    @application.get("/api/assinaturas")
    def listar(request: Request, neg: str = ""):
        with connect(database_path) as conn, transaction(conn):
            user, _ = authenticate(request, conn)
            linhas = conn.execute("""SELECT * FROM assinaturas WHERE farm_id = ? AND (? = '' OR neg_id = ?)
                                     AND status <> 'cancelado' ORDER BY criado_em DESC LIMIT 200""",
                                  (user["farm_id"], neg, neg)).fetchall()
            return {"assinaturas": [_publico(l, True) for l in linhas]}

    @application.post("/api/assinaturas/{token}/cancelar")
    def cancelar(token: str, request: Request):
        with connect(database_path) as conn, transaction(conn):
            user, _ = authenticate(request, conn)
            if user["papel"] not in ("dono", "membro"):
                error(403, "Seu acesso não permite cancelar o link.")
            feito = conn.execute("""UPDATE assinaturas SET status = 'cancelado'
                                    WHERE token = ? AND farm_id = ? AND status = 'pendente'""", (token, user["farm_id"]))
            if not feito.rowcount:
                error(404, "Link pendente não encontrado.")
        return {"ok": True}

    def _linha(conn, token):
        if not TOKEN.fullmatch(token or ""):
            error(404, "Link não encontrado.")
        linha = conn.execute("SELECT * FROM assinaturas WHERE token = ?", (token,)).fetchone()
        if not linha or linha["status"] == "cancelado":
            error(404, "Este link não vale mais. Peça um novo a quem enviou.")
        return linha

    @application.get("/api/publico/assinatura/{token}")
    def ver(token: str):
        with connect(database_path) as conn, transaction(conn):
            linha = _linha(conn, token)
            dados = _publico(linha, linha["status"] == "assinado")
            dados.pop("neg", None)
            return dados

    @application.post("/api/publico/assinatura/{token}")
    async def assinar(token: str, request: Request):
        body = await _json(request)
        nome = text_field(body, "nome", 5, 120)
        if len(nome.split()) < 2:
            error(422, "Escreva o nome completo.")
        numero = re.sub(r"\D", "", body.get("cpf") if isinstance(body.get("cpf"), str) else "")
        if not documento_valido(numero):
            error(422, "CPF ou CNPJ inválido. Confira os números.")
        if body.get("aceite") is not True:
            error(422, "Marque que leu e concorda com o pré-contrato.")
        imagem = body.get("assinatura")
        if not isinstance(imagem, str) or not imagem.startswith(PNG) or len(imagem) > MAX_IMAGEM_BYTES * 4 // 3 + len(PNG):
            error(422, "Faça a assinatura no quadro.")
        try:
            png = base64.b64decode(imagem[len(PNG):], validate=True)
        except ValueError:
            error(422, "Faça a assinatura no quadro.")
        if len(png) > MAX_IMAGEM_BYTES or not png_valido(png):
            error(422, "Faça a assinatura no quadro.")
        aparelho = (request.headers.get("user-agent") or "")[:300]
        with connect(database_path) as conn, transaction(conn):
            linha = _linha(conn, token)
            if linha["status"] != "pendente":
                error(409, "Este pré-contrato já foi assinado.")
            conn.execute("""UPDATE assinaturas SET status = 'assinado', assinado_em = ?, nome = ?, cpf = ?, assinatura = ?,
                            ip = ?, aparelho = ? WHERE token = ?""",
                         (now_ms(), nome, numero, imagem, _ip(request), aparelho, token))
            dados = _publico(conn.execute("SELECT * FROM assinaturas WHERE token = ?", (token,)).fetchone(), True)
            dados.pop("neg", None)
            return dados


async def _json(request):
    from .app import json_body  # mesmo leitor de JSON da API (limites e constantes recusadas)
    return await json_body(request)
