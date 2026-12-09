"""MCP server do Controle de Confinamento (GMD): o sistema como ferramentas para IAs.

Qualquer cliente MCP (Claude Code, Codex, Grok, Cursor) conecta por stdio e consegue consultar o confinamento
e lançar negócios, cargas, tarefas de manejo e itens de estoque. Tudo passa pela mesma API de sincronização do
aplicativo (/api/sync), com um token próprio: os lançamentos aparecem no app de todos, assinados pelo usuário
do token (o ideal é um usuário só da IA, para ficar visível quem lançou).

Configuração por variável de ambiente:
  GMD_URL              base da API (padrão: produção)
  GMD_TOKEN_FILE       arquivo com o token (padrão: ~/.gmd-ia/token)
  GMD_TOKEN            token direto; prefira o arquivo
  GMD_SOMENTE_LEITURA  "1" desliga todas as gravações

O que este servidor NÃO faz, de propósito: apagar registros, pagamentos, mexer em usuários e senhas, e receber
gado (a chegada do gado cria lote, com baia e dieta: faça pelo aplicativo).

Rodar: `python gmd_mcp_server.py` (transporte stdio). Veja o README desta pasta.
"""

import datetime
import functools
import logging
import os
import re
import secrets
import time
from pathlib import Path

import httpx

try:  # pacote mcp 1.x
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:  # mcp 2.x: a mesma classe, com outro nome
    from mcp.server.mcpserver import MCPServer as FastMCP

URL = (os.environ.get("GMD_URL") or "https://ruralcafepainel.com.br/gmd/api/").rstrip("/") + "/"
TOKEN_FILE = Path(os.environ.get("GMD_TOKEN_FILE") or Path.home() / ".gmd-ia" / "token")
SOMENTE_LEITURA = os.environ.get("GMD_SOMENTE_LEITURA", "") == "1"
TIMEOUT = 30.0

COLECOES = ("baias", "insumos", "dietas", "lotes", "pesagens", "tratos", "leituras", "sanidade", "compras",
            "saidas", "despesas", "negocios", "cargas", "silos", "manejos")
EDITAVEIS = ("negocios", "cargas", "manejos", "insumos", "silos", "baias")
EMBALAGENS = {1000: "tonelada", 60: "saca de 60 kg", 40: "saco de 40 kg", 30: "saco de 30 kg", 25: "saco de 25 kg", 1: "kg"}
TIPOS_MANEJO = ("Pesagem", "Vacinação", "Vermifugação", "Apartação", "Troca de baia", "Recebimento de gado",
                "Embarque", "Limpeza de cocho e bebedouro", "Manutenção", "Outro")
ID_OK = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")

GUIA = """CONTROLE DE CONFINAMENTO (GMD): guia para IAs

Fluxo: NEGÓCIO (o que foi combinado) -> CARGA (cada caminhão) -> estoque ou lote.
- Compra de insumo: a carga com situação "chegou" cria a entrada de estoque (coleção compras, id cg_<carga>)
  pelo preço do negócio mais o frete. Antes disso o negócio aparece no app como "a receber".
- Compra de gado: vira lote só na chegada, e isso é feito no aplicativo (precisa de baia e dieta).
- Venda: fica registrada, não mexe no estoque.

Coleções e campos principais (datas AAAA-MM-DD, valores em reais, pesos em kg):
- negocios: tipo (Compra|Venda), obj (insumo|gado), status (aberto|encerrado|cancelado), data, parte, doc, tel,
  entrega, local, pag, obs. Insumo: i (id do item), qt, emb (kg por unidade: 1000, 60, 40, 30, 25, 1), pu (R$ por
  unidade). Gado: desc, cab, peso (kg médio estimado), preco (R$/@; na compra a @ é peso vivo / 30).
- cargas: neg (id do negócio), st (transito|chegou), data (chegada ou previsão), placa, mot, nf, q (kg, unidade
  do item ou cabeças), frete, obs.
- manejos: tipo, data (marcado para), lote ("" = geral), desc, resp, feito (data), obs.
- insumos: nome, cat (Alimento|Medicamento|Outro), un (kg|dose|frasco|litro|unidade), ms (% de matéria seca).
- lotes: nome, baia, entrada, cab, pesoEnt, precoCompra (R$/@), dieta, status (ativo|encerrado).
- compras: entradas de estoque (i, q, valor, data, forn). silos, baias, dietas, pesagens, tratos, sanidade,
  saidas, despesas: use gmd_listar para ver.

Regras:
- Não invente dado. O que for estimativa ou estiver pendente vai escrito em obs, dizendo de onde veio.
- Antes de criar, use gmd_resumo ou gmd_listar para não duplicar um negócio que já existe.
- Não há ferramenta para apagar: exclusão é feita por uma pessoa, no aplicativo.
- Preço e quantidade "mais ou menos" entram como estimativa; o peso real é lançado na carga."""

logging.getLogger("httpx").setLevel(logging.WARNING)  # o endereço de cada chamada não precisa ir para o log do cliente
mcp = FastMCP("gmd")


class Falha(Exception):
    pass


def _token():
    valor = os.environ.get("GMD_TOKEN", "").strip()
    if not valor and TOKEN_FILE.is_file():
        valor = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if not valor:
        raise Falha("Token não configurado. Crie um com `python -m server.manage criar-token LOGIN` no servidor "
                    "e grave em %s (ou defina GMD_TOKEN)." % TOKEN_FILE)
    return valor


def _api(caminho, corpo=None):
    try:
        with httpx.Client(timeout=TIMEOUT) as cliente:
            cabecalho = {"Authorization": "Bearer " + _token()}
            resposta = cliente.post(URL + caminho, json=corpo, headers=cabecalho) if corpo is not None \
                else cliente.get(URL + caminho, headers=cabecalho)
    except httpx.HTTPError as exc:
        raise Falha("O servidor do confinamento não respondeu (%s)." % type(exc).__name__)
    try:
        dados = resposta.json()
    except ValueError:
        dados = None
    if resposta.status_code != 200 or not isinstance(dados, dict):
        erro = dados.get("erro") if isinstance(dados, dict) else None
        raise Falha(erro or "Erro %s no servidor do confinamento." % resposta.status_code)
    return dados


def _estado(alteracoes=None):
    """Envia as alterações (se houver) e devolve tudo o que está no servidor: {coleção: {id: registro}}."""
    estado = {col: {} for col in COLECOES}
    estado["cfg"] = {}
    rev, papel, envio = 0, None, alteracoes or []
    for _ in range(400):
        pagina = _api("sync", {"since": rev, "changes": envio})
        envio = []
        for item in pagina.get("changes", []):
            col = item["col"]
            if col == "cfg":
                estado["cfg"] = item["data"] or {}
            elif col in estado:
                if item["data"] is None:
                    estado[col].pop(item["id"], None)
                else:
                    estado[col][item["id"]] = item["data"]
        rev, papel = pagina["rev"], pagina.get("papel", papel)
        if not pagina.get("more"):
            break
    for col, registro in ((a["col"], a) for a in (alteracoes or [])):  # o servidor não devolve o que este pedido enviou
        if registro["data"] is None:
            estado[col].pop(registro["id"], None)
        else:
            estado[col][registro["id"]] = registro["data"]
    estado["_papel"] = papel
    return estado


def _gravar(registros):
    """registros: lista de (coleção, id, dados). Tudo ou nada: o servidor valida o pedido inteiro."""
    if SOMENTE_LEITURA:
        raise Falha("Este servidor MCP está em modo somente leitura (GMD_SOMENTE_LEITURA=1).")
    agora = time.time_ns() // 1_000_000
    for col, rid, dados in registros:
        if col not in COLECOES or not ID_OK.fullmatch(rid) or not isinstance(dados, dict):
            raise Falha("Registro inválido para gravação.")
        dados["id"] = rid
    return _estado([{"col": col, "id": rid, "data": dados, "ts": agora} for col, rid, dados in registros])


def _uid(prefixo):
    return "%s_%s%s" % (prefixo, time.strftime("%Y%m%d%H%M%S"), secrets.token_hex(3))


def _hoje():
    return datetime.date.today().isoformat()


def _data(valor, campo, opcional=False, futura=True):
    valor = (valor or "").strip()
    if not valor:
        if opcional:
            return ""
        raise Falha("Informe %s no formato AAAA-MM-DD." % campo)
    try:
        datetime.date.fromisoformat(valor)
    except ValueError:
        raise Falha("%s inválida: use AAAA-MM-DD." % campo.capitalize())
    if not futura and valor > _hoje():
        raise Falha("%s não pode ser futura." % campo.capitalize())
    return valor


def _positivo(valor, campo, zero=False):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or valor != valor or valor in (float("inf"), float("-inf")) \
            or valor < 0 or (valor == 0 and not zero):
        raise Falha("%s precisa ser um número %s." % (campo, "maior ou igual a zero" if zero else "maior que zero"))
    return valor


def _texto(valor, campo, obrigatorio=False, maximo=2000):
    valor = (valor or "").strip()
    if obrigatorio and not valor:
        raise Falha("Informe %s." % campo)
    if len(valor) > maximo:
        raise Falha("%s pode ter no máximo %d caracteres." % (campo, maximo))
    return valor


def _achar_insumo(estado, item):
    item = (item or "").strip()
    if item in estado["insumos"]:
        return estado["insumos"][item]
    iguais = [i for i in estado["insumos"].values() if i.get("nome", "").casefold() == item.casefold()]
    if len(iguais) != 1:
        iguais = [i for i in estado["insumos"].values() if item and item.casefold() in i.get("nome", "").casefold()]
    if len(iguais) == 1:
        return iguais[0]
    nomes = ", ".join("%s (id %s)" % (i.get("nome"), i["id"]) for i in estado["insumos"].values())
    raise Falha("Item de estoque '%s' não encontrado ou ambíguo. Itens: %s. Crie com gmd_insumo_criar se faltar." % (item, nomes))


def _negocio_resumo(estado, g):
    cargas = [c for c in estado["cargas"].values() if c.get("neg") == g["id"]]
    gado = g.get("obj") == "gado"
    total = g.get("cab", 0) if gado else g.get("qt", 0) * (g.get("emb") or 1)
    recebido = sum(c.get("q", 0) for c in cargas if c.get("st") == "chegou")
    a_caminho = sum(c.get("q", 0) for c in cargas if c.get("st") != "chegou")
    if gado:
        valor = g.get("cab", 0) * g.get("peso", 0) / 30 * g.get("preco", 0) if g.get("tipo") == "Compra" else None
        item = g.get("desc") or "Gado"
    else:
        valor = g.get("qt", 0) * g.get("pu", 0)
        item = estado["insumos"].get(g.get("i"), {}).get("nome", g.get("i"))
    return {"id": g["id"], "operacao": g.get("tipo"), "item": item, "parte": g.get("parte"), "status": g.get("status"),
            "unidade": "cabeças" if gado else estado["insumos"].get(g.get("i"), {}).get("un", "kg"),
            "combinado": total, "recebido": recebido, "a_caminho": a_caminho, "saldo": max(0, total - recebido),
            "preco": "R$ %.2f/@" % g.get("preco", 0) if gado else "R$ %.2f por %s" % (g.get("pu", 0), EMBALAGENS.get(g.get("emb"), "unidade")),
            "valor_estimado": None if valor is None else round(valor, 2), "fechado_em": g.get("data"),
            "entrega_ate": g.get("entrega") or None, "obs": g.get("obs") or None, "cargas": len(cargas)}


def _entrada_da_carga(estado, carga):
    """A entrada de estoque que corresponde a uma carga de compra de insumo que chegou (mesma regra do aplicativo)."""
    negocio = estado["negocios"].get(carga.get("neg"))
    if not negocio or negocio.get("obj") != "insumo" or negocio.get("tipo") != "Compra" or carga.get("st") != "chegou":
        return None
    valor = carga["q"] / (negocio.get("emb") or 1) * negocio["pu"] + (carga.get("frete") or 0)
    return {"i": negocio["i"], "origem": "Compra", "q": carga["q"], "valor": valor, "data": carga["data"],
            "forn": negocio["parte"] + (" · placa " + carga["placa"] if carga.get("placa") else ""), "carga": carga["id"]}


def _seguro(funcao):
    @functools.wraps(funcao)
    def executar(*args, **kwargs):
        try:
            return funcao(*args, **kwargs)
        except Falha as exc:
            return {"status": "erro", "mensagem": str(exc)}
    return executar


@mcp.tool()
def gmd_guia() -> str:
    """Leia primeiro: como o sistema de confinamento funciona, quais são as coleções, os campos e as regras para lançar."""
    return GUIA


@mcp.tool()
@_seguro
def gmd_resumo() -> dict:
    """Panorama do confinamento: lotes ativos, negócios em aberto com saldo a receber, cargas a caminho,
    tarefas de manejo pendentes e itens de estoque cadastrados (com os ids para usar nas outras ferramentas)."""
    estado, eu = _estado(), _api("me")
    hoje = _hoje()
    negocios = [_negocio_resumo(estado, g) for g in estado["negocios"].values()]
    return {
        "confinamento": (eu.get("farm") or {}).get("nome"), "usuario": (eu.get("user") or {}).get("nome"),
        "papel": estado["_papel"], "somente_leitura": SOMENTE_LEITURA, "hoje": hoje,
        "lotes_ativos": [{"id": l["id"], "nome": l.get("nome"), "cabecas_entrada": l.get("cab"), "entrada": l.get("entrada"),
                          "peso_entrada_kg": l.get("pesoEnt"), "baia": estado["baias"].get(l.get("baia"), {}).get("nome")}
                         for l in estado["lotes"].values() if l.get("status") == "ativo"],
        "negocios_em_aberto": [n for n in negocios if n["status"] == "aberto"],
        "negocios_encerrados": sum(1 for n in negocios if n["status"] != "aberto"),
        "cargas_a_caminho": [{"id": c["id"], "negocio": c.get("neg"), "previsao": c.get("data"), "quantidade": c.get("q"),
                              "placa": c.get("placa") or None} for c in estado["cargas"].values() if c.get("st") != "chegou"],
        "manejos_pendentes": [{"id": m["id"], "tipo": m.get("tipo"), "data": m.get("data"), "atrasado": m.get("data", "") < hoje,
                               "descricao": m.get("desc") or None} for m in estado["manejos"].values() if not m.get("feito")],
        "itens_de_estoque": [{"id": i["id"], "nome": i.get("nome"), "unidade": i.get("un"), "categoria": i.get("cat")}
                             for i in estado["insumos"].values()],
        "baias": [{"id": b["id"], "nome": b.get("nome"), "capacidade": b.get("cap")} for b in estado["baias"].values()],
        "observacao": "Estoque atual, GMD e custos são calculados no aplicativo; aqui vêm os registros.",
    }


@mcp.tool()
@_seguro
def gmd_listar(colecao: str, busca: str = "", limite: int = 100) -> dict:
    """Registros de uma coleção (veja gmd_guia). `busca` filtra por texto em qualquer campo. Não inclui apagados."""
    if colecao not in COLECOES and colecao != "cfg":
        raise Falha("Coleção desconhecida. Use uma de: cfg, %s." % ", ".join(COLECOES))
    estado = _estado()
    if colecao == "cfg":
        return {"colecao": "cfg", "registros": [estado["cfg"]]}
    termo = (busca or "").casefold()
    registros = [r for r in estado[colecao].values() if not termo or termo in str(r).casefold()]
    registros.sort(key=lambda r: str(r.get("data") or r.get("entrada") or ""), reverse=True)
    return {"colecao": colecao, "total": len(registros), "registros": registros[:max(1, min(int(limite), 500))]}


@mcp.tool()
@_seguro
def gmd_insumo_criar(nome: str, categoria: str = "Alimento", unidade: str = "kg", materia_seca: float = 0) -> dict:
    """Cria um item de estoque. categoria: Alimento, Medicamento ou Outro. unidade: kg, dose, frasco, litro ou
    unidade. materia_seca em % é obrigatória para alimento em kg (ex.: milho em grão 88, silagem de milho 33)."""
    nome = _texto(nome, "o nome", True, 80)
    if categoria not in ("Alimento", "Medicamento", "Outro") or unidade not in ("kg", "dose", "frasco", "litro", "unidade"):
        raise Falha("Categoria ou unidade inválida.")
    _positivo(materia_seca, "A matéria seca", zero=True)
    if materia_seca > 100 or (categoria == "Alimento" and unidade == "kg" and not materia_seca):
        raise Falha("Informe a matéria seca do alimento, de 1 a 100%.")
    estado = _estado()
    if any(i.get("nome", "").casefold() == nome.casefold() for i in estado["insumos"].values()):
        raise Falha("Já existe um item com esse nome.")
    registro = {"nome": nome, "cat": categoria, "un": unidade, "ms": materia_seca}
    rid = _uid("ins")
    _gravar([("insumos", rid, registro)])
    return {"status": "ok", "registro": registro}


def _comum(operacao, parte, data, entrega, doc, tel, local, pagamento, obs):
    if operacao not in ("Compra", "Venda"):
        raise Falha("operacao deve ser Compra ou Venda.")
    data = _data(data or _hoje(), "a data do fechamento", futura=False)
    entrega = _data(entrega, "a data de entrega", opcional=True)
    if entrega and entrega < data:
        raise Falha("A entrega não pode ser antes do fechamento.")
    return {"tipo": operacao, "status": "aberto", "data": data, "parte": _texto(parte, "o vendedor ou comprador", True, 120),
            "doc": _texto(doc, "O documento", maximo=40), "tel": _texto(tel, "O telefone", maximo=40), "entrega": entrega,
            "local": _texto(local, "O local", maximo=200), "pag": _texto(pagamento, "O pagamento", maximo=300),
            "obs": _texto(obs, "A observação")}


@mcp.tool()
@_seguro
def gmd_negocio_insumo(operacao: str, item: str, parte: str, quantidade: float, kg_por_unidade: int, preco_por_unidade: float,
                       data: str = "", entrega: str = "", doc: str = "", tel: str = "", local: str = "",
                       pagamento: str = "", obs: str = "") -> dict:
    """Registra uma compra ou venda combinada de insumo (milho, proteinado, silagem, remédio), ainda sem carga.
    item: id ou nome do item de estoque. quantidade e preco_por_unidade usam a mesma unidade, definida por
    kg_por_unidade: 1000 (tonelada), 60 (saca), 40, 30, 25 (sacos) ou 1 (kg); para item que não é em kg, use 1.
    Ex.: 583.33 sacas de 60 kg a R$ 66 -> quantidade=583.33, kg_por_unidade=60, preco_por_unidade=66.
    data = fechamento (padrão hoje); entrega = prazo, opcional. Escreva em obs o que for estimativa."""
    registro = _comum(operacao, parte, data, entrega, doc, tel, local, pagamento, obs)
    estado = _estado()
    insumo = _achar_insumo(estado, item)
    emb = int(kg_por_unidade) if insumo.get("un") == "kg" else 1
    if emb not in EMBALAGENS:
        raise Falha("kg_por_unidade deve ser um de: %s." % ", ".join(str(k) for k in EMBALAGENS))
    registro.update(obj="insumo", i=insumo["id"], qt=_positivo(quantidade, "A quantidade"), emb=emb,
                    pu=_positivo(preco_por_unidade, "O preço"))
    rid = _uid("neg")
    estado = _gravar([("negocios", rid, registro)])
    return {"status": "ok", "negocio": _negocio_resumo(estado, registro)}


@mcp.tool()
@_seguro
def gmd_negocio_gado(operacao: str, categoria: str, parte: str, cabecas: int, peso_medio_kg: float, preco_arroba: float,
                     data: str = "", entrega: str = "", doc: str = "", tel: str = "", local: str = "",
                     pagamento: str = "", obs: str = "") -> dict:
    """Registra uma compra ou venda combinada de gado, ainda sem carga. categoria: novilha, boi magro, vaca etc.
    peso_medio_kg é o peso vivo estimado por cabeça (11 @ de boi magro = 330 kg, porque na compra a @ é peso / 30).
    O gado comprado só vira lote na chegada, pelo aplicativo. Escreva em obs o que for estimativa."""
    registro = _comum(operacao, parte, data, entrega, doc, tel, local, pagamento, obs)
    if isinstance(cabecas, bool) or not isinstance(cabecas, int) or cabecas < 1:
        raise Falha("cabecas precisa ser um inteiro a partir de 1.")
    registro.update(obj="gado", desc=_texto(categoria, "a categoria", True, 80), cab=cabecas,
                    peso=_positivo(peso_medio_kg, "O peso médio"), preco=_positivo(preco_arroba, "O preço"))
    rid = _uid("neg")
    estado = _gravar([("negocios", rid, registro)])
    return {"status": "ok", "negocio": _negocio_resumo(estado, registro)}


@mcp.tool()
@_seguro
def gmd_carga(negocio_id: str, situacao: str, data: str, quantidade: float, placa: str = "", motorista: str = "",
              nota_fiscal: str = "", frete: float = 0, obs: str = "") -> dict:
    """Registra um caminhão de um negócio. situacao: "transito" (a caminho; data = previsão) ou "chegou"
    (data = chegada, não pode ser futura). quantidade: peso líquido em kg (ou unidade do item; cabeças no gado).
    Compra de insumo que chegou entra no estoque pelo preço do negócio mais o frete pago à parte.
    Chegada de gado comprado não é aceita aqui: ela cria o lote, com baia e dieta, e deve ser feita no aplicativo."""
    if situacao not in ("transito", "chegou"):
        raise Falha('situacao deve ser "transito" ou "chegou".')
    estado = _estado()
    negocio = estado["negocios"].get(negocio_id)
    if not negocio:
        raise Falha("Negócio não encontrado. Veja os ids em gmd_resumo.")
    if negocio.get("status") != "aberto":
        raise Falha("Este negócio não está em aberto.")
    gado = negocio.get("obj") == "gado"
    if gado and negocio.get("tipo") == "Compra" and situacao == "chegou":
        raise Falha('A chegada de gado comprado cria um lote (baia, dieta, peso na chegada). Registre como "transito" '
                    "aqui e confirme a chegada no aplicativo.")
    _positivo(quantidade, "A quantidade")
    if gado and quantidade != int(quantidade):
        raise Falha("No gado a quantidade é em cabeças inteiras.")
    carga = {"neg": negocio_id, "st": situacao, "data": _data(data, "a data", futura=situacao != "chegou"),
             "placa": _texto(placa, "A placa", maximo=12).upper(), "mot": _texto(motorista, "O motorista", maximo=80),
             "nf": _texto(nota_fiscal, "A nota", maximo=60), "q": int(quantidade) if gado else quantidade,
             "obs": _texto(obs, "A observação")}
    if not gado and negocio.get("tipo") == "Compra":
        carga["frete"] = _positivo(frete, "O frete", zero=True)
    rid = _uid("carga")
    carga["id"] = rid
    registros = [("cargas", rid, carga)]
    entrada = _entrada_da_carga(estado, carga)
    if entrada:
        carga["compra"] = "cg_" + rid
        registros.append(("compras", "cg_" + rid, entrada))
    estado = _gravar(registros)
    return {"status": "ok", "carga": carga, "entrada_de_estoque": entrada, "negocio": _negocio_resumo(estado, negocio)}


@mcp.tool()
@_seguro
def gmd_manejo(tipo: str, data: str, descricao: str = "", lote_id: str = "", responsavel: str = "") -> dict:
    """Agenda uma tarefa de manejo (aparece no Resumo do app quando vence). tipo: Pesagem, Vacinação, Vermifugação,
    Apartação, Troca de baia, Recebimento de gado, Embarque, Limpeza de cocho e bebedouro, Manutenção ou Outro.
    data: para quando (pode ser futura). lote_id vazio = tarefa geral do confinamento."""
    if tipo not in TIPOS_MANEJO:
        raise Falha("tipo deve ser um de: %s." % ", ".join(TIPOS_MANEJO))
    estado = _estado()
    if lote_id and lote_id not in estado["lotes"]:
        raise Falha("Lote não encontrado. Veja os ids em gmd_resumo.")
    registro = {"tipo": tipo, "data": _data(data, "a data"), "lote": lote_id, "desc": _texto(descricao, "A descrição", maximo=300),
                "resp": _texto(responsavel, "O responsável", maximo=80)}
    _gravar([("manejos", _uid("manejo"), registro)])
    return {"status": "ok", "registro": registro}


@mcp.tool()
@_seguro
def gmd_editar(colecao: str, registro_id: str, campos: dict) -> dict:
    """Altera campos de um registro que já existe (os outros campos ficam como estão). Coleções aceitas:
    negocios, cargas, manejos, insumos, silos, baias. Use os nomes de campo de gmd_guia, por exemplo
    {"parte": "Fulano", "qt": 70} num negócio ou {"feito": "2026-12-10"} para concluir um manejo.
    Ao mudar preço de um negócio ou peso de uma carga, as entradas de estoque ligadas são recalculadas."""
    if colecao not in EDITAVEIS:
        raise Falha("Por aqui só dá para editar: %s." % ", ".join(EDITAVEIS))
    if not isinstance(campos, dict) or not campos:
        raise Falha("Informe em campos o que mudar.")
    travados = {"id", "obj", "i", "neg", "compra", "lote"} if colecao in ("negocios", "cargas") else {"id"}
    if travados & set(campos):
        raise Falha("Estes campos não podem ser alterados por aqui: %s." % ", ".join(sorted(travados & set(campos))))
    estado = _estado()
    atual = estado[colecao].get(registro_id)
    if not atual:
        raise Falha("Registro não encontrado.")
    novo = {**atual, **campos}
    for campo in ("data", "entrega", "feito", "abertura"):
        if campo in campos and campos[campo]:
            _data(str(campos[campo]), campo)
    for campo in ("qt", "pu", "cab", "peso", "preco", "q", "cap", "ms", "frete"):
        if campo in campos:
            _positivo(campos[campo], campo, zero=campo in ("frete", "cap", "ms"))
    if colecao == "negocios" and novo.get("status") not in ("aberto", "encerrado", "cancelado"):
        raise Falha("status deve ser aberto, encerrado ou cancelado.")
    if colecao == "cargas" and novo.get("st") not in ("transito", "chegou"):
        raise Falha('st deve ser "transito" ou "chegou".')
    registros = [(colecao, registro_id, novo)]
    estado[colecao][registro_id] = novo
    if colecao in ("negocios", "cargas"):
        afetadas = [novo] if colecao == "cargas" else [c for c in estado["cargas"].values() if c.get("neg") == registro_id]
        for carga in afetadas:
            negocio = estado["negocios"].get(carga.get("neg"), {})
            if negocio.get("obj") == "gado" and negocio.get("tipo") == "Compra" and carga.get("st") == "chegou" and not carga.get("lote"):
                raise Falha("A chegada de gado comprado é feita no aplicativo, porque cria o lote.")
            entrada, cid = _entrada_da_carga(estado, carga), "cg_" + carga["id"]
            if entrada:
                registros.append(("compras", cid, {**estado["compras"].get(cid, {}), **entrada}))
            elif cid in estado["compras"]:
                raise Falha("Esta mudança desfaz uma entrada de estoque já lançada. Faça pelo aplicativo.")
    _gravar(registros)
    return {"status": "ok", "registro": novo, "entradas_de_estoque_recalculadas": len(registros) - 1}


if __name__ == "__main__":
    mcp.run()
