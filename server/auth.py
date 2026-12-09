"""Senhas scrypt, sessões opacas e operações comuns ao CLI e à API."""

import hashlib
import hmac
import secrets
import sqlite3

from fastapi import HTTPException

from .db import now_ms

INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
SCRYPT_N = 32768
SCRYPT_R = 8
SCRYPT_P = 1
DUMMY_HASH = "scrypt$" + ("00" * 16) + "$" + ("00" * 32)


def error(status, message):
    raise HTTPException(status_code=status, detail=message)


def text_field(body, field, minimum=1, maximum=60, trim=True, status=422):
    value = body.get(field)
    if not isinstance(value, str):
        error(status, "O campo '%s' deve ser um texto." % field)
    if trim:
        value = value.strip()
    try:
        value.encode("utf-8")
    except UnicodeError:
        error(status, "O campo '%s' contém texto inválido." % field)
    if not minimum <= len(value) <= maximum:
        error(status, "O campo '%s' deve ter entre %d e %d caracteres." % (field, minimum, maximum))
    return value


def normalize_login(body):
    value = body.get("login")
    if not isinstance(value, str):
        error(422, "O campo 'login' deve ser um texto.")
    return text_field({"login": value.strip().lower()}, "login", 3, 60)


def password_field(body, field="senha"):
    # mínimo de 6 por decisão do dono (senhas numéricas curtas); o limite de tentativas de login compensa
    return text_field(body, field, 6, 2 * 1024 * 1024, trim=False)


def device_field(body):
    if body.get("aparelho") is None:
        return None
    return text_field(body, "aparelho", 0, 120)


def _derive(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N,
                          r=SCRYPT_R, p=SCRYPT_P, dklen=32, maxmem=64 * 1024 * 1024)


def hash_password(password):
    salt = secrets.token_bytes(16)
    return "scrypt$%s$%s" % (salt.hex(), _derive(password, salt).hex())


def verify_password(password, encoded):
    _, salt, expected = encoded.split("$")
    actual = _derive(password, bytes.fromhex(salt))
    return hmac.compare_digest(actual, bytes.fromhex(expected))


def unique_invite(conn):
    while True:
        code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(8))
        if not conn.execute("SELECT 1 FROM farms WHERE convite = ?", (code,)).fetchone():
            return code


def create_farm(conn, name):
    farm_id = secrets.token_hex(16)
    conn.execute("INSERT INTO farms(id, nome, convite) VALUES (?, ?, ?)",
                 (farm_id, name, unique_invite(conn)))
    return farm_id


def create_user(conn, farm_id, name, login, password_hash, role):
    user_id = secrets.token_hex(16)
    try:
        conn.execute("""INSERT INTO users(id, farm_id, nome, login, password_hash, papel)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (user_id, farm_id, name, login, password_hash, role))
    except sqlite3.IntegrityError:
        if conn.execute("SELECT 1 FROM users WHERE login = ?", (login,)).fetchone():
            error(409, "Este login já está em uso.")
        raise
    return user_id


def token_digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_token(conn, user_id, device=None):
    token = secrets.token_urlsafe(32)
    timestamp = now_ms()
    conn.execute("INSERT INTO tokens(token_hash, user_id, criado_em, ultimo_uso, aparelho) VALUES (?, ?, ?, ?, ?)",
                 (token_digest(token), user_id, timestamp, timestamp, device))
    return token


def public_user(user):
    return {key: user[key] for key in ("id", "nome", "login", "papel")}


def auth_response(conn, user_id, device):
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    farm = conn.execute("SELECT id, nome FROM farms WHERE id = ?", (user["farm_id"],)).fetchone()
    return {"token": issue_token(conn, user_id, device), "user": public_user(user), "farm": dict(farm)}


def authenticate(request, conn, owner=False):
    header = request.headers.get("authorization", "")
    parts = header.split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or len(parts[1]) > 512:
        error(401, "Sessão inválida. Entre novamente.")
    digest = token_digest(parts[1])
    user = conn.execute("""SELECT users.* FROM users JOIN tokens ON tokens.user_id = users.id
                           WHERE tokens.token_hash = ? AND users.ativo = 1""", (digest,)).fetchone()
    if not user:
        error(401, "Sessão inválida. Entre novamente.")
    if owner and user["papel"] != "dono":
        error(403, "Somente o dono da fazenda pode realizar esta ação.")
    conn.execute("UPDATE tokens SET ultimo_uso = ? WHERE token_hash = ?", (now_ms(), digest))
    return user, digest
