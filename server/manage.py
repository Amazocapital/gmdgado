"""Administração local: python -m server.manage --help."""

import argparse
import getpass
import sqlite3
import time
from pathlib import Path

from fastapi import HTTPException

from .auth import (create_farm, create_user, hash_password, issue_token, normalize_login, password_field,
                   text_field)
from .db import connect, db_path, init_db, transaction
from .sync import ROLES


def read_password(value=None):
    if value is None:
        value = getpass.getpass("Senha (mínimo 6 caracteres): ")
        confirmation = getpass.getpass("Repita a senha: ")
        if value != confirmation:
            raise ValueError("As senhas não conferem.")
    return password_field({"senha": value})


def backup_database(source, destination):
    source, destination = Path(source).resolve(), Path(destination).expanduser().resolve()
    if not source.is_file():
        raise ValueError("Banco de origem não encontrado.")
    if destination in (source, Path(str(source) + "-wal"), Path(str(source) + "-shm")):
        raise ValueError("O destino do backup não pode ser o banco em uso ou seus arquivos auxiliares.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # 'x' evita sobrescrever silenciosamente qualquer arquivo existente.
    with destination.open("xb"):
        pass
    try:
        with connect(source) as origin:
            target = sqlite3.connect(str(destination))
            try:
                origin.backup(target)
            finally:
                target.close()
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description="Administração do Controle de Confinamento")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("criar-fazenda", help="Cria fazenda e dono sem depender de GMD_SETUP_KEY")
    create.add_argument("nome")
    create.add_argument("--dono-nome", required=True)
    create.add_argument("--dono-login", required=True)
    create.add_argument("--senha", help="Prefira omitir e digitar a senha no prompt")
    commands.add_parser("listar", help="Lista fazendas e usuários, sem senhas ou tokens")
    reset = commands.add_parser("redefinir-senha", help="Altera senha e revoga todas as sessões")
    reset.add_argument("login")
    reset.add_argument("--senha", help="Prefira omitir e digitar a senha no prompt")
    add = commands.add_parser("criar-usuario", help="Cria um usuário em uma fazenda existente")
    add.add_argument("login")
    add.add_argument("--nome", required=True)
    add.add_argument("--papel", choices=ROLES, default="membro")
    add.add_argument("--fazenda", help="Nome da fazenda; dispensável quando só existe uma")
    add.add_argument("--senha", help="Prefira omitir e digitar a senha no prompt")
    role = commands.add_parser("definir-papel", help="Muda o acesso de um usuário: dono, membro, tratador ou consulta")
    role.add_argument("login")
    role.add_argument("papel", choices=ROLES)
    token = commands.add_parser("criar-token", help="Emite um token de acesso para integração (MCP, scripts) sem usar a senha")
    token.add_argument("login")
    token.add_argument("--aparelho", default="Integração", help="Rótulo que identifica a sessão")
    commands.add_parser("listar-tokens", help="Lista as sessões ativas, sem mostrar os tokens")
    backup = commands.add_parser("backup", help="Cria backup consistente, inclusive com WAL ativo")
    backup.add_argument("destino")
    args = parser.parse_args(argv)
    path = db_path()
    try:
        if args.command == "backup":
            result = backup_database(path, args.destino)
            print("Backup criado em %s" % result)
            return 0
        init_db(path)
        if args.command == "criar-fazenda":
            name = text_field({"fazenda": args.nome}, "fazenda", 1, 120)
            owner_name = text_field({"nome": args.dono_nome}, "nome")
            login = normalize_login({"login": args.dono_login})
            password = read_password(args.senha)
            encoded = hash_password(password)
            with connect(path) as conn, transaction(conn):
                farm_id = create_farm(conn, name)
                create_user(conn, farm_id, owner_name, login, encoded, "dono")
            print("Fazenda '%s' criada. Dono: %s." % (name, login))
        elif args.command == "listar":
            with connect(path) as conn:
                for row in conn.execute("""SELECT f.nome AS fazenda, u.nome, u.login, u.papel, u.ativo
                                           FROM farms f JOIN users u ON u.farm_id = f.id
                                           ORDER BY f.nome, u.papel, u.nome"""):
                    print("%s | %s | %s | %s | %s" %
                          (row["fazenda"], row["nome"], row["login"], row["papel"], "ativo" if row["ativo"] else "inativo"))
        elif args.command == "redefinir-senha":
            login = normalize_login({"login": args.login})
            password = read_password(args.senha)
            encoded = hash_password(password)
            with connect(path) as conn, transaction(conn):
                user = conn.execute("SELECT id FROM users WHERE login = ?", (login,)).fetchone()
                if not user:
                    raise ValueError("Login não encontrado.")
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (encoded, user["id"]))
                conn.execute("DELETE FROM tokens WHERE user_id = ?", (user["id"],))
            print("Senha redefinida; todas as sessões foram revogadas.")
        elif args.command == "criar-usuario":
            login = normalize_login({"login": args.login})
            name = text_field({"nome": args.nome}, "nome")
            encoded = hash_password(read_password(args.senha))
            with connect(path) as conn, transaction(conn):
                if args.fazenda:
                    farms = conn.execute("SELECT id, nome FROM farms WHERE nome = ?", (args.fazenda,)).fetchall()
                else:
                    farms = conn.execute("SELECT id, nome FROM farms").fetchall()
                if len(farms) != 1:
                    raise ValueError("Informe --fazenda com o nome exato de uma fazenda existente.")
                create_user(conn, farms[0]["id"], name, login, encoded, args.papel)
            print("Usuário %s criado em '%s' como %s." % (login, farms[0]["nome"], args.papel))
        elif args.command == "criar-token":
            login = normalize_login({"login": args.login})
            device = text_field({"aparelho": args.aparelho}, "aparelho", 1, 120)
            with connect(path) as conn, transaction(conn):
                user = conn.execute("SELECT id FROM users WHERE login = ? AND ativo = 1", (login,)).fetchone()
                if not user:
                    raise ValueError("Login não encontrado ou inativo.")
                value = issue_token(conn, user["id"], device)
            # Só o token vai para a saída padrão, para poder ser gravado direto em arquivo; ele não é guardado em claro no banco.
            print(value)
        elif args.command == "listar-tokens":
            with connect(path) as conn:
                for row in conn.execute("""SELECT u.login, t.aparelho, t.criado_em, t.ultimo_uso FROM tokens t
                                           JOIN users u ON u.id = t.user_id ORDER BY t.ultimo_uso DESC"""):
                    print("%s | %s | criado %s | último uso %s" % (
                        row["login"], row["aparelho"] or "-",
                        time.strftime("%Y-%m-%d %H:%M", time.localtime(row["criado_em"] / 1000)),
                        time.strftime("%Y-%m-%d %H:%M", time.localtime(row["ultimo_uso"] / 1000))))
        elif args.command == "definir-papel":
            login = normalize_login({"login": args.login})
            with connect(path) as conn, transaction(conn):
                user = conn.execute("SELECT id, farm_id, papel FROM users WHERE login = ?", (login,)).fetchone()
                if not user:
                    raise ValueError("Login não encontrado.")
                if user["papel"] == "dono" and args.papel != "dono":
                    others = conn.execute("SELECT COUNT(*) AS n FROM users WHERE farm_id = ? AND papel = 'dono' AND ativo = 1 AND id <> ?",
                                          (user["farm_id"], user["id"])).fetchone()["n"]
                    if not others:
                        raise ValueError("Este é o único dono da fazenda; defina outro dono antes.")
                conn.execute("UPDATE users SET papel = ? WHERE id = ?", (args.papel, user["id"]))
            print("Acesso de %s alterado para %s." % (login, args.papel))
    except HTTPException as exc:
        parser.exit(1, "Erro: %s\n" % exc.detail)
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, "Erro na operação administrativa: %s\n" % exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
