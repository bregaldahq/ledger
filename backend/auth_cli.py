"""Utilitário CLI para gerar segredos e hashes de senha para autenticação nativa.

Exemplos de uso:
  python -m backend.auth_cli secret
  python -m backend.auth_cli hash
  python -m backend.auth_cli build-users
"""

from __future__ import annotations

import argparse
import getpass
import json
import secrets
import sys

from .auth import gerar_hash_senha


def _cmd_secret() -> int:
    print(secrets.token_urlsafe(48))
    return 0


def _cmd_hash(password: str | None) -> int:
    senha = password
    if not senha:
        senha = getpass.getpass("Digite a senha: ").strip()
        confirmacao = getpass.getpass("Confirme a senha: ").strip()
        if senha != confirmacao:
            print("Erro: as senhas não coincidem.", file=sys.stderr)
            return 1
    if not senha:
        print("Erro: senha vazia.", file=sys.stderr)
        return 1

    print(gerar_hash_senha(senha))
    return 0


def _cmd_build_users(users_arg: list[str] | None) -> int:
    usuarios: list[dict[str, str]] = []

    if users_arg:
        for idx, spec in enumerate(users_arg, start=1):
            partes = spec.split(":", 2)
            if len(partes) != 3:
                print(
                    f"Erro: formato inválido '{spec}'. Use email:nome:senha",
                    file=sys.stderr,
                )
                return 1
            email, nome, senha = (p.strip() for p in partes)
            if not email or not senha:
                print(f"Erro: e-mail ou senha vazios em '{spec}'.", file=sys.stderr)
                return 1
            usuarios.append(
                {
                    "id": f"usr_{idx}",
                    "email": email.lower(),
                    "nome": nome or email.split("@")[0],
                    "password_hash": gerar_hash_senha(senha),
                }
            )
    else:
        print("Assistente de configuração de usuários (Enter vazio no e-mail para finalizar).")
        idx = 1
        while True:
            email = input(f"\nUsuário #{idx} - E-mail (ou Enter para terminar): ").strip().lower()
            if not email:
                break
            nome = input(f"Usuário #{idx} - Nome de exibição: ").strip() or email.split("@")[0]
            senha = getpass.getpass(f"Usuário #{idx} - Senha: ").strip()
            confirmacao = getpass.getpass(f"Usuário #{idx} - Confirme a senha: ").strip()
            if not senha or senha != confirmacao:
                print("Senhas inválidas ou diferentes. Tente novamente para este usuário.")
                continue
            usuarios.append(
                {
                    "id": f"usr_{idx}",
                    "email": email,
                    "nome": nome,
                    "password_hash": gerar_hash_senha(senha),
                }
            )
            idx += 1

    if not usuarios:
        print("Nenhum usuário informado.", file=sys.stderr)
        return 1

    jwt_secret = secrets.token_urlsafe(48)
    users_json = json.dumps(usuarios, ensure_ascii=False, separators=(",", ":"))

    print("\n=== Variáveis para configurar no Render (ou backend/.env) ===")
    print(f"AUTH_JWT_SECRET={jwt_secret}")
    print(f"AUTH_USERS_JSON={users_json}")
    print("AUTH_TOKEN_TTL_HOURS=24")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.auth_cli",
        description="Gera AUTH_JWT_SECRET e hashes scrypt para AUTH_USERS_JSON.",
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    sub.add_parser("secret", help="Gera uma chave AUTH_JWT_SECRET segura (48 bytes).")

    p_hash = sub.add_parser("hash", help="Gera um hash scrypt para uma senha.")
    p_hash.add_argument("--password", help="Senha em texto (se omitido, solicita com ocultação).")

    p_build = sub.add_parser(
        "build-users",
        help="Monta AUTH_JWT_SECRET e AUTH_USERS_JSON prontos para colar no Render.",
    )
    p_build.add_argument(
        "--user",
        action="append",
        help="Formato 'email:nome:senha' (pode repetir várias vezes; se omitido, abre modo interativo).",
    )

    args = parser.parse_args(argv)

    if args.comando == "secret":
        return _cmd_secret()
    if args.comando == "hash":
        return _cmd_hash(args.password)
    if args.comando == "build-users":
        return _cmd_build_users(args.user)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
