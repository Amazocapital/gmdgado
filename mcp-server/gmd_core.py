"""Ferramentas do Controle de Confinamento (GMD) para IAs: consultar e lançar negócios, cargas, manejo e itens.

Só usa a biblioteca padrão do Python. É a base do servidor MCP (`gmd_mcp_server.py`) e da linha de comando
(`gmd_cli.py`, usada pelo Jarvis no WhatsApp). Tudo passa pela mesma API de sincronização do aplicativo
(/api/sync), com um token próprio: os lançamentos aparecem no app de todos, assinados pelo usuário do token.

Configuração por variável de ambiente:
  GMD_URL              base da API (padrão: produção)
  GMD_TOKEN_FILE       arquivo com o token (padrão: ~/.gmd-ia/token)
  GMD_TOKEN            token direto; prefira o arquivo
  GMD_SOMENTE_LEITURA  "1" desliga todas as gravações

O que NÃO faz, de propósito: apagar registros, pagamentos, mexer em usuários e senhas, e receber gado (a chegada
do gado cria lote, com baia e dieta: é feita pelo aplicativo).
"""

import datetime
import functools
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path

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
  pelo preço do negócio mais o frete e a descarga. Antes disso o negócio aparece no app como "a receber".
  O que vale para o estoque e para o valor é o peso de descarga (q); o peso de saída (qNf) só mostra a quebra.
- Compra de gado: vira lote na chegada (gmd_chegada_gado, ou no aplicativo), com baia e dieta. Frete e descarga
  da carga entram no custo de compra do lote. Se pesaram cada animal, mande a lista: o peso médio sai dela.
- Venda: fica registrada, não mexe no estoque. Frete e carregamento ficam anotados no embarque.
- O negócio se encerra sozinho quando a carga que chega (ou sai, na venda) completa o combinado e não há outra
  a caminho. No insumo em kg, faltar até 3% conta como entregue, porque o combinado é estimativa. Para lançar
  mais uma carga num negócio encerrado, reabra-o antes (gmd_editar com status "aberto").

Coleções e campos principais (datas AAAA-MM-DD, valores em reais, pesos em kg):
- negocios: tipo (Compra|Venda), obj (insumo|gado), status (aberto|encerrado|cancelado), data, parte, doc, tel,
  entrega, local, pag, obs. Insumo: i (id do item), qt, emb (kg por unidade: 1000, 60, 40, 30, 25, 1), pu (R$ por
  unidade). Gado: desc, cab, peso (kg médio estimado), preco (R$/@; na compra a @ é peso vivo / 30).
- cargas: neg (id do negócio), st (transito|chegou), data (chegada ou previsão), placa, mot, nf, q (kg, unidade
  do item ou cabeças; no insumo em kg é o peso de descarga, ou o de saída enquanto não descarregou), qNf (peso de saída em kg,
  só insumo em kg), frete e descarga (R$ pagos à parte; descarga = custo da chapa, ou do carregamento na venda), peso (kg médio, só gado), obs.
- manejos: tipo, data (marcado para), lote ("" = geral), desc, resp, feito (data), obs.
- insumos: nome, cat (Alimento|Medicamento|Outro), un (kg|dose|frasco|litro|unidade), ms (% de matéria seca).
- lotes: nome, baia, entrada, cab, pesoEnt, precoCompra (R$/@), dieta, status (ativo|encerrado), pesosEnt (lista dos
  pesos de entrada um a um, em kg, quando pesaram cada animal; pesoEnt é a média dela).
- pesagens: lote, data, peso (kg médio), pesos (lista um a um, opcional; peso é a média dela).
- compras: entradas de estoque (i, q, valor, data, forn). silos, baias, dietas, pesagens, tratos, sanidade,
  saidas, despesas: use gmd_listar para ver.

Regras:
- Não invente dado. O que for estimativa ou estiver pendente vai escrito em obs, dizendo de onde veio.
- Antes de criar, use gmd_resumo ou gmd_listar para não duplicar um negócio que já existe.
- Não há ferramenta para apagar: exclusão é feita por uma pessoa, no aplicativo.
- Preço e quantidade "mais ou menos" entram como estimativa; o peso real é lançado na carga.
- Lista de pesos copiada de caderno: confira com quem pediu os números de leitura duvidosa antes de lançar."""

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
    if not URL.startswith(("https://", "http://")):
        raise Falha("GMD_URL precisa começar com https:// ou http://.")
    pedido = urllib.request.Request(
        URL + caminho, data=None if corpo is None else json.dumps(corpo).encode("utf-8"),
        headers={"Authorization": "Bearer " + _token(), "Content-Type": "application/json", "User-Agent": "gmd-ia"})
    try:
        with urllib.request.urlopen(pedido, timeout=TIMEOUT) as resposta:
            codigo, bruto = resposta.status, resposta.read()
    except urllib.error.HTTPError as exc:
        codigo, bruto = exc.code, exc.read()
    except (urllib.error.URLError, OSError) as exc:
        raise Falha("O servidor do confinamento não respondeu (%s)." % type(exc).__name__)
    try:
        dados = json.loads(bruto.decode("utf-8"))
    except ValueError:
        dados = None
    if codigo != 200 or not isinstance(dados, dict):
        erro = dados.get("erro") if isinstance(dados, dict) else None
        raise Falha(erro or "Erro %s no servidor do confinamento." % codigo)
    return dados


def _estado(alteracoes=None):
    """Envia as alterações (se houver) e devolve tudo o que está no servidor: {coleção: {id: registro}}."""
    estado = {col: {} for col in COLECOES}
    estado["cfg"] = {}
    rev, papel, envio = 0, None, alteracoes or []
    enviados = {(a["col"], a["id"]): a["data"] for a in envio}
    recusados = {}  # o servidor devolve o registro que venceu quando recusa uma alteração (relógio de outro aparelho adiantado)
    for _ in range(400):
        pagina = _api("sync", {"since": rev, "changes": envio})
        envio = []
        for item in pagina.get("changes", []):
            col = item["col"]
            if (col, item["id"]) in enviados and item["data"] != enviados[(col, item["id"])]:
                recusados[(col, item["id"])] = item.get("ts") or 0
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
    for (col, rid), dados in enviados.items():  # o servidor não devolve o que aceitou deste pedido
        if (col, rid) in recusados:
            continue
        if dados is None:
            estado[col].pop(rid, None)
        else:
            estado[col][rid] = dados
    estado["_papel"], estado["_recusados"] = papel, recusados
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
    estado = _estado([{"col": col, "id": rid, "data": dados, "ts": agora} for col, rid, dados in registros])
    if estado["_recusados"]:
        # Parte do pedido perdeu para um registro com hora mais nova. Reenvia tudo com hora acima da vencedora,
        # para o negócio, a carga e a entrada de estoque não ficarem um de cada versão.
        hora = max(estado["_recusados"].values()) + 1
        estado = _estado([{"col": col, "id": rid, "data": dados, "ts": hora} for col, rid, dados in registros])
        if estado["_recusados"]:
            raise Falha("O servidor recusou parte desta gravação por conflito com outra alteração. Confira no "
                        "aplicativo como ficou antes de tentar de novo.")
    return estado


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


# O que gmd_editar aceita, por coleção: campo -> regra. Campo fora daqui (id, obj, i, neg, compra, lote da carga,
# tipo do negócio) não muda por IA; texto vira HTML no aplicativo, por isso opção é lista fechada.
CAMPOS_EDITAVEIS = {
    "negocios": {"status": ("opcao", ("aberto", "encerrado", "cancelado")), "data": ("data", True), "entrega": ("data", False),
                 "parte": ("texto", 120, True), "doc": ("texto", 40), "tel": ("texto", 40), "local": ("texto", 200),
                 "pag": ("texto", 300), "obs": ("texto", 2000), "qt": ("numero", False), "emb": ("opcao", tuple(EMBALAGENS)),
                 "pu": ("numero", False), "desc": ("texto", 80, True), "cab": ("inteiro",), "peso": ("numero", False),
                 "preco": ("numero", False)},
    "cargas": {"st": ("opcao", ("transito", "chegou")), "data": ("data", True), "placa": ("texto", 12), "mot": ("texto", 80),
               "nf": ("texto", 60), "q": ("numero", False), "frete": ("numero", True), "descarga": ("numero", True),
               "qNf": ("numero", True), "obs": ("texto", 2000), "peso": ("numero", False)},
    "manejos": {"tipo": ("opcao", TIPOS_MANEJO), "data": ("data", True), "lote": ("lote",), "desc": ("texto", 300),
                "resp": ("texto", 80), "feito": ("data", False), "obs": ("texto", 2000)},
    "insumos": {"nome": ("texto", 80, True), "cat": ("opcao", ("Alimento", "Medicamento", "Outro")),
                "un": ("opcao", ("kg", "dose", "frasco", "litro", "unidade")), "ms": ("percentual",)},
    "silos": {"nome": ("texto", 80, True), "cap": ("numero", True), "abertura": ("data", False)},
    "baias": {"nome": ("texto", 80, True), "cap": ("numero", True)},
}


def _campo(regra, valor, campo, estado):
    tipo = regra[0]
    if tipo == "opcao":
        if isinstance(valor, bool) or valor not in regra[1]:
            raise Falha("%s deve ser um de: %s." % (campo, ", ".join(str(o) for o in regra[1])))
        return valor
    if tipo == "data":
        if not isinstance(valor, str):
            raise Falha("%s precisa ser uma data AAAA-MM-DD." % campo)
        return _data(valor, campo, opcional=not regra[1])
    if tipo == "texto":
        if not isinstance(valor, str):
            raise Falha("%s precisa ser um texto." % campo)
        return _texto(valor, campo, len(regra) > 2, regra[1])
    if tipo == "inteiro":
        if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
            raise Falha("%s precisa ser um inteiro a partir de 1." % campo)
        return valor
    if tipo == "lote":
        if valor != "" and (not isinstance(valor, str) or valor not in estado["lotes"]):
            raise Falha("Lote não encontrado. Veja os ids em gmd_resumo.")
        return valor
    _positivo(valor, campo, zero=tipo == "percentual" or regra[1])
    if tipo == "percentual" and valor > 100:
        raise Falha("%s vai até 100." % campo)
    return valor


PESO_MIN, PESO_MAX = 30, 1500
_NUMERO = re.compile(r"\d+(?:[.,]\d{1,2}(?!\d))?")


def _pesos(valor):
    """Lista de pesos um a um (kg), a mesma regra do aplicativo: aceita lista de números ou texto. Número abaixo de
    30 kg é marcação do caderno (o "01-" de "01-346") e fica de fora; vírgula com 1 ou 2 casas é decimal."""
    if valor in (None, "", []):
        return None
    if isinstance(valor, str):
        lista = [float(m.replace(",", ".")) for m in _NUMERO.findall(valor)]
        lista = [p for p in lista if p >= PESO_MIN]
    elif isinstance(valor, list):
        lista = []
        for p in valor:
            if isinstance(p, bool) or not isinstance(p, (int, float)) or p != p or not PESO_MIN <= p <= PESO_MAX:
                raise Falha("Cada peso da lista precisa ser um número de %d a %d kg (veio %r)." % (PESO_MIN, PESO_MAX, p))
            lista.append(p)
    else:
        raise Falha("pesos precisa ser uma lista de números ou um texto com os pesos.")
    if not lista:
        raise Falha("Não achei nenhum peso na lista.")
    if len(lista) > 2000:
        raise Falha("A lista passa de 2.000 pesos.")
    acima = [p for p in lista if p > PESO_MAX]
    if acima:
        raise Falha("O peso %g kg parece errado. Confira a lista." % acima[0])
    return [int(p) if p == int(p) else p for p in lista]


def _media(lista):
    return round(sum(lista) / len(lista), 1)


def _resumo_pesos(lista):
    media = _media(lista)
    return {"pesados": len(lista), "total_kg": round(sum(lista), 1), "media_kg": media, "media_arrobas": round(media / 30, 2),
            "menor_kg": min(lista), "maior_kg": max(lista),
            "uniformidade_pct": round(sum(1 for p in lista if abs(p - media) <= media * 0.1) / len(lista) * 100, 1)}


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


FOLGA_KG = 0.03  # insumo em kg: faltando até 3% do combinado depois de tudo chegar, o negócio conta como entregue (igual ao app)


def _saldo(estado, g, total, recebido):
    falta = max(0, total - recebido)
    em_kg = g.get("obj") != "gado" and estado["insumos"].get(g.get("i"), {}).get("un") == "kg"
    return 0 if recebido > 0 and em_kg and falta <= total * FOLGA_KG else falta


def _fechar_se_entregue(estado, negocio_id, registros):
    """Carga que chegou e completou o negócio: ele se encerra sozinho, se nada mais estiver a caminho (igual ao app).
    Acrescenta o negócio encerrado em registros e devolve True quando encerrou."""
    negocio = estado["negocios"].get(negocio_id)
    if not negocio or negocio.get("status") != "aberto":
        return False
    resumo = _negocio_resumo(estado, negocio)
    if resumo["saldo"] > 0 or resumo["a_caminho"] or not resumo["recebido"]:
        return False
    registros.append(("negocios", negocio_id, {**{k: v for k, v in negocio.items() if k != "reaberto"}, "status": "encerrado"}))
    return True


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
            "combinado": total, "recebido": recebido, "a_caminho": a_caminho, "saldo": _saldo(estado, g, total, recebido),
            "preco": "R$ %.2f/@" % g.get("preco", 0) if gado else "R$ %.2f por %s" % (g.get("pu", 0), EMBALAGENS.get(g.get("emb"), "unidade")),
            "valor_estimado": None if valor is None else round(valor, 2), "fechado_em": g.get("data"),
            "entrega_ate": g.get("entrega") or None, "obs": g.get("obs") or None, "cargas": len(cargas)}


def _entrada_da_carga(estado, carga):
    """A entrada de estoque que corresponde a uma carga de compra de insumo que chegou (mesma regra do aplicativo)."""
    negocio = estado["negocios"].get(carga.get("neg"))
    if not negocio or negocio.get("obj") != "insumo" or negocio.get("tipo") != "Compra" or carga.get("st") != "chegou":
        return None
    valor = carga["q"] / (negocio.get("emb") or 1) * negocio["pu"] + (carga.get("frete") or 0) + (carga.get("descarga") or 0)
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


def gmd_guia() -> str:
    """Leia primeiro: como o sistema de confinamento funciona, quais são as coleções, os campos e as regras para lançar."""
    return GUIA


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
                          "peso_entrada_kg": l.get("pesoEnt"), "pesados_na_entrada": len(l.get("pesosEnt") or []) or None,
                          "baia": estado["baias"].get(l.get("baia"), {}).get("nome")}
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


@_seguro
def gmd_carga(negocio_id: str, situacao: str, data: str, quantidade: float, placa: str = "", motorista: str = "",
              nota_fiscal: str = "", frete: float = 0, obs: str = "", descarga: float = 0, peso_saida: float = 0) -> dict:
    """Registra um caminhão de um negócio. situacao: "transito" (a caminho; data = previsão) ou "chegou"
    (data = chegada, não pode ser futura). quantidade: peso líquido em kg (ou unidade do item; cabeças no gado);
    no insumo em kg é o peso de DESCARGA (o que deu na chegada), e é ele que vale para o estoque e para o valor;
    se ainda não descarregou ou não pesou, repita o peso de saída. peso_saida: peso na origem em kg (só insumo
    em kg), para o app mostrar a quebra. frete e descarga: R$ pagos à parte, aceitos em qualquer carga (descarga
    aqui é o custo da chapa, não um peso; na venda, o custo do carregamento).
    Compra de insumo que chegou entra no estoque pelo preço do negócio mais frete e descarga.
    Chegada de gado comprado não é aceita aqui: ela cria o lote, com baia e dieta; use gmd_chegada_gado."""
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
        raise Falha('A chegada de gado comprado cria um lote (baia, dieta, peso na chegada): use gmd_chegada_gado.')
    _positivo(quantidade, "A quantidade")
    if gado and quantidade != int(quantidade):
        raise Falha("No gado a quantidade é em cabeças inteiras.")
    carga = {"neg": negocio_id, "st": situacao, "data": _data(data, "a data", futura=situacao != "chegou"),
             "placa": _texto(placa, "A placa", maximo=12).upper(), "mot": _texto(motorista, "O motorista", maximo=80),
             "nf": _texto(nota_fiscal, "A nota", maximo=60), "q": int(quantidade) if gado else quantidade,
             "obs": _texto(obs, "A observação")}
    carga["frete"] = _positivo(frete, "O frete", zero=True)
    carga["descarga"] = _positivo(descarga, "A descarga", zero=True)
    if _positivo(peso_saida, "O peso de saída", zero=True):
        if gado or estado["insumos"].get(negocio.get("i"), {}).get("un") != "kg":
            raise Falha("peso_saida só vale em negócio de insumo medido em kg.")
        carga["qNf"] = peso_saida
    rid = _uid("carga")
    carga["id"] = rid
    registros = [("cargas", rid, carga)]
    entrada = _entrada_da_carga(estado, carga)
    if entrada:
        carga["compra"] = "cg_" + rid
        registros.append(("compras", "cg_" + rid, entrada))
    estado["cargas"][rid] = carga
    encerrou = situacao == "chegou" and _fechar_se_entregue(estado, negocio_id, registros)
    estado = _gravar(registros)
    return {"status": "ok", "carga": carga, "entrada_de_estoque": entrada, "negocio_encerrado": encerrou,
            "negocio": _negocio_resumo(estado, estado["negocios"].get(negocio_id, negocio))}


@_seguro
def gmd_chegada_gado(negocio_id: str, data: str, baia_id: str, dieta_id: str, cabecas: int = 0, peso_medio_kg: float = 0,
                     pesos: list | str | None = None, nome_lote: str = "", carga_id: str = "", placa: str = "",
                     motorista: str = "", nota_fiscal: str = "", frete: float = 0, descarga: float = 0, obs: str = "") -> dict:
    """Chegada de gado comprado: cria o lote (com a baia e a dieta inicial) e registra a carga como chegada, igual
    ao aplicativo. O preço do lote é o do negócio. pesos: lista dos pesos um a um em kg (ou o texto copiado do
    caderno); com ela o peso médio é a média da lista e cabecas, se vazio, é o tamanho dela. Sem lista, informe
    peso_medio_kg e cabecas. carga_id: a carga "transito" que chegou, se ela foi lançada antes; vazio cria a carga.
    baia_id e dieta_id: veja gmd_listar baias / dietas. frete e descarga (R$) entram no custo de compra do lote."""
    estado = _estado()
    negocio = estado["negocios"].get(negocio_id)
    if not negocio:
        raise Falha("Negócio não encontrado. Veja os ids em gmd_resumo.")
    if negocio.get("obj") != "gado" or negocio.get("tipo") != "Compra":
        raise Falha("Chegada de gado só vale para negócio de compra de gado.")
    if negocio.get("status") != "aberto":
        raise Falha("Este negócio não está em aberto.")
    if baia_id not in estado["baias"]:
        raise Falha("Baia não encontrada. Ids: %s." % ", ".join("%s (%s)" % (b["id"], b.get("nome")) for b in estado["baias"].values()))
    if dieta_id not in estado["dietas"]:
        raise Falha("Dieta não encontrada. Ids: %s." % ", ".join("%s (%s)" % (d["id"], d.get("nome")) for d in estado["dietas"].values()))
    lista = _pesos(pesos)
    if isinstance(cabecas, bool) or not isinstance(cabecas, int) or cabecas < 0:
        raise Falha("cabecas precisa ser um número inteiro de cabeças.")
    cab = cabecas or (len(lista) if lista else 0)
    if cab < 1:
        raise Falha("Informe as cabeças que chegaram (ou a lista de pesos).")
    if lista:
        if len(lista) > cab:
            raise Falha("A lista tem %d pesos, mas são %d cabeças. Confira." % (len(lista), cab))
        peso = _media(lista)
    else:
        peso = _positivo(peso_medio_kg, "O peso médio")
    if carga_id:
        carga = estado["cargas"].get(carga_id)
        if not carga or carga.get("neg") != negocio_id:
            raise Falha("Carga não encontrada neste negócio.")
        if carga.get("st") == "chegou" or carga.get("lote"):
            raise Falha("Esta carga já chegou.")
        carga = dict(carga)
    else:
        carga = {"neg": negocio_id, "id": _uid("carga")}
    lote_id = "lt_" + carga["id"]
    if lote_id in estado["lotes"]:
        raise Falha("Esta carga já virou lote.")
    entrada = _data(data, "a data da chegada", futura=False)
    nome = _texto(nome_lote, "O nome do lote", maximo=40) or ("%s %s" % (negocio.get("desc") or "Lote", negocio.get("parte", "")))[:40]
    carga.update({"st": "chegou", "data": entrada, "q": cab, "peso": peso, "lote": lote_id,
                  "frete": _positivo(frete, "O frete", zero=True), "descarga": _positivo(descarga, "A descarga", zero=True)})
    for campo, valor, maximo in (("placa", placa, 12), ("mot", motorista, 80), ("nf", nota_fiscal, 60)):
        if valor:
            carga[campo] = _texto(valor, "O campo " + campo, maximo=maximo).upper() if campo == "placa" else _texto(valor, "O campo " + campo, maximo=maximo)
        carga.setdefault(campo, "")
    if obs:
        carga["obs"] = (("%s %s" % (carga.get("obs") or "", _texto(obs, "A observação"))).strip())[:2000]
    carga.setdefault("obs", "")
    lote = {"id": lote_id, "status": "ativo", "nome": nome, "baia": baia_id, "entrada": entrada, "cab": cab, "pesoEnt": peso,
            "precoCompra": negocio.get("preco"), "dieta": dieta_id, "carga": carga["id"]}
    if lista:
        lote["pesosEnt"] = lista
    registros = [("cargas", carga["id"], carga), ("lotes", lote_id, lote)]
    estado["cargas"][carga["id"]] = carga
    encerrou = _fechar_se_entregue(estado, negocio_id, registros)
    estado = _gravar(registros)
    valor = cab * peso / 30 * (negocio.get("preco") or 0)
    return {"status": "ok", "lote": {k: v for k, v in lote.items() if k != "pesosEnt"}, "carga": carga,
            "pesos": _resumo_pesos(lista) if lista else None, "valor_da_compra": round(valor, 2),
            "frete_e_descarga": carga["frete"] + carga["descarga"], "negocio_encerrado": encerrou,
            "negocio": _negocio_resumo(estado, estado["negocios"].get(negocio_id, negocio))}


@_seguro
def gmd_pesagem(lote_id: str, data: str, peso_medio_kg: float = 0, pesos: list | str | None = None) -> dict:
    """Pesagem de um lote ativo. pesos: lista dos pesos um a um em kg (ou o texto copiado do caderno); com ela o
    peso médio é a média da lista. Sem lista, informe peso_medio_kg. A data vem depois da entrada e não é futura."""
    estado = _estado()
    lote = estado["lotes"].get(lote_id)
    if not lote or lote.get("status") != "ativo":
        raise Falha("Lote ativo não encontrado. Veja os ids em gmd_resumo.")
    dia = _data(data, "a data", futura=False)
    if dia <= lote.get("entrada", ""):
        raise Falha("A pesagem precisa ser depois da entrada do lote (%s)." % lote.get("entrada"))
    lista = _pesos(pesos)
    if lista and len(lista) > (lote.get("cab") or 0):
        raise Falha("A lista tem %d pesos, mas o lote entrou com %d cabeças." % (len(lista), lote.get("cab") or 0))
    registro = {"lote": lote_id, "data": dia, "peso": _media(lista) if lista else _positivo(peso_medio_kg, "O peso médio")}
    if lista:
        registro["pesos"] = lista
    rid = _uid("pesagem")
    _gravar([("pesagens", rid, registro)])
    return {"status": "ok", "registro": {"id": rid, "lote": lote_id, "data": dia, "peso": registro["peso"]},
            "pesos": _resumo_pesos(lista) if lista else None}


@_seguro
def gmd_manejo(tipo: str, data: str, descricao: str = "", lote_id: str = "", responsavel: str = "", obs: str = "") -> dict:
    """Agenda uma tarefa de manejo (aparece no Resumo do app quando vence). tipo: Pesagem, Vacinação, Vermifugação,
    Apartação, Troca de baia, Recebimento de gado, Embarque, Limpeza de cocho e bebedouro, Manutenção ou Outro.
    data: para quando (pode ser futura). lote_id vazio = tarefa geral do confinamento."""
    if tipo not in TIPOS_MANEJO:
        raise Falha("tipo deve ser um de: %s." % ", ".join(TIPOS_MANEJO))
    estado = _estado()
    if lote_id and lote_id not in estado["lotes"]:
        raise Falha("Lote não encontrado. Veja os ids em gmd_resumo.")
    registro = {"tipo": tipo, "data": _data(data, "a data"), "lote": lote_id, "desc": _texto(descricao, "A descrição", maximo=300),
                "resp": _texto(responsavel, "O responsável", maximo=80), "obs": _texto(obs, "A observação")}
    _gravar([("manejos", _uid("manejo"), registro)])
    return {"status": "ok", "registro": registro}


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
    estado = _estado()
    atual = estado[colecao].get(registro_id)
    if not atual:
        raise Falha("Registro não encontrado.")
    regras = dict(CAMPOS_EDITAVEIS[colecao])
    negocio = atual if colecao == "negocios" else estado["negocios"].get(atual.get("neg"), {}) if colecao == "cargas" else {}
    gado = negocio.get("obj") == "gado"
    fora = ()  # campos que são do outro tipo de negócio
    if colecao == "negocios":
        fora = ("qt", "emb", "pu") if gado else ("desc", "cab", "peso", "preco")
    elif colecao == "cargas":
        nota_ok = estado["insumos"].get(negocio.get("i"), {}).get("un") == "kg"
        fora = ("qNf",) if gado else ("peso",) if nota_ok else ("peso", "qNf")
        if gado and negocio.get("tipo") == "Venda":
            regras["peso"] = ("numero", True)  # peso do embarque é opcional: zero limpa o que foi lançado por engano
    for campo in fora:
        del regras[campo]
    if set(campos) - set(regras):
        raise Falha("Neste registro só dá para alterar: %s. Não vale: %s." % (", ".join(regras), ", ".join(sorted(set(campos) - set(regras)))))
    novo = {**atual, **{campo: _campo(regras[campo], valor, campo, estado) for campo, valor in campos.items()}}
    if colecao == "negocios":
        if novo.get("status") == "aberto" and atual.get("status") != "aberto":
            novo["reaberto"] = 1  # reaberto à mão: o app não o fecha de novo ao sincronizar, só quando outra carga chegar
        if novo.get("entrega") and novo["entrega"] < novo["data"]:
            raise Falha("A entrega não pode ser antes do fechamento.")
        if not gado and novo.get("emb") != 1 and estado["insumos"].get(novo.get("i"), {}).get("un") != "kg":
            raise Falha("Para item que não é em kg, emb é sempre 1.")
    if colecao == "cargas":
        if novo.get("st") == "chegou" and novo.get("data", "") > _hoje():
            raise Falha("A data de chegada não pode ser futura.")
        if gado and novo.get("q") != int(novo.get("q") or 0):
            raise Falha("No gado a quantidade é em cabeças inteiras.")
    if colecao == "insumos" and novo.get("cat") == "Alimento" and novo.get("un") == "kg" and not novo.get("ms"):
        raise Falha("Informe a matéria seca do alimento, de 1 a 100%.")
    registros = [(colecao, registro_id, novo)]
    estado[colecao][registro_id] = novo
    if colecao in ("negocios", "cargas"):
        afetadas = [novo] if colecao == "cargas" else [c for c in estado["cargas"].values() if c.get("neg") == registro_id]
        for carga in afetadas:
            negocio = estado["negocios"].get(carga.get("neg"), {})
            if negocio.get("obj") == "gado" and negocio.get("tipo") == "Compra" and carga.get("st") == "chegou" and not carga.get("lote"):
                raise Falha("A chegada de gado comprado cria o lote: use gmd_chegada_gado.")
            entrada, cid = _entrada_da_carga(estado, carga), "cg_" + carga["id"]
            if entrada:
                registros.append(("compras", cid, {**estado["compras"].get(cid, {}), **entrada}))
            elif cid in estado["compras"]:
                raise Falha("Esta mudança desfaz uma entrada de estoque já lançada. Faça pelo aplicativo.")
    recalculadas = len(registros) - 1
    encerrou = colecao == "cargas" and atual.get("st") != "chegou" and novo.get("st") == "chegou" \
        and _fechar_se_entregue(estado, novo.get("neg"), registros)
    _gravar(registros)
    return {"status": "ok", "registro": novo, "entradas_de_estoque_recalculadas": recalculadas, "negocio_encerrado": encerrou}


FERRAMENTAS = (gmd_guia, gmd_resumo, gmd_listar, gmd_insumo_criar, gmd_negocio_insumo, gmd_negocio_gado, gmd_carga,
               gmd_chegada_gado, gmd_pesagem, gmd_manejo, gmd_editar)
