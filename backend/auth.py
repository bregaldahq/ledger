"""Módulo de Autenticação e Autorização Nativa para FastAPI (Zero-Storage).

Centraliza todo o fluxo de login, emissão/validação de JWT (HS256) e revogação
no servidor (Padrão BFF / Zero Keys no Frontend), sem depender de bancos externos
ou provedores que pausam por inatividade.

Configuração em Produção (variáveis de ambiente):
- AUTH_JWT_SECRET: chave secreta aleatória (mínimo recomendado: 32 caracteres)
- AUTH_USERS_JSON: JSON com lista de usuários e hashes de senha (scrypt)
- AUTH_TOKEN_TTL_HOURS: validade do token em horas (padrão: 24)

Use `python -m backend.auth_cli` para gerar segredos e hashes com facilidade.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import Header, HTTPException, status


def _carregar_env() -> None:
    """Carrega arquivos .env locais se presentes para desenvolvimento."""
    for caminho in [
        Path(__file__).resolve().parent / ".env",
        Path(__file__).resolve().parent.parent / ".env",
    ]:
        if caminho.exists():
            try:
                for linha in caminho.read_text(encoding="utf-8").splitlines():
                    linha = linha.strip()
                    if linha and not linha.startswith("#") and "=" in linha:
                        chave, valor = linha.split("=", 1)
                        chave = chave.strip()
                        valor = valor.strip()
                        if (
                            len(valor) >= 2
                            and valor[0] == valor[-1]
                            and valor[0] in ("'", '"')
                        ):
                            valor = valor[1:-1]
                        if chave and chave not in os.environ:
                            os.environ[chave] = valor
            except Exception:
                pass


_carregar_env()

ENVIRONMENT = os.getenv("ENVIRONMENT", "development").strip().lower()
AUTH_JWT_SECRET = os.getenv("AUTH_JWT_SECRET", "").strip()
AUTH_USERS_JSON = os.getenv("AUTH_USERS_JSON", "").strip()
AUTH_TOKEN_TTL_HOURS = int(os.getenv("AUTH_TOKEN_TTL_HOURS", "24") or "24")

# Parâmetros padrão de derivação de senha (scrypt — nativo da stdlib Python)
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32

# Revogação em memória (jti -> timestamp exp) para invalidar tokens no logout
_TOKENS_REVOGADOS: dict[str, float] = {}

# Proteção básica contra força bruta em memória (email -> lista de timestamps de falhas)
_FALHAS_LOGIN: dict[str, list[float]] = {}
MAX_TENTATIVAS_LOGIN = 10
JANELA_BLOQUEIO_SEGUNDOS = 300

# Usuários pré-cadastrados exclusivos para desenvolvimento local (nunca usados em produção)
USUARIOS_PREDEFINIDOS: dict[str, dict[str, Any]] = {
    "ricardo@bregalda.com.br": {
        "senhas": ["bregalda2026", "123456"],
        "nome": "Ricardo Bregalda",
        "id": "usr_ricardo",
    },
    "mae@bregalda.com.br": {
        "senhas": ["bregalda2026", "123456"],
        "nome": "Mãe do Ricardo",
        "id": "usr_mae",
    },
}


# ---------------------------------------------------------------------------
# Utilitários Criptográficos (stdlib pura: scrypt + JWT HS256)
# ---------------------------------------------------------------------------

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def gerar_hash_senha(senha: str) -> str:
    """Gera hash seguro com scrypt + salt aleatório de 16 bytes."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        senha.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64url_encode(salt)}${_b64url_encode(dk)}"


def verificar_senha(senha: str, hash_armazenado: str) -> bool:
    """Valida uma senha contra o hash armazenado em tempo constante."""
    if not senha or not hash_armazenado:
        return False
    try:
        partes = hash_armazenado.strip().split("$")
        alg = partes[0]

        if alg == "scrypt" and len(partes) == 6:
            n = int(partes[1])
            r = int(partes[2])
            p = int(partes[3])
            salt = _b64url_decode(partes[4])
            dk_esperado = _b64url_decode(partes[5])
            dk_atual = hashlib.scrypt(
                senha.encode("utf-8"),
                salt=salt,
                n=n,
                r=r,
                p=p,
                dklen=len(dk_esperado),
            )
            return hmac.compare_digest(dk_atual, dk_esperado)

        if alg == "pbkdf2_sha256" and len(partes) == 4:
            iterations = int(partes[1])
            salt = _b64url_decode(partes[2])
            dk_esperado = _b64url_decode(partes[3])
            dk_atual = hashlib.pbkdf2_hmac(
                "sha256",
                senha.encode("utf-8"),
                salt,
                iterations,
                dklen=len(dk_esperado),
            )
            return hmac.compare_digest(dk_atual, dk_esperado)
    except Exception:
        return False
    return False


# Hash fictício usado quando o e-mail não existe (evita enumeração por timing)
_DUMMY_HASH = gerar_hash_senha("dummy-constant-time-verification-guard")


def criar_jwt(usuario: dict[str, Any], secret: str, ttl_segundos: Optional[int] = None) -> str:
    """Emite um token JWT assinado com HMAC-SHA256 (HS256)."""
    agora = int(time.time())
    ttl = ttl_segundos if ttl_segundos is not None else max(60, AUTH_TOKEN_TTL_HOURS * 3600)
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(usuario["id"]),
        "email": str(usuario["email"]),
        "nome": str(usuario.get("nome") or usuario["email"].split("@")[0]),
        "iat": agora,
        "exp": agora + ttl,
        "jti": secrets.token_hex(16),
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    assinatura = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(assinatura)}"


def decodificar_jwt(token: str, secret: str) -> Optional[dict[str, Any]]:
    """Valida assinatura HS256 e expiração de um JWT. Retorna payload ou None."""
    if not token or not secret:
        return None
    partes = token.split(".")
    if len(partes) != 3:
        return None

    header_b64, payload_b64, sig_b64 = partes
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        if not isinstance(header, dict) or header.get("alg") != "HS256":
            return None

        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        assinatura_esperada = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        assinatura_recebida = _b64url_decode(sig_b64)
        if not hmac.compare_digest(assinatura_recebida, assinatura_esperada):
            return None

        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if not isinstance(payload, dict):
            return None

        exp = payload.get("exp")
        if not isinstance(exp, (int, float)) or time.time() >= float(exp):
            return None

        return payload
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Carregamento e Validação da Configuração de Usuários
# ---------------------------------------------------------------------------

def _eh_producao() -> bool:
    return ENVIRONMENT == "production" or os.getenv("RENDER", "").strip().lower() == "true"


def _carregar_usuarios_configurados(raw_json: str) -> dict[str, dict[str, str]]:
    """Interpreta AUTH_USERS_JSON retornando mapa {email_lower: {id, email, nome, password_hash}}."""
    if not raw_json:
        return {}

    texto = raw_json.strip()
    if len(texto) >= 2 and texto[0] == texto[-1] and texto[0] in ("'", '"'):
        texto = texto[1:-1].strip()

    try:
        dados = json.loads(texto)
    except json.JSONDecodeError as erro:
        raise ValueError(f"AUTH_USERS_JSON contém JSON inválido: {erro}") from erro

    usuarios: dict[str, dict[str, str]] = {}

    if isinstance(dados, list):
        itens = dados
    elif isinstance(dados, dict):
        itens = [
            {**info, "email": email}
            for email, info in dados.items()
            if isinstance(info, dict)
        ]
    else:
        raise ValueError("AUTH_USERS_JSON deve ser uma lista JSON de usuários.")

    for idx, item in enumerate(itens):
        if not isinstance(item, dict):
            continue
        email = str(item.get("email") or "").strip().lower()
        password_hash = str(item.get("password_hash") or item.get("hash") or "").strip()
        if not email or not password_hash:
            continue
        nome = str(item.get("nome") or item.get("name") or email.split("@")[0]).strip()
        uid = str(item.get("id") or f"usr_{idx + 1}").strip()
        usuarios[email] = {
            "id": uid,
            "email": email,
            "nome": nome,
            "password_hash": password_hash,
        }

    return usuarios


def _modo_auth_nativo_ativo() -> bool:
    """Indica se há configuração nativa (parcial ou completa) presente."""
    return bool(AUTH_JWT_SECRET or AUTH_USERS_JSON)


def _obter_config_nativa_ou_falhar() -> tuple[str, dict[str, dict[str, str]]]:
    """Garante que AUTH_JWT_SECRET e AUTH_USERS_JSON estejam válidos (Fail-Closed)."""
    if not AUTH_JWT_SECRET or not AUTH_USERS_JSON:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "Configuração de autenticação incompleta no servidor. "
                "Defina AUTH_JWT_SECRET e AUTH_USERS_JSON nas variáveis de ambiente."
            ),
        )

    if len(AUTH_JWT_SECRET) < 16:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="AUTH_JWT_SECRET muito curta. Utilize ao menos 32 caracteres aleatórios.",
        )

    try:
        usuarios = _carregar_usuarios_configurados(AUTH_USERS_JSON)
    except ValueError as erro:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro na configuração de AUTH_USERS_JSON: {erro}",
        )

    if not usuarios:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Nenhum usuário válido configurado em AUTH_USERS_JSON.",
        )

    return AUTH_JWT_SECRET, usuarios


def _limpar_revogados_expirados() -> None:
    agora = time.time()
    expirados = [jti for jti, exp in _TOKENS_REVOGADOS.items() if exp <= agora]
    for jti in expirados:
        _TOKENS_REVOGADOS.pop(jti, None)


def _verificar_rate_limit(email: str) -> None:
    agora = time.time()
    tentativas = [t for t in _FALHAS_LOGIN.get(email, []) if agora - t < JANELA_BLOQUEIO_SEGUNDOS]
    if tentativas:
        _FALHAS_LOGIN[email] = tentativas
    else:
        _FALHAS_LOGIN.pop(email, None)

    if len(tentativas) >= MAX_TENTATIVAS_LOGIN:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Muitas tentativas de login incorretas. Aguarde alguns minutos e tente novamente.",
        )


def _registrar_falha_login(email: str) -> None:
    agora = time.time()
    tentativas = [t for t in _FALHAS_LOGIN.get(email, []) if agora - t < JANELA_BLOQUEIO_SEGUNDOS]
    tentativas.append(agora)
    _FALHAS_LOGIN[email] = tentativas


def _limpar_falhas_login(email: str) -> None:
    _FALHAS_LOGIN.pop(email, None)


# ---------------------------------------------------------------------------
# Fluxos Públicos da API (/api/auth/login, /api/auth/me, /api/auth/logout)
# ---------------------------------------------------------------------------

async def autenticar_credenciais(email_raw: str, password_raw: str) -> dict[str, Any]:
    """Autentica credenciais no backend (JWT nativo em produção ou modo dev local).

    Retorna {"usuario": {"id": ..., "email": ..., "nome": ...}, "token": ...}.
    """
    email = (email_raw or "").strip().lower()
    password = (password_raw or "").strip()

    if not email or not password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Por favor, informe seu e-mail e sua senha de acesso.",
        )

    # 1. Autenticação Nativa (sempre obrigatória em produção ou quando configurada)
    if _modo_auth_nativo_ativo() or _eh_producao():
        secret, usuarios = _obter_config_nativa_ou_falhar()
        _verificar_rate_limit(email)

        user_info = usuarios.get(email)
        if not user_info:
            # Executa verificação fictícia para manter tempo constante
            verificar_senha(password, _DUMMY_HASH)
            _registrar_falha_login(email)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="E-mail ou senha incorretos. Por favor, verifique suas credenciais.",
            )

        if not verificar_senha(password, user_info["password_hash"]):
            _registrar_falha_login(email)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="E-mail ou senha incorretos. Por favor, verifique suas credenciais.",
            )

        _limpar_falhas_login(email)
        usuario = {
            "id": user_info["id"],
            "email": user_info["email"],
            "nome": user_info["nome"],
        }
        token = criar_jwt(usuario, secret)
        return {"usuario": usuario, "token": token}

    # 2. Modo de Desenvolvimento Local (apenas fora de produção e sem variáveis configuradas)
    if email in USUARIOS_PREDEFINIDOS:
        user_info = USUARIOS_PREDEFINIDOS[email]
        if password not in user_info["senhas"]:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Senha incorreta para o usuário {email}. Verifique a senha informada.",
            )
        dev_token = f"dev-token-{email}"
        return {
            "usuario": {
                "id": user_info["id"],
                "email": email,
                "nome": user_info["nome"],
            },
            "token": dev_token,
        }

    dev_token = f"dev-token-{email}"
    return {
        "usuario": {
            "id": f"dev-{abs(hash(email))}",
            "email": email,
            "nome": email.split("@")[0],
        },
        "token": dev_token,
    }


async def validar_usuario_autorizado(
    authorization: Optional[str] = Header(None),
) -> dict[str, Any]:
    """Valida o cabeçalho Authorization: Bearer <token>.

    Retorna os dados do usuário autenticado se válido.
    Lança HTTPException(401) se ausente, expirado, revogado ou inválido.
    """
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de autenticação não fornecido. Acesso restrito a usuários autenticados.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    partes = authorization.split()
    if len(partes) != 2 or partes[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Formato de token inválido. Esperado 'Bearer <token>'.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = partes[1].strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token vazio ou inválido.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # 1. Validação Nativa via JWT HS256 (sempre obrigatória em produção ou quando configurada)
    if _modo_auth_nativo_ativo() or _eh_producao():
        secret, usuarios = _obter_config_nativa_ou_falhar()
        _limpar_revogados_expirados()

        payload = decodificar_jwt(token, secret)
        if not payload:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token de autenticação inválido ou expirado. Faça login novamente.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        jti = str(payload.get("jti") or "")
        if jti and jti in _TOKENS_REVOGADOS:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sessão encerrada. Faça login novamente.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        email = str(payload.get("email") or "").strip().lower()
        user_info = usuarios.get(email)
        if not user_info:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Usuário não autorizado ou removido. Faça login novamente.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        return {
            "id": user_info["id"],
            "email": user_info["email"],
            "nome": user_info["nome"],
        }

    # 2. Modo de Desenvolvimento Local (apenas fora de produção e sem variáveis configuradas)
    if token.startswith("dev-token-"):
        email = token.removeprefix("dev-token-").strip().lower()
        info_pre = USUARIOS_PREDEFINIDOS.get(email)
        if info_pre:
            return {"id": info_pre["id"], "email": email, "nome": info_pre["nome"]}
        return {"id": f"dev-{abs(hash(email))}", "email": email, "nome": email.split("@")[0]}

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Token de autenticação local inválido.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def encerrar_sessao(token: Optional[str]) -> bool:
    """Revoga o JWT em memória no logout para impedir reutilização até a expiração."""
    if not token:
        return True

    if AUTH_JWT_SECRET and not token.startswith("dev-token-"):
        payload = decodificar_jwt(token, AUTH_JWT_SECRET)
        if payload:
            jti = str(payload.get("jti") or "")
            exp = payload.get("exp")
            if jti and isinstance(exp, (int, float)):
                _TOKENS_REVOGADOS[jti] = float(exp)
                _limpar_revogados_expirados()

    return True
