"""Administração local: python -m server.manage --help."""

import argparse
import getpass
import sqlite3
from pathlib import Path

from fastapi import HTTPException

from .auth import create_farm, create_user, hash_password, normalize_login, password_field, text_field
from .db import connect, db_path, init_db, transaction
from .sync import ROLES


def read_password(value=None):
    if value is None:
        value = getpass.getpass("Senha (mínimo 8 caracteres): ")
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
    role = commands.add_parser("definir-papel", help="Muda o acesso de um usuário: dono, membro, tratador ou consulta")
    role.add_argument("login")
    role.add_argument("papel", choices=ROLES)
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
