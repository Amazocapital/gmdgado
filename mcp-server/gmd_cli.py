"""Linha de comando das ferramentas do confinamento: um pedido JSON na entrada, uma resposta JSON na saída.

Usada pelo plugin do Jarvis Comercial (WhatsApp), que já conferiu quem está pedindo. Só biblioteca padrão.

Entrada (stdin): {"ferramenta": "resumo", "args": {...}, "autor": "Mateus"}
Saída (stdout, uma linha): {"ok": true, "resultado": ...} ou {"ok": false, "mensagem": "..."}

`autor` é o nome de quem pediu: fica escrito na observação do que for criado, porque no aplicativo todos os
lançamentos do Jarvis aparecem com o mesmo usuário.
"""

import inspect
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gmd_core  # noqa: E402

FERRAMENTAS = {funcao.__name__[len("gmd_"):]: funcao for funcao in gmd_core.FERRAMENTAS}
LEITURA = ("guia", "resumo", "listar")  # todo o resto grava, e quem chama deve pedir confirmação antes


def _tipo(anotacao):
    if anotacao is inspect.Parameter.empty:
        return "texto"
    nomes = {"str": "texto", "int": "inteiro", "float": "número", "dict": "objeto", "list": "lista", "bool": "sim/não"}
    partes = [p.strip() for p in (getattr(anotacao, "__name__", None) or str(anotacao)).replace("typing.", "").split("|")]
    return " ou ".join(nomes.get(p, p) for p in partes if p != "None")


def catalogo():
    """As ferramentas, tiradas do próprio código: quem usa a linha de comando descobre o que há de novo sem ser atualizado."""
    lista = []
    for nome, funcao in FERRAMENTAS.items():
        campos = [{"nome": p.name, "tipo": _tipo(p.annotation), "obrigatorio": p.default is p.empty,
                   **({} if p.default is p.empty or p.default in ("", None) else {"padrao": p.default})}
                  for p in inspect.signature(funcao).parameters.values()]
        lista.append({"ferramenta": nome, "grava": nome not in LEITURA, "campos": campos,
                      "descricao": " ".join(inspect.getdoc(funcao).split()) if inspect.getdoc(funcao) else ""})
    return lista


def executar(pedido):
    if not isinstance(pedido, dict):
        return {"ok": False, "mensagem": "Pedido inválido."}
    nome, args, autor = pedido.get("ferramenta"), pedido.get("args") or {}, pedido.get("autor")
    if nome == "ferramentas":
        return {"ok": True, "resultado": catalogo()}
    funcao = FERRAMENTAS.get(nome) if isinstance(nome, str) else None
    if not funcao:
        return {"ok": False, "mensagem": "Ferramenta desconhecida. Use uma de: ferramentas, %s." % ", ".join(FERRAMENTAS)}
    if not isinstance(args, dict):
        return {"ok": False, "mensagem": "args precisa ser um objeto."}
    parametros = inspect.signature(funcao).parameters
    sobrando = sorted(set(args) - set(parametros))
    faltando = sorted(p.name for p in parametros.values() if p.default is p.empty and p.name not in args)
    if sobrando or faltando:
        return {"ok": False, "mensagem": "Campos de %s: %s.%s%s" % (
            nome, ", ".join(("%s (obrigatório)" if p.default is p.empty else "%s") % p.name for p in parametros.values()),
            " Faltou: %s." % ", ".join(faltando) if faltando else "",
            " Não existe: %s." % ", ".join(sobrando) if sobrando else "")}
    if "obs" in parametros and isinstance(autor, str) and autor.strip():
        marca = "[Lançado pelo Jarvis a pedido de %s]" % autor.strip()[:60]
        args = {**args, "obs": ("%s %s" % (args.get("obs") or "", marca)).strip()}
    try:
        resultado = funcao(**args)
    except (TypeError, ValueError, KeyError, AttributeError):  # tipo errado num campo (texto onde vai número etc.)
        return {"ok": False, "mensagem": "Algum campo veio com o tipo errado. Confira números, datas e textos."}
    if isinstance(resultado, dict) and resultado.get("status") == "erro":
        return {"ok": False, "mensagem": resultado.get("mensagem")}
    return {"ok": True, "resultado": resultado}


def main():
    try:
        pedido = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except ValueError:
        pedido = None
    sys.stdout.write(json.dumps(executar(pedido), ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
