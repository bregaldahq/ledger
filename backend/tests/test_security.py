"""Testes Automatizados de Segurança e Blindagem de Acesso.

Garante que:
1. Ninguém acesse ou processe planilhas sem cabeçalho Authorization válido (401).
2. Tokens forjados, expirados, revogados ou vazios sejam imediatamente rejeitados (401).
3. Em produção sem AUTH_JWT_SECRET/AUTH_USERS_JSON configurados, a API falhe fechado (500).
4. O fluxo nativo JWT HS256 + scrypt valide credenciais, revogue no logout e bloqueie usuários removidos.
5. O bundle e código do frontend não contenham chaves administrativas (service_role, segredos, etc.).
"""

import json
import os
from pathlib import Path
from fastapi.testclient import TestClient
import pytest

from backend.api import app
from backend import auth, auth_cli

client = TestClient(app)
RAIZ = Path(__file__).resolve().parent.parent.parent


def test_processar_sem_token_retorna_401():
    """Tentar enviar planilha sem cabeçalho Authorization deve retornar 401."""
    response = client.post(
        "/api/processar",
        files={"file": ("teste.xlsx", b"dummy", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert response.status_code == 401
    assert "Token de autenticação não fornecido" in response.json()["detail"]


def test_exportar_sem_token_retorna_401():
    """Tentar exportar sem cabeçalho Authorization deve retornar 401."""
    response = client.post(
        "/api/exportar-excel",
        json={"arquivo": "teste.xlsx"},
    )
    assert response.status_code == 401
    assert "Token de autenticação não fornecido" in response.json()["detail"]


def test_token_com_formato_invalido_retorna_401():
    """Header sem prefixo 'Bearer' deve ser rejeitado."""
    response = client.post(
        "/api/processar",
        headers={"Authorization": "Basic 12345"},
        files={"file": ("teste.xlsx", b"dummy", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert response.status_code == 401
    assert "Formato de token inválido" in response.json()["detail"]


def test_token_forjado_retorna_401():
    """Token inexistente/inválido deve ser recusado com 401."""
    response = client.post(
        "/api/processar",
        headers={"Authorization": "Bearer token_falso_123"},
        files={"file": ("teste.xlsx", b"dummy", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert response.status_code == 401


def test_usuario_autenticado_com_token_valido_passa_seguranca():
    """Usuário com token válido passa pela barreira de autenticação do backend."""
    response = client.post(
        "/api/processar",
        headers={"Authorization": "Bearer dev-token-usuario@empresa.com"},
        files={"file": ("teste.xlsx", b"dummy", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    # Não pode falhar por 401 ou 403 (falha posterior de parsing de arquivo dummy é esperada)
    assert response.status_code not in (401, 403)



def test_auditoria_seguranca_ausencia_de_chaves_secretas_no_frontend():
    """Varre todo o código fonte e bundle do frontend.

    Verifica se nenhum segredo administrativo (service_role, senhas, chaves privadas)
    foi acidentalmente injetado ou compilado no frontend.
    """
    import re
    diretorio_frontend = RAIZ / "frontend"
    assert diretorio_frontend.exists()

    termos_estritamente_proibidos_em_codigo = [
        "service_role",
        "SUPABASE_SERVICE_ROLE",
        "POSTGRES_PASSWORD",
        "PRIVATE KEY-----",
    ]

    # 1. Audita todo o código fonte de src/ e bundle dist/
    arquivos_codigo = []
    pasta_src = diretorio_frontend / "src"
    for arquivo in pasta_src.rglob("*.*"):
        if arquivo.suffix in (".ts", ".tsx", ".css", ".html", ".json"):
            arquivos_codigo.append(arquivo)

    pasta_dist = diretorio_frontend / "dist"
    if pasta_dist.exists():
        for arquivo in pasta_dist.rglob("*.js"):
            arquivos_codigo.append(arquivo)

    assert len(arquivos_codigo) > 5, "Poucos arquivos de código encontrados para auditoria."

    for arq in arquivos_codigo:
        conteudo = arq.read_text(encoding="utf-8", errors="ignore")
        for termo in termos_estritamente_proibidos_em_codigo:
            assert termo not in conteudo, (
                f"ALERTA CRÍTICO DE SEGURANÇA: Termo proibido '{termo}' encontrado no arquivo {arq.relative_to(RAIZ)}"
            )

    # 2. Audita arquivos de ambiente (.env*) para garantir que nenhum segredo use prefixo VITE_
    arquivos_env = list(diretorio_frontend.glob(".env*")) + list(RAIZ.glob(".env*"))
    for arq_env in arquivos_env:
        conteudo = arq_env.read_text(encoding="utf-8", errors="ignore")
        # Procura por atribuições do tipo VITE_...SERVICE_ROLE= ou VITE_...SECRET=
        match_perigoso = re.search(r"^\s*VITE_[^\n=]*(SERVICE_ROLE|SECRET|PASSWORD|PRIVATE_KEY)\s*=", conteudo, re.IGNORECASE | re.MULTILINE)
        assert match_perigoso is None, (
            f"ALERTA CRÍTICO: Variável perigosa atribuída com prefixo VITE_ no arquivo {arq_env.relative_to(RAIZ)}"
        )


def test_auditoria_zero_keys_frontend():
    """Garante que o frontend não possui nenhuma dependência do Supabase nem chaves VITE_SUPABASE_*."""
    diretorio_frontend = RAIZ / "frontend"
    pkg_json = (diretorio_frontend / "package.json").read_text(encoding="utf-8")
    assert "@supabase/supabase-js" not in pkg_json, "Dependência @supabase/supabase-js ainda presente no package.json!"

    pasta_src = diretorio_frontend / "src"
    for arquivo in pasta_src.rglob("*.*"):
        if arquivo.suffix in (".ts", ".tsx"):
            conteudo = arquivo.read_text(encoding="utf-8")
            assert "from '@supabase/supabase-js'" not in conteudo, (
                f"Importação de @supabase/supabase-js encontrada em {arquivo.relative_to(RAIZ)}"
            )
            assert "VITE_SUPABASE_URL" not in conteudo, (
                f"Uso de VITE_SUPABASE_URL encontrado em {arquivo.relative_to(RAIZ)}"
            )
            assert "VITE_SUPABASE_ANON_KEY" not in conteudo, (
                f"Uso de VITE_SUPABASE_ANON_KEY encontrado em {arquivo.relative_to(RAIZ)}"
            )


def test_login_com_senha_incorreta_retorna_401():
    """Tentativa de login com senha incorreta para usuário cadastrado deve retornar 401."""
    response = client.post(
        "/api/auth/login",
        json={"email": "ricardo@bregalda.com.br", "password": "senha_errada_xyz"},
    )
    assert response.status_code == 401
    assert "Senha incorreta" in response.json()["detail"]


def test_producao_sem_auth_configurada_falha_fechado(monkeypatch):
    """Em produção, se AUTH_JWT_SECRET ou AUTH_USERS_JSON não estiverem configuradas, DEVE falhar fechado (500)."""
    monkeypatch.setattr(auth, "ENVIRONMENT", "production")
    monkeypatch.setattr(auth, "AUTH_JWT_SECRET", "")
    monkeypatch.setattr(auth, "AUTH_USERS_JSON", "")

    # Login deve falhar com 500 (Fail-Closed)
    res_login = client.post(
        "/api/auth/login",
        json={"email": "mae@dominio.com.br", "password": "senha"},
    )
    assert res_login.status_code == 500
    assert "Configuração de autenticação" in res_login.json()["detail"]

    # Validação de token em produção sem configuração deve falhar com 500
    res_me = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer dev-token-qualquer"},
    )
    assert res_me.status_code == 500


def test_config_parcial_falha_fechado_mesmo_em_dev(monkeypatch):
    """Se apenas AUTH_USERS_JSON estiver definida (sem AUTH_JWT_SECRET), não pode cair silenciosamente no modo dev."""
    monkeypatch.setattr(auth, "ENVIRONMENT", "development")
    monkeypatch.setattr(auth, "AUTH_JWT_SECRET", "")
    monkeypatch.setattr(auth, "AUTH_USERS_JSON", "[]")

    res = client.post(
        "/api/auth/login",
        json={"email": "ricardo@bregalda.com.br", "password": "bregalda2026"},
    )
    assert res.status_code == 500


def test_hash_scrypt_e_verificacao():
    """Garante hash seguro com salt aleatório e validação em tempo constante."""
    h1 = auth.gerar_hash_senha("MinhaSenhaForte#2026")
    h2 = auth.gerar_hash_senha("MinhaSenhaForte#2026")
    assert h1.startswith("scrypt$")
    assert h1 != h2  # salts diferentes
    assert auth.verificar_senha("MinhaSenhaForte#2026", h1) is True
    assert auth.verificar_senha("SenhaErrada", h1) is False
    assert auth.verificar_senha("MinhaSenhaForte#2026", "hash_invalido") is False


def test_auth_nativo_login_me_logout_e_revogacao(monkeypatch):
    """Testa fluxo completo de autenticação JWT nativa (login -> me -> logout -> token revogado)."""
    secret = "chave-secreta-super-forte-para-testes-jwt-2026-xyz"
    users = [
        {
            "id": "usr_mae",
            "email": "mae@bregalda.com.br",
            "nome": "Mãe do Ricardo",
            "password_hash": auth.gerar_hash_senha("SenhaDaMae!2026"),
        }
    ]
    monkeypatch.setattr(auth, "ENVIRONMENT", "production")
    monkeypatch.setattr(auth, "AUTH_JWT_SECRET", secret)
    monkeypatch.setattr(auth, "AUTH_USERS_JSON", json.dumps(users))
    auth._TOKENS_REVOGADOS.clear()
    auth._FALHAS_LOGIN.clear()

    # 1. Senha incorreta -> 401
    res_erro = client.post(
        "/api/auth/login",
        json={"email": "mae@bregalda.com.br", "password": "errada"},
    )
    assert res_erro.status_code == 401

    # 2. E-mail não cadastrado -> 401
    res_inexistente = client.post(
        "/api/auth/login",
        json={"email": "invasor@exemplo.com", "password": "SenhaDaMae!2026"},
    )
    assert res_inexistente.status_code == 401

    # 3. dev-token NÃO funciona quando auth nativo está ativo -> 401
    res_dev = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer dev-token-mae@bregalda.com.br"},
    )
    assert res_dev.status_code == 401

    # 4. Login válido -> retorna JWT HS256
    res_ok = client.post(
        "/api/auth/login",
        json={"email": "MAE@BREGALDA.COM.BR", "password": "SenhaDaMae!2026"},
    )
    assert res_ok.status_code == 200
    dados = res_ok.json()
    token = dados["token"]
    assert token.count(".") == 2
    assert dados["usuario"] == {
        "id": "usr_mae",
        "email": "mae@bregalda.com.br",
        "nome": "Mãe do Ricardo",
    }

    # 5. /api/auth/me aceita o JWT válido
    res_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res_me.status_code == 200
    assert res_me.json()["usuario"]["email"] == "mae@bregalda.com.br"

    # 6. Logout revoga o JWT em memória
    res_logout = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert res_logout.status_code == 200

    # 7. Reutilizar o JWT após logout deve retornar 401
    res_me_revogado = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res_me_revogado.status_code == 401


def test_jwt_expirado_adulterado_e_usuario_removido(monkeypatch):
    """Garante rejeição de JWT expirado, assinatura adulterada, alg=none e usuário removido."""
    secret = "chave-secreta-super-forte-para-testes-jwt-2026-xyz"
    users = [
        {
            "id": "usr_1",
            "email": "contador@bregalda.com.br",
            "nome": "Contador",
            "password_hash": auth.gerar_hash_senha("Senha123!"),
        }
    ]
    monkeypatch.setattr(auth, "ENVIRONMENT", "production")
    monkeypatch.setattr(auth, "AUTH_JWT_SECRET", secret)
    monkeypatch.setattr(auth, "AUTH_USERS_JSON", json.dumps(users))
    auth._TOKENS_REVOGADOS.clear()

    # JWT expirado
    token_expirado = auth.criar_jwt(users[0], secret, ttl_segundos=-10)
    assert auth.decodificar_jwt(token_expirado, secret) is None
    res_exp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_expirado}"})
    assert res_exp.status_code == 401

    # Assinatura adulterada
    token_valido = auth.criar_jwt(users[0], secret, ttl_segundos=3600)
    h, p, s = token_valido.split(".")
    token_adulterado = f"{h}.{p}.{'A' * len(s)}"
    assert auth.decodificar_jwt(token_adulterado, secret) is None

    # Ataque alg=none
    header_none = auth._b64url_encode(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    assert auth.decodificar_jwt(f"{header_none}.{p}.", secret) is None

    # Usuário removido de AUTH_USERS_JSON invalida token ainda dentro do prazo
    outro_user = [
        {
            "id": "usr_2",
            "email": "outro@bregalda.com.br",
            "nome": "Outro",
            "password_hash": auth.gerar_hash_senha("OutraSenha!"),
        }
    ]
    monkeypatch.setattr(auth, "AUTH_USERS_JSON", json.dumps(outro_user))
    res_removido = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token_valido}"})
    assert res_removido.status_code == 401


def test_auth_cli_build_users_gera_config_valida(capsys):
    """Valida que o CLI gera AUTH_JWT_SECRET e AUTH_USERS_JSON utilizáveis diretamente pelo auth."""
    code = auth_cli.main([
        "build-users",
        "--user",
        "ricardo@bregalda.com.br:Ricardo Bregalda:SenhaTeste#1",
        "--user",
        "mae@bregalda.com.br:Mãe do Ricardo:SenhaTeste#2",
    ])
    assert code == 0
    out = capsys.readouterr().out
    linhas = dict(
        linha.split("=", 1)
        for linha in out.splitlines()
        if "=" in linha and linha.startswith("AUTH_")
    )
    assert len(linhas["AUTH_JWT_SECRET"]) >= 32
    usuarios = auth._carregar_usuarios_configurados(linhas["AUTH_USERS_JSON"])
    assert "ricardo@bregalda.com.br" in usuarios
    assert "mae@bregalda.com.br" in usuarios
    assert auth.verificar_senha("SenhaTeste#1", usuarios["ricardo@bregalda.com.br"]["password_hash"])
    assert auth.verificar_senha("SenhaTeste#2", usuarios["mae@bregalda.com.br"]["password_hash"])

