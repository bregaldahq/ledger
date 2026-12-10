"""API REST FastAPI para o Conferidor de Razão na Nuvem.

Processamento 100% em memória (zero-storage) de arquivos .xls e .xlsx.
"""

from __future__ import annotations

import io
import os
import re
from typing import Any, Optional

from fastapi import Body, Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import fornecedores, ledger, reconciler, xlsx_exporter, xlsx_reader
from .auth import (
    autenticar_credenciais,
    encerrar_sessao,
    validar_usuario_autorizado,
)
from .xls_reader import ArquivoInvalido

app = FastAPI(
    title="Conferidor de Razão API",
    version="1.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": "conferidor-razao"}


class LoginRequest(BaseModel):
    email: str
    password: str


@app.post("/api/auth/login")
async def auth_login(body: LoginRequest) -> dict[str, Any]:
    """Endpoint de login seguro no backend (BFF)."""
    resultado = await autenticar_credenciais(body.email, body.password)
    return resultado


@app.get("/api/auth/me")
async def auth_me(
    usuario: dict[str, Any] = Depends(validar_usuario_autorizado),
) -> dict[str, Any]:
    """Retorna dados do usuário autenticado a partir do Bearer Token."""
    return {"usuario": usuario}


@app.post("/api/auth/logout")
async def auth_logout(authorization: Optional[str] = Header(None)) -> dict[str, str]:
    """Encerra a sessão do usuário."""
    token = None
    if authorization:
        partes = authorization.split()
        if len(partes) == 2 and partes[0].lower() == "bearer":
            token = partes[1]
    await encerrar_sessao(token)
    return {"status": "ok"}


@app.post("/api/processar")
async def processar(
    file: UploadFile = File(...),
    usuario: dict[str, Any] = Depends(validar_usuario_autorizado),
) -> dict[str, Any]:
    nome_arquivo = file.filename or ""
    ext = os.path.splitext(nome_arquivo)[1].lower()

    if ext not in (".xls", ".xlsx"):
        raise HTTPException(
            status_code=400,
            detail="Formato não suportado. Envie um arquivo .xls ou .xlsx",
        )

    # Leitura 100% em RAM - Zero Storage
    conteudo = await file.read()

    try:
        if ext == ".xlsx":
            razao = xlsx_reader.ler(conteudo, nome_arquivo=nome_arquivo)
        else:
            razao = ledger.ler(conteudo, nome_arquivo=nome_arquivo)
    except ArquivoInvalido as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    except Exception as erro:
        raise HTTPException(
            status_code=422,
            detail=f"Falha ao processar a planilha {nome_arquivo}: {erro}",
        )

    resumo = reconciler.conciliar(razao)
    return {**razao.como_dicionario(), "resumo": resumo}


LIMITE_PDF_BYTES = 20 * 1024 * 1024


async def _ler_pdf_upload(arquivo: UploadFile, rotulo: str) -> bytes:
    nome = arquivo.filename or ""
    if os.path.splitext(nome)[1].lower() != ".pdf":
        raise HTTPException(status_code=400, detail=f"O {rotulo} deve ser um arquivo .pdf")
    conteudo = await arquivo.read()
    if len(conteudo) > LIMITE_PDF_BYTES:
        raise HTTPException(status_code=413, detail=f"O {rotulo} excede o limite de 20 MB")
    return conteudo


@app.post("/api/conferir-fornecedores")
async def conferir_fornecedores(
    balancete: UploadFile = File(...),
    cpr: UploadFile = File(...),
    usuario: dict[str, Any] = Depends(validar_usuario_autorizado),
) -> dict[str, Any]:
    """Cruza o grupo FORNECEDORES do balancete com o relatório de contas a pagar (CPR)."""
    pdf_balancete = await _ler_pdf_upload(balancete, "balancete")
    pdf_cpr = await _ler_pdf_upload(cpr, "CPR")

    # Leitura de PDF é CPU-bound: roda fora do event loop para não travar outras requisições
    try:
        dados_balancete = await run_in_threadpool(fornecedores.ler_balancete, pdf_balancete)
    except fornecedores.PdfInvalido as erro:
        raise HTTPException(status_code=422, detail=f"Balancete: {erro}")
    try:
        dados_cpr = await run_in_threadpool(fornecedores.ler_cpr, pdf_cpr)
    except fornecedores.PdfInvalido as erro:
        raise HTTPException(status_code=422, detail=f"CPR: {erro}")

    resultado = fornecedores.conferir(dados_balancete, dados_cpr)
    resultado["arquivos"] = {"balancete": balancete.filename, "cpr": cpr.filename}
    return resultado


@app.post("/api/exportar-excel")
async def exportar_excel(
    razao_dict: dict = Body(...),
    apenas_pendentes: bool = False,
    usuario: dict[str, Any] = Depends(validar_usuario_autorizado),
) -> StreamingResponse:
    filtro_pendentes = apenas_pendentes or bool(razao_dict.get("apenas_pendentes", False))
    try:
        bytes_xlsx = xlsx_exporter.gerar_xlsx_colorido(razao_dict, apenas_pendentes=filtro_pendentes)
    except Exception as erro:
        raise HTTPException(
            status_code=422,
            detail=f"Erro ao gerar arquivo Excel: {erro}",
        )

    nome = razao_dict.get("arquivo") or "razao"
    if nome.lower().endswith((".xls", ".xlsx")):
        nome = os.path.splitext(nome)[0]

    # Higieniza o nome para o header HTTP
    nome_limpo = re.sub(r'[\r\n"]', "", nome).strip()
    if not nome_limpo:
        nome_limpo = "razao"

    sufixo = "_pendentes" if filtro_pendentes else ""
    filename = f"conferencia_{nome_limpo}{sufixo}.xlsx"

    return StreamingResponse(
        io.BytesIO(bytes_xlsx),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.api:app", host="0.0.0.0", port=8000, reload=True)
