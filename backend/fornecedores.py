"""Conferência de Fornecedores: Balancete (PDF) x Contas a Pagar / CPR (PDF).

Lê as contas analíticas do grupo FORNECEDORES do balancete e cruza com os
fornecedores listados no relatório "Saldo do contas a pagar" (CPR003),
informando quais estão presentes, se os saldos conferem e quais faltam.

Processamento 100% em memória (zero-storage).
"""

from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import asdict, dataclass
from typing import Optional

from pypdf import PdfReader


class PdfInvalido(Exception):
    """PDF ilegível ou fora do layout esperado."""


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

_NUM = r"\d{1,3}(?:\.\d{3})*,\d{2}"


def _valor_centavos(texto: str) -> int:
    """'1.234,56C' -> 123456 ; '8,00D' -> -800 (natureza devedora em passivo)."""
    texto = texto.strip()
    sinal = 1
    if texto.endswith("D"):
        sinal = -1
    texto = texto.rstrip("CD")
    inteiro, dec = texto.replace(".", "").split(",")
    return sinal * (int(inteiro) * 100 + int(dec))


def _extrair_linhas(conteudo: bytes) -> list[str]:
    try:
        leitor = PdfReader(io.BytesIO(conteudo))
        linhas: list[str] = []
        for pagina in leitor.pages:
            linhas.extend((pagina.extract_text() or "").splitlines())
        return linhas
    except Exception as erro:  # pypdf lança vários tipos
        raise PdfInvalido(f"Não foi possível ler o PDF: {erro}") from erro


_SUFIXOS = {
    "LTDA", "LTD", "SA", "S", "A", "EIRELI", "ME", "EPP", "CIA", "DE", "DO",
    "DA", "DOS", "DAS", "E", "EM", "PARA", "BG",
}


def normalizar_nome(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]+", " ", sem_acento.upper()).strip()


def _tokens(nome: str) -> list[str]:
    return [t for t in normalizar_nome(nome).split() if t not in _SUFIXOS]


def _tokens_casam(a: str, b: str) -> bool:
    if a == b:
        return True
    # Abreviações: COL ~ COLETIVOS, IND ~ INDUSTRIA, COM ~ COMERCIO
    curto, longo = (a, b) if len(a) <= len(b) else (b, a)
    return len(curto) >= 3 and longo.startswith(curto)


def similaridade(nome_a: str, nome_b: str) -> float:
    """Proporção de tokens do nome mais curto que aparecem no outro (0..1).

    O primeiro termo de cada nome (o mais distintivo: ALLPARTS, BONAPEL...)
    precisa casar; caso contrário a nota cai pela metade, evitando que
    palavras genéricas (INDUSTRIA, PLASTICOS) aproximem empresas diferentes.
    """
    ta, tb = _tokens(nome_a), _tokens(nome_b)
    if not ta or not tb:
        return 0.0
    fator = 1.0 if _tokens_casam(ta[0], tb[0]) else 0.5
    curto, longo = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    restantes = list(longo)
    acertos = 0
    for t in curto:
        for i, r in enumerate(restantes):
            if _tokens_casam(t, r):
                acertos += 1
                del restantes[i]
                break
    return fator * acertos / len(curto)


# ---------------------------------------------------------------------------
# Balancete
# ---------------------------------------------------------------------------

@dataclass
class ContaBalancete:
    codigo: str
    classificacao: str
    nome: str
    saldo_anterior: Optional[int]
    debito: int
    credito: int
    saldo_atual: int
    generica: bool = False


# Layout pypdf do balancete Domínio:
# "<cod> <classif> <saldo_atual><saldo_anterior> <debito> <credito><descricao>"
_RE_BALANCETE = re.compile(
    rf"^\s*(\d+)\s+(\d+(?:\.\d+)*)\s+({_NUM}[CD]?)({_NUM}[CD]?)\s+({_NUM})\s+({_NUM})\s*(.+?)\s*$"
)


def _parse_contas_balancete(linhas: list[str]) -> list[ContaBalancete]:
    contas = []
    for linha in linhas:
        m = _RE_BALANCETE.match(linha)
        if not m:
            continue
        cod, classif, atual, anterior, deb, cred, nome = m.groups()
        contas.append(
            ContaBalancete(
                codigo=cod,
                classificacao=classif,
                nome=nome.strip(),
                saldo_anterior=_valor_centavos(anterior),
                debito=_valor_centavos(deb),
                credito=_valor_centavos(cred),
                saldo_atual=_valor_centavos(atual),
            )
        )
    return contas


def ler_balancete(conteudo: bytes) -> dict:
    return interpretar_balancete(_extrair_linhas(conteudo))


def interpretar_balancete(linhas: list[str]) -> dict:
    contas = _parse_contas_balancete(linhas)
    if not contas:
        raise PdfInvalido(
            "Nenhuma conta foi reconhecida no balancete. Verifique se o PDF é um balancete com texto (não escaneado)."
        )

    empresa = ""
    periodo = ""
    for linha in linhas[:15]:
        if "Empresa:" in linha and not empresa:
            empresa = linha.split("Empresa:", 1)[1].split("Folha")[0].strip()
            if not empresa:  # pypdf: o nome vem na primeira linha da página
                empresa = next((l.strip() for l in linhas if l.strip()), "")
        m = re.search(r"(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}/\d{2}/\d{4})", linha)
        if m and not periodo:
            periodo = f"{m.group(1)} a {m.group(2)}"

    # Grupos sintéticos chamados "FORNECEDORES" no passivo (classificação 2.*),
    # ignorando grupos sem nenhum movimento (ex.: 2.2.10.2 FORNECEDORES zerado,
    # cujo prefixo colidiria com 2.2.10.200.x de empréstimos).
    grupos = [
        (i, c) for i, c in enumerate(contas)
        if normalizar_nome(c.nome) == "FORNECEDORES"
        and c.classificacao.startswith("2")
        and any((c.saldo_anterior, c.debito, c.credito, c.saldo_atual))
    ]
    if not grupos:
        raise PdfInvalido("O balancete não possui o grupo FORNECEDORES no passivo.")

    sinteticas: dict[str, ContaBalancete] = {}
    filhos: dict[str, ContaBalancete] = {}
    for idx, grupo in grupos:
        sinteticas.setdefault(grupo.codigo, grupo)
        prefixo = grupo.classificacao
        for conta in contas[idx + 1:]:
            if not conta.classificacao.startswith(prefixo):
                break
            filhos.setdefault(conta.codigo, conta)

    if not filhos:
        raise PdfInvalido("O grupo FORNECEDORES do balancete não possui contas analíticas.")

    # Analíticas = contas de maior profundidade de classificação dentro do grupo
    profundidade = max(c.classificacao.count(".") for c in filhos.values())
    analiticas = [c for c in filhos.values() if c.classificacao.count(".") == profundidade]
    for c in analiticas:
        c.generica = bool(re.search(r"\bA PAGAR\b", normalizar_nome(c.nome)))

    # Total = soma dos grupos de topo (ex.: circulante + não circulante), sem
    # contar de novo um FORNECEDORES aninhado em outro (2.1.30.1 dentro de 2.1.3).
    topo = [
        g for g in sinteticas.values()
        if not any(
            o is not g and g.classificacao.startswith(o.classificacao)
            and len(o.classificacao) < len(g.classificacao)
            for o in sinteticas.values()
        )
    ]
    total_grupo = sum(g.saldo_atual for g in topo)
    return {
        "empresa": empresa,
        "periodo": periodo,
        "total_grupo": total_grupo,
        "contas": analiticas,
    }


# ---------------------------------------------------------------------------
# CPR (Saldo do contas a pagar)
# ---------------------------------------------------------------------------

@dataclass
class FornecedorCpr:
    codigo: str
    nome: str
    cnpj: str
    valor_original: int
    saldo: int
    titulos: int = 0


# pypdf: " 5.005,50 5.005,50Total Fornecedor: NOME 2609"  (saldo, original)
_RE_CPR_TOTAL = re.compile(rf"^\s*({_NUM})\s+({_NUM})\s*Total Fornecedor:\s*(.+?)\s+(\d+)\s*$")
# Fallback (texto em ordem visual): "Total Fornecedor: 2609 NOME 5.005,50 5.005,50"
_RE_CPR_TOTAL_ALT = re.compile(rf"^\s*Total Fornecedor:\s*(\d+)\s*(.+?)\s*({_NUM})\s+({_NUM})\s*$")
_RE_CNPJ = re.compile(r"CPF/CNPJ:\s*([\d./-]+)")
_RE_TITULO = re.compile(r"R\$\s+" + _NUM)
_RE_TOTAL_GERAL = re.compile(rf"({_NUM})\s+({_NUM})\s*Total em Aberto")


def ler_cpr(conteudo: bytes) -> dict:
    return interpretar_cpr(_extrair_linhas(conteudo))


def interpretar_cpr(linhas: list[str]) -> dict:
    fornecedores: list[FornecedorCpr] = []
    cnpj_atual = ""
    titulos = 0
    data_base = ""
    total_geral: Optional[int] = None

    for linha in linhas:
        if not data_base:
            m = re.search(r"(\d{2}/\d{2}/\d{4})", linha)
            if m and "Data Base" in linha:
                data_base = m.group(1)

        m = _RE_CNPJ.search(linha)
        if m:
            cnpj_atual = m.group(1)
            titulos = 0
            continue

        if _RE_TITULO.search(linha):
            titulos += 1

        m = _RE_CPR_TOTAL.match(linha)
        if m:
            saldo, original, nome, codigo = m.groups()
        else:
            m = _RE_CPR_TOTAL_ALT.match(linha)
            if m:
                codigo, nome, original, saldo = m.groups()
        if m:
            fornecedores.append(
                FornecedorCpr(
                    codigo=codigo,
                    nome=re.sub(r"\s+", " ", nome).strip(),
                    cnpj=cnpj_atual,
                    valor_original=_valor_centavos(original),
                    saldo=_valor_centavos(saldo),
                    titulos=titulos,
                )
            )
            cnpj_atual = ""
            titulos = 0
            continue

        m = _RE_TOTAL_GERAL.search(linha)
        if m:
            total_geral = _valor_centavos(m.group(1))

    if not fornecedores:
        raise PdfInvalido(
            "Nenhum fornecedor foi reconhecido no CPR. Verifique se o PDF é o relatório 'Saldo do contas a pagar'."
        )

    return {
        "data_base": data_base,
        "total_geral": total_geral if total_geral is not None else sum(f.saldo for f in fornecedores),
        "fornecedores": fornecedores,
    }


# ---------------------------------------------------------------------------
# Cruzamento
# ---------------------------------------------------------------------------

LIMIAR_NOME = 0.6


@dataclass
class ItemConferencia:
    status: str  # confere | divergente | ausente_cpr | zerado | so_cpr
    nome_balancete: Optional[str] = None
    codigo_balancete: Optional[str] = None
    classificacao: Optional[str] = None
    saldo_balancete: Optional[int] = None
    nome_cpr: Optional[str] = None
    codigo_cpr: Optional[str] = None
    cnpj: Optional[str] = None
    saldo_cpr: Optional[int] = None
    titulos: Optional[int] = None
    diferenca: Optional[int] = None
    criterio: Optional[str] = None  # nome | valor
    similaridade: Optional[float] = None
    generica: bool = False


def conferir(balancete: dict, cpr: dict) -> dict:
    contas: list[ContaBalancete] = balancete["contas"]
    fornecedores: list[FornecedorCpr] = cpr["fornecedores"]

    # 1) Pareamento por nome (com bônus quando o saldo bate)
    candidatos: list[tuple[float, float, int, int]] = []
    for i, c in enumerate(contas):
        for j, f in enumerate(fornecedores):
            sim = similaridade(c.nome, f.nome)
            if sim >= LIMIAR_NOME:
                bonus = 0.5 if c.saldo_atual == f.saldo else 0.0
                candidatos.append((sim + bonus, sim, i, j))
    candidatos.sort(key=lambda x: (-x[0], x[2], x[3]))

    par_conta: dict[int, tuple[int, str, float]] = {}
    usados_cpr: set[int] = set()
    for _, sim, i, j in candidatos:
        if i in par_conta or j in usados_cpr:
            continue
        par_conta[i] = (j, "nome", sim)
        usados_cpr.add(j)

    # 2) Pareamento por valor idêntico (ex.: razão social alterada DURATEX -> DEXCO)
    for i, c in enumerate(contas):
        if i in par_conta or c.saldo_atual == 0 or c.generica:
            continue
        mesmos = [
            j for j, f in enumerate(fornecedores)
            if j not in usados_cpr and f.saldo == c.saldo_atual
        ]
        outras_contas = [
            k for k, o in enumerate(contas)
            if k != i and k not in par_conta and o.saldo_atual == c.saldo_atual
        ]
        if len(mesmos) == 1 and not outras_contas:
            j = mesmos[0]
            par_conta[i] = (j, "valor", similaridade(c.nome, fornecedores[j].nome))
            usados_cpr.add(j)

    itens: list[ItemConferencia] = []
    for i, c in enumerate(contas):
        item = ItemConferencia(
            status="",
            nome_balancete=c.nome,
            codigo_balancete=c.codigo,
            classificacao=c.classificacao,
            saldo_balancete=c.saldo_atual,
            generica=c.generica,
        )
        if i in par_conta:
            j, criterio, sim = par_conta[i]
            f = fornecedores[j]
            item.nome_cpr = f.nome
            item.codigo_cpr = f.codigo
            item.cnpj = f.cnpj
            item.saldo_cpr = f.saldo
            item.titulos = f.titulos
            item.diferenca = c.saldo_atual - f.saldo
            item.criterio = criterio
            item.similaridade = round(sim, 2)
            item.status = "confere" if item.diferenca == 0 else "divergente"
        else:
            item.status = "zerado" if c.saldo_atual == 0 else "ausente_cpr"
        itens.append(item)

    for j, f in enumerate(fornecedores):
        if j in usados_cpr:
            continue
        itens.append(
            ItemConferencia(
                status="so_cpr",
                nome_cpr=f.nome,
                codigo_cpr=f.codigo,
                cnpj=f.cnpj,
                saldo_cpr=f.saldo,
                titulos=f.titulos,
                diferenca=-f.saldo,
            )
        )

    ordem = {"divergente": 0, "ausente_cpr": 1, "so_cpr": 2, "confere": 3, "zerado": 4}
    itens.sort(key=lambda it: (ordem[it.status], normalizar_nome(it.nome_balancete or it.nome_cpr or "")))

    def _resumo(status: str, campo: str) -> dict:
        sel = [it for it in itens if it.status == status]
        return {"qtd": len(sel), "valor": sum(getattr(it, campo) or 0 for it in sel)}

    total_balancete_analiticas = sum(c.saldo_atual for c in contas)
    return {
        "balancete": {
            "empresa": balancete["empresa"],
            "periodo": balancete["periodo"],
            "total_grupo": balancete["total_grupo"],
            "total_analiticas": total_balancete_analiticas,
            "qtd_contas": len(contas),
        },
        "cpr": {
            "data_base": cpr["data_base"],
            "total_geral": cpr["total_geral"],
            "qtd_fornecedores": len(fornecedores),
        },
        "resumo": {
            "confere": _resumo("confere", "saldo_balancete"),
            "divergente": _resumo("divergente", "diferenca"),
            "ausente_cpr": _resumo("ausente_cpr", "saldo_balancete"),
            "so_cpr": _resumo("so_cpr", "saldo_cpr"),
            "zerado": _resumo("zerado", "saldo_balancete"),
            "diferenca_total": total_balancete_analiticas - cpr["total_geral"],
        },
        "itens": [asdict(it) for it in itens],
    }


def conferir_pdfs(balancete_pdf: bytes, cpr_pdf: bytes) -> dict:
    return conferir(ler_balancete(balancete_pdf), ler_cpr(cpr_pdf))
