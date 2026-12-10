from fastapi.testclient import TestClient

from backend import fornecedores as f
from backend.api import app

AUTH_HEADERS = {"Authorization": "Bearer dev-token-contador@bregalda.com.br"}

# Linhas no layout em que o pypdf extrai o balancete Domínio:
# "<cod> <classif> <saldo_atual><saldo_anterior> <debito> <credito><descricao>"
BALANCETE = [
    "EMPRESA TESTE LTDA",
    "Empresa:",
    "Período: 01/10/2026 - 31/10/2026",
    "382 2.1.1 900,00C900,00C 0,00 0,00EMPRÉSTIMOS E FINANCIAMENTOS",
    "1013 2.1.10.100.8 900,00C900,00C 0,00 0,00BANCO X EMPRESTIMO",
    "164 2.1.3 1.369,00C1.000,00C 500,00 885,00FORNECEDORES",
    "165 2.1.30.1 1.369,00C1.000,00C 500,00 885,00FORNECEDORES",
    "1 2.1.30.100.10 500,00C0,00 0,00 500,00ACME PECAS LTDA",
    "2 2.1.30.100.10 300,00C200,00C 200,00 300,00BETA INDUSTRIA DE PLASTICOS LTDA",
    "3 2.1.30.100.11 0,00300,00C 300,00 0,00GAMA COMERCIO LTDA",
    "4 2.1.30.100.12 77,00C0,00 0,00 77,00DEXCO SA",
    "5 2.1.30.100.1 500,00C500,00C 0,00 0,00DUPLICATAS A PAGAR",
    "6 2.1.30.100.13 8,00D0,00 8,00 0,00DELTA FERRAGENS LTDA",
    "169 2.1.4 10,00C0,00 0,00 10,00OBRIGAÇÕES TRIBUTÁRIAS",
    "227 2.2.10.2 0,000,00 0,00 0,00FORNECEDORES",
    "1014 2.2.10.200.001 999,00C999,00C 0,00 0,00BCO EXTERIOR",
]

CPR = [
    "Data Base Relatório: 31/10/2026",
    "CPF/CNPJ: 11.111.111/0001-11Fornecedor",
    "R$  500,00  500,0019/10/202613/11/20261E- 1",
    " 500,00 500,00Total Fornecedor: ACME PECAS LTDA. 10",
    "CPF/CNPJ: 22.222.222/0001-22Fornecedor",
    "R$  250,00  250,0019/10/202613/11/20261E- 2",
    " 250,00 250,00Total Fornecedor: BETA IND. DE PLASTICOS LTDA 20",
    "CPF/CNPJ: 33.333.333/0001-33Fornecedor",
    " 77,00 77,00Total Fornecedor: DURATEX S.A. 30",
    "CPF/CNPJ: 44.444.444/0001-44Fornecedor",
    " 40,00 40,00Total Fornecedor: OMEGA PLASTICOS INDUSTRIA LTDA 40",
    " 867,00 867,00Total em Aberto em: 31/10/2026",
]


def _por_nome(resultado):
    return {(it["nome_balancete"] or it["nome_cpr"]): it for it in resultado["itens"]}


def test_valor_centavos():
    assert f._valor_centavos("1.234,56C") == 123456
    assert f._valor_centavos("8,00D") == -800
    assert f._valor_centavos("0,00") == 0


def test_balancete_pega_apenas_analiticas_de_fornecedores():
    bal = f.interpretar_balancete(BALANCETE)
    nomes = [c.nome for c in bal["contas"]]
    assert nomes == [
        "ACME PECAS LTDA",
        "BETA INDUSTRIA DE PLASTICOS LTDA",
        "GAMA COMERCIO LTDA",
        "DEXCO SA",
        "DUPLICATAS A PAGAR",
        "DELTA FERRAGENS LTDA",
    ]
    assert bal["empresa"] == "EMPRESA TESTE LTDA"
    assert bal["periodo"] == "01/10/2026 a 31/10/2026"
    assert bal["total_grupo"] == 136900
    assert [c.generica for c in bal["contas"]].count(True) == 1


def test_cpr_le_totais_cnpj_e_titulos():
    cpr = f.interpretar_cpr(CPR)
    assert cpr["data_base"] == "31/10/2026"
    assert cpr["total_geral"] == 86700
    acme = cpr["fornecedores"][0]
    assert (acme.codigo, acme.nome, acme.cnpj, acme.saldo, acme.titulos) == (
        "10", "ACME PECAS LTDA.", "11.111.111/0001-11", 50000, 1,
    )


def test_similaridade_exige_termo_distintivo():
    assert f.similaridade("TRANSPORTES COLETIVOS SANTO ANTONIO LTDA", "TRANSPORTES COL. STO ANTONIO LTDA - BG") >= 0.6
    assert f.similaridade("BORTHOPLAST INDUSTRIA DO PLASTICO LTDA", "ALLPARTS INDUSTRIA DE PLASTICOS LTDA - EPP") < 0.6


def test_conferir_classifica_status():
    res = f.conferir(f.interpretar_balancete(BALANCETE), f.interpretar_cpr(CPR))
    itens = _por_nome(res)

    assert itens["ACME PECAS LTDA"]["status"] == "confere"
    assert itens["BETA INDUSTRIA DE PLASTICOS LTDA"]["status"] == "divergente"
    assert itens["BETA INDUSTRIA DE PLASTICOS LTDA"]["diferenca"] == 5000
    assert itens["DEXCO SA"]["status"] == "confere"
    assert itens["DEXCO SA"]["criterio"] == "valor"
    assert itens["GAMA COMERCIO LTDA"]["status"] == "zerado"
    assert itens["DUPLICATAS A PAGAR"]["status"] == "ausente_cpr"
    assert itens["DUPLICATAS A PAGAR"]["generica"] is True
    assert itens["DELTA FERRAGENS LTDA"]["status"] == "ausente_cpr"
    assert itens["OMEGA PLASTICOS INDUSTRIA LTDA"]["status"] == "so_cpr"

    assert res["resumo"]["confere"]["qtd"] == 2
    assert res["resumo"]["diferenca_total"] == 136900 - 86700


def test_endpoint_rejeita_arquivo_nao_pdf():
    client = TestClient(app)
    resp = client.post(
        "/api/conferir-fornecedores",
        headers=AUTH_HEADERS,
        files={
            "balancete": ("bal.xlsx", b"x", "application/octet-stream"),
            "cpr": ("cpr.pdf", b"%PDF", "application/pdf"),
        },
    )
    assert resp.status_code == 400


def test_endpoint_pdf_corrompido_retorna_422():
    client = TestClient(app)
    resp = client.post(
        "/api/conferir-fornecedores",
        headers=AUTH_HEADERS,
        files={
            "balancete": ("bal.pdf", b"nao e pdf", "application/pdf"),
            "cpr": ("cpr.pdf", b"nao e pdf", "application/pdf"),
        },
    )
    assert resp.status_code == 422
    assert "Balancete" in resp.json()["detail"]


def test_total_soma_grupos_de_topo_circulante_e_nao_circulante():
    linhas = BALANCETE[:-2] + [
        "227 2.2.3 100,00C0,00 0,00 100,00FORNECEDORES",
        "228 2.2.30.100.1 100,00C0,00 0,00 100,00ACME LONGO PRAZO LTDA",
    ]
    bal = f.interpretar_balancete(linhas)
    # 2.1.3 (1.369,00) + 2.2.3 (100,00); o 2.1.30.1 aninhado não é somado de novo
    assert bal["total_grupo"] == 136900 + 10000
