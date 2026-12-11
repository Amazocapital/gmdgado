"""SQLite sem ORM: conexões locais à operação e migração idempotente."""

import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 1  # tabela nova sem mudar as antigas não sobe a versão: o servidor anterior continua abrindo o banco
DEFAULT_DB = Path(__file__).resolve().parent / "data" / "gmd.sqlite3"

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS farms (
        id TEXT PRIMARY KEY, nome TEXT NOT NULL, convite TEXT NOT NULL UNIQUE,
        rev INTEGER NOT NULL DEFAULT 0 CHECK (rev >= 0))""",
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, farm_id TEXT NOT NULL REFERENCES farms(id),
        nome TEXT NOT NULL, login TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
        papel TEXT NOT NULL CHECK (papel IN ('dono', 'membro', 'tratador', 'consulta')),
        ativo INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1)))""",
    "CREATE INDEX IF NOT EXISTS users_farm ON users(farm_id)",
    """CREATE TABLE IF NOT EXISTS tokens (
        token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
        criado_em INTEGER NOT NULL, ultimo_uso INTEGER NOT NULL, aparelho TEXT)""",
    "CREATE INDEX IF NOT EXISTS tokens_user ON tokens(user_id)",
    """CREATE TABLE IF NOT EXISTS login_failures (
        id INTEGER PRIMARY KEY, login TEXT NOT NULL, ip TEXT NOT NULL,
        criado_em INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS failures_login ON login_failures(login, criado_em)",
    "CREATE INDEX IF NOT EXISTS failures_ip ON login_failures(ip, criado_em)",
    "CREATE INDEX IF NOT EXISTS failures_time ON login_failures(criado_em)",
    """CREATE TABLE IF NOT EXISTS records (
        farm_id TEXT NOT NULL REFERENCES farms(id), col TEXT NOT NULL, id TEXT NOT NULL,
        data TEXT, ts INTEGER NOT NULL, deleted INTEGER NOT NULL CHECK (deleted IN (0, 1)),
        rev INTEGER NOT NULL, user_id TEXT NOT NULL REFERENCES users(id),
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (farm_id, col, id), UNIQUE (farm_id, rev),
        CHECK ((deleted = 1 AND data IS NULL) OR (deleted = 0 AND data IS NOT NULL)))""",
    # pré-contrato enviado por link para a outra parte assinar (server/assinaturas.py)
    """CREATE TABLE IF NOT EXISTS assinaturas (
        token TEXT PRIMARY KEY, farm_id TEXT NOT NULL REFERENCES farms(id), neg_id TEXT NOT NULL,
        doc TEXT NOT NULL, hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pendente', 'assinado', 'cancelado')),
        criado_por TEXT NOT NULL REFERENCES users(id), criado_em INTEGER NOT NULL,
        assinado_em INTEGER, nome TEXT, cpf TEXT, assinatura TEXT, ip TEXT, aparelho TEXT)""",
    "CREATE INDEX IF NOT EXISTS assinaturas_neg ON assinaturas(farm_id, neg_id)",
)


def now_ms():
    return time.time_ns() // 1_000_000


def db_path():
    return Path(os.environ.get("GMD_DB") or DEFAULT_DB).expanduser().resolve()


@contextmanager
def connect(path):
    conn = sqlite3.connect(str(path), timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
    finally:
        if conn.in_transaction:
            conn.rollback()
        conn.close()


@contextmanager
def transaction(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def init_db(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        with transaction(conn):
            conn.execute(SCHEMA[0])
            current = conn.execute("SELECT value FROM meta WHERE key = ?", ("schema_version",)).fetchone()
            if current and int(current["value"]) > SCHEMA_VERSION:
                raise RuntimeError("Banco criado por uma versão mais recente do servidor.")
            for statement in SCHEMA[1:]:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("schema_version", str(SCHEMA_VERSION)),
            )
