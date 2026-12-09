"""Validação e sincronização por registro com LWW e revisões por fazenda."""

import json
import re

from .auth import error
from .db import now_ms

COLLECTIONS = ("cfg", "baias", "insumos", "dietas", "lotes", "pesagens", "tratos",
               "leituras", "sanidade", "compras", "saidas", "despesas",
               "negocios", "cargas", "silos", "manejos")
ID_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")
MAX_DATA_BYTES = 16 * 1024
PAGE_SIZE = 3000
MAX_INTEGER = 2**63 - 1
# Papéis: dono e membro gravam tudo; tratador só o manejo do dia; consulta só lê.
ROLES = ("dono", "membro", "tratador", "consulta")
ASSIGNABLE_ROLES = ("membro", "tratador", "consulta")
TRATADOR_COLLECTIONS = frozenset(("pesagens", "tratos", "leituras", "sanidade", "manejos"))


def check_role(role, changes):
    """Recusa o request inteiro (403) se o papel não puder gravar alguma das alterações."""
    if not changes or role in ("dono", "membro"):
        return
    if role == "tratador" and all(change[0] in TRATADOR_COLLECTIONS for change in changes):
        return
    if role == "consulta":
        error(403, "Seu acesso é só de consulta e não permite lançar ou alterar dados.")
    error(403, "Seu acesso de tratador permite lançar apenas trato, leitura de cocho, pesagem, sanidade e manejo.")


def validate_sync(body):
    since = body.get("since")
    if type(since) is not int or not 0 <= since <= MAX_INTEGER:
        error(400, "O campo 'since' deve ser um inteiro não negativo válido.")
    changes = body.get("changes")
    if not isinstance(changes, list) or len(changes) > 2000:
        error(400, "O campo 'changes' deve ser uma lista com no máximo 2000 alterações.")
    validated = []
    for item in changes:
        if not isinstance(item, dict):
            error(400, "Cada alteração deve ser um objeto JSON.")
        col, record_id, timestamp = item.get("col"), item.get("id"), item.get("ts")
        if not isinstance(col, str) or col not in COLLECTIONS:
            error(400, "Coleção inválida na sincronização.")
        if not isinstance(record_id, str) or not ID_PATTERN.fullmatch(record_id):
            error(400, "Identificador inválido na sincronização.")
        if col == "cfg" and record_id != "cfg":
            error(400, "A coleção 'cfg' aceita somente o identificador 'cfg'.")
        if type(timestamp) is not int or not -(2**63) <= timestamp <= MAX_INTEGER:
            error(400, "O campo 'ts' deve ser um inteiro válido em milissegundos.")
        if "data" not in item or (item["data"] is not None and not isinstance(item["data"], dict)):
            error(400, "O campo 'data' deve ser um objeto JSON ou null.")
        data = None
        if item["data"] is not None:
            try:
                data = json.dumps(item["data"], ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":"), allow_nan=False)
                size = len(data.encode("utf-8"))
            except (ValueError, TypeError, RecursionError, UnicodeError):
                error(400, "Conteúdo JSON inválido na sincronização.")
            if size > MAX_DATA_BYTES:
                error(400, "Cada registro pode ter no máximo 16 KB de dados.")
        validated.append((col, record_id, data, timestamp))
    return since, validated


def wire_record(row):
    return {"col": row["col"], "id": row["id"],
            "data": None if row["deleted"] else json.loads(row["data"]),
            "ts": row["ts"], "rev": row["rev"], "by": row["by"]}


def synchronize(conn, user, since, changes):
    """O chamador deve manter BEGIN IMMEDIATE inclusive durante a leitura da página."""
    farm_id = user["farm_id"]
    revision = conn.execute("SELECT rev FROM farms WHERE id = ?", (farm_id,)).fetchone()["rev"]
    timestamp = now_ms()
    accepted = set()
    rejected = set()
    for col, record_id, data, client_ts in changes:
        client_ts = min(client_ts, timestamp + 5 * 60 * 1000)
        old = conn.execute("SELECT ts, data, deleted FROM records WHERE farm_id = ? AND col = ? AND id = ?",
                           (farm_id, col, record_id)).fetchone()
        key = (col, record_id)
        deleted = int(data is None)
        if old and client_ts < old["ts"]:
            rejected.add(key)
            continue
        if old and client_ts == old["ts"] and data == old["data"] and deleted == old["deleted"]:
            continue
        revision += 1
        conn.execute("""INSERT INTO records(farm_id, col, id, data, ts, deleted, rev, user_id, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(farm_id, col, id) DO UPDATE SET
                        data = excluded.data, ts = excluded.ts, deleted = excluded.deleted,
                        rev = excluded.rev, user_id = excluded.user_id, updated_at = excluded.updated_at""",
                     (farm_id, col, record_id, data, client_ts, deleted, revision, user["id"], timestamp))
        accepted.add(key)
    conn.execute("UPDATE farms SET rev = ? WHERE id = ?", (revision, farm_id))

    # No máximo 2000 aceitas podem ser puladas; não há IN com milhares de parâmetros.
    rows = conn.execute("""SELECT r.*, u.nome AS by FROM records r JOIN users u ON u.id = r.user_id
                           WHERE r.farm_id = ? AND r.rev > ? ORDER BY r.rev LIMIT ?""",
                        (farm_id, since, PAGE_SIZE + 1 + len(accepted)))
    page = []
    for row in rows:
        if (row["col"], row["id"]) not in accepted:
            page.append(wire_record(row))
            if len(page) > PAGE_SIZE:
                break
    more = len(page) > PAGE_SIZE
    page = page[:PAGE_SIZE]
    cursor = page[-1]["rev"] if more else revision
    seen = {(item["col"], item["id"]) for item in page}
    winners = []
    for col, record_id in rejected - seen:
        winner = conn.execute("""SELECT r.*, u.nome AS by FROM records r JOIN users u ON u.id = r.user_id
                                 WHERE r.farm_id = ? AND r.col = ? AND r.id = ?""",
                              (farm_id, col, record_id)).fetchone()
        winners.append(wire_record(winner))
    winners.sort(key=lambda item: item["rev"])
    return {"rev": cursor, "changes": page + winners, "more": more}
