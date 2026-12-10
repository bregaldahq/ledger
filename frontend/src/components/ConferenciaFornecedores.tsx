import React, { useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  ArrowLeftRight,
  CheckCircle2,
  Download,
  FileText,
  Loader2,
  Search,
  UploadCloud,
  X,
} from 'lucide-react';
import type { ConferenciaFornecedoresData, StatusFornecedor } from '../types';
import { formatarMoeda } from '../types';
import { baixarBlob, conferirFornecedores, SessaoExpiradaError } from '../lib/api';

interface Props {
  onSessaoExpirada: () => void;
}

type Filtro = 'todos' | 'presentes' | StatusFornecedor;

const STATUS_INFO: Record<StatusFornecedor, { rotulo: string; classe: string; descricao: string }> = {
  confere: { rotulo: 'Confere', classe: 'badge-sucesso', descricao: 'Presente no CPR com o mesmo saldo' },
  divergente: { rotulo: 'Divergente', classe: 'badge-ambiguo', descricao: 'Presente no CPR, mas com saldo diferente' },
  ausente_cpr: { rotulo: 'Ausente no CPR', classe: 'badge-aberto', descricao: 'Tem saldo no balancete e não aparece no CPR' },
  so_cpr: { rotulo: 'Só no CPR', classe: 'badge-sem-par', descricao: 'Aparece no CPR sem conta correspondente no balancete' },
  zerado: { rotulo: 'Zerado', classe: 'badge', descricao: 'Saldo zero no balancete e fora do CPR (esperado)' },
};

// ---------------------------------------------------------------------------
// Upload
// ---------------------------------------------------------------------------

const CaixaPdf: React.FC<{
  titulo: string;
  subtitulo: string;
  arquivo: File | null;
  onArquivo: (f: File | null) => void;
  desabilitado: boolean;
}> = ({ titulo, subtitulo, arquivo, onArquivo, desabilitado }) => {
  const inputRef = useRef<HTMLInputElement>(null);
  const [arrastando, setArrastando] = useState(false);

  const aceitar = (f: File | undefined) => {
    if (!f) return;
    if (!f.name.toLowerCase().endsWith('.pdf')) {
      alert('Selecione um arquivo PDF.');
      return;
    }
    onArquivo(f);
  };

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => !desabilitado && inputRef.current?.click()}
      onKeyDown={(e) => {
        if ((e.key === 'Enter' || e.key === ' ') && !desabilitado) inputRef.current?.click();
      }}
      onDragOver={(e) => {
        e.preventDefault();
        if (!desabilitado) setArrastando(true);
      }}
      onDragLeave={() => setArrastando(false)}
      onDrop={(e) => {
        e.preventDefault();
        setArrastando(false);
        if (!desabilitado) aceitar(e.dataTransfer.files?.[0]);
      }}
      style={{
        flex: '1 1 280px',
        backgroundColor: arrastando ? 'var(--purple-subtle)' : 'var(--bg-surface)',
        border: arquivo
          ? '2px solid var(--green-border)'
          : arrastando
          ? '2px dashed var(--purple)'
          : '2px dashed color-mix(in srgb, var(--purple) 30%, transparent)',
        borderRadius: 'var(--radius-card)',
        padding: '1.75rem 1.5rem',
        textAlign: 'center',
        cursor: desabilitado ? 'wait' : 'pointer',
        transition: 'all 0.15s ease',
        minHeight: '190px',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        gap: '0.6rem',
      }}
    >
      <input
        ref={inputRef}
        type="file"
        accept=".pdf,application/pdf"
        style={{ display: 'none' }}
        onChange={(e) => {
          aceitar(e.target.files?.[0]);
          e.target.value = '';
        }}
      />
      <span className="technical-label">{titulo}</span>
      {arquivo ? (
        <>
          <CheckCircle2 size={30} color="var(--green-hover)" />
          <span
            style={{ fontWeight: 600, fontSize: '0.9rem', wordBreak: 'break-all', color: 'var(--ink)' }}
            title={arquivo.name}
          >
            {arquivo.name}
          </span>
          <button
            type="button"
            className="btn-secondary"
            style={{ padding: '0.25rem 0.6rem', minHeight: '28px', fontSize: '0.75rem' }}
            onClick={(e) => {
              e.stopPropagation();
              onArquivo(null);
            }}
            disabled={desabilitado}
          >
            <X size={12} /> Remover
          </button>
        </>
      ) : (
        <>
          <UploadCloud size={30} color="var(--purple)" />
          <span style={{ fontWeight: 600, fontSize: '0.95rem', color: 'var(--ink)' }}>
            Arraste o PDF ou clique para selecionar
          </span>
          <span style={{ fontSize: '0.8rem', color: 'var(--text-secondary)' }}>{subtitulo}</span>
        </>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Resultado
// ---------------------------------------------------------------------------

const Metrica: React.FC<{
  rotulo: string;
  qtd?: number;
  valor: number;
  cor: string;
  ativo?: boolean;
  onClick?: () => void;
}> = ({ rotulo, qtd, valor, cor, ativo, onClick }) => (
  <button
    type="button"
    onClick={onClick}
    disabled={!onClick}
    style={{
      flex: '1 1 160px',
      textAlign: 'left',
      backgroundColor: 'var(--bg-surface)',
      border: `1px solid ${ativo ? cor : 'var(--border-subtle)'}`,
      boxShadow: ativo ? `inset 0 0 0 1px ${cor}` : 'none',
      borderRadius: 'var(--radius-card)',
      padding: '0.9rem 1rem',
      cursor: onClick ? 'pointer' : 'default',
      borderTop: `3px solid ${cor}`,
    }}
  >
    <div className="technical-label" style={{ marginBottom: '0.35rem' }}>
      {rotulo}
    </div>
    {qtd !== undefined && (
      <div style={{ fontSize: '1.5rem', fontWeight: 700, color: 'var(--ink)', lineHeight: 1.1 }}>{qtd}</div>
    )}
    <div className="font-mono tabular-nums" style={{ fontSize: '0.8rem', color: 'var(--text-secondary)' }}>
      {formatarMoeda(valor)}
    </div>
  </button>
);

function gerarCsv(dados: ConferenciaFornecedoresData): Blob {
  const num = (v: number | null) => (v === null ? '' : (v / 100).toFixed(2).replace('.', ','));
  const txt = (v: string | null) => `"${(v ?? '').replace(/"/g, '""')}"`;
  const linhas = [
    [
      'Status',
      'Conta_Balancete',
      'Classificacao',
      'Fornecedor_Balancete',
      'Saldo_Balancete',
      'Codigo_CPR',
      'Fornecedor_CPR',
      'CNPJ',
      'Saldo_CPR',
      'Diferenca',
      'Criterio',
    ].join(';'),
  ];
  for (const it of dados.itens) {
    linhas.push(
      [
        STATUS_INFO[it.status].rotulo,
        it.codigo_balancete ?? '',
        it.classificacao ?? '',
        txt(it.nome_balancete),
        num(it.saldo_balancete),
        it.codigo_cpr ?? '',
        txt(it.nome_cpr),
        it.cnpj ?? '',
        num(it.saldo_cpr),
        num(it.diferenca),
        it.criterio ?? '',
      ].join(';')
    );
  }
  return new Blob(['﻿' + linhas.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
}

export const ConferenciaFornecedores: React.FC<Props> = ({ onSessaoExpirada }) => {
  const [balancete, setBalancete] = useState<File | null>(null);
  const [cpr, setCpr] = useState<File | null>(null);
  const [carregando, setCarregando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const [dados, setDados] = useState<ConferenciaFornecedoresData | null>(null);
  const [filtro, setFiltro] = useState<Filtro>('todos');
  const [busca, setBusca] = useState('');

  const conferir = async () => {
    if (!balancete || !cpr) return;
    setCarregando(true);
    setErro(null);
    try {
      const resultado = await conferirFornecedores(balancete, cpr);
      setDados(resultado);
      setFiltro('todos');
      setBusca('');
    } catch (err) {
      if (err instanceof SessaoExpiradaError) {
        onSessaoExpirada();
        return;
      }
      setErro(err instanceof Error ? err.message : 'Falha ao conferir fornecedores.');
    } finally {
      setCarregando(false);
    }
  };

  const itensFiltrados = useMemo(() => {
    if (!dados) return [];
    const termo = busca.trim().toLowerCase();
    return dados.itens.filter((it) => {
      if (filtro === 'todos') {
        if (it.status === 'zerado') return false;
      } else if (filtro === 'presentes') {
        if (it.status !== 'confere' && it.status !== 'divergente') return false;
      } else if (it.status !== filtro) {
        return false;
      }
      if (!termo) return true;
      return [it.nome_balancete, it.nome_cpr, it.cnpj, it.codigo_balancete, it.codigo_cpr]
        .filter(Boolean)
        .some((v) => (v as string).toLowerCase().includes(termo));
    });
  }, [dados, filtro, busca]);

  // ---------------- Tela de upload ----------------
  if (!dados) {
    return (
      <div style={{ width: '100%', maxWidth: '860px', margin: '0 auto', padding: 'var(--space-4) 0' }}>
        <h1 style={{ fontSize: 'var(--type-h3)', fontWeight: 700, color: 'var(--ink)', marginBottom: '0.35rem' }}>
          Fornecedores: Balancete × Contas a Pagar
        </h1>
        <p style={{ color: 'var(--text-secondary)', fontSize: '0.92rem', marginBottom: 'var(--space-3)' }}>
          Envie o balancete e o relatório de saldo do contas a pagar (CPR). O Ledger separa as contas do grupo
          FORNECEDORES do balancete e mostra quais aparecem no CPR, se os saldos batem e quais estão faltando.
        </p>

        {erro && (
          <div
            className="animate-fade-in"
            style={{
              marginBottom: 'var(--space-3)',
              backgroundColor: '#FEF2F2',
              border: '1px solid var(--red-border)',
              borderRadius: 'var(--radius-card)',
              padding: '1rem 1.25rem',
              display: 'flex',
              gap: '0.75rem',
              alignItems: 'flex-start',
              color: '#7F1D1D',
              fontSize: '0.875rem',
            }}
          >
            <AlertCircle size={20} color="var(--red-lapis)" style={{ flexShrink: 0 }} />
            <span>{erro}</span>
          </div>
        )}

        <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
          <CaixaPdf
            titulo="1 · Balancete"
            subtitulo="Balancete do período em PDF (com o grupo FORNECEDORES)"
            arquivo={balancete}
            onArquivo={setBalancete}
            desabilitado={carregando}
          />
          <CaixaPdf
            titulo="2 · CPR / Contas a pagar"
            subtitulo="Relatório “Saldo do contas a pagar” em PDF"
            arquivo={cpr}
            onArquivo={setCpr}
            desabilitado={carregando}
          />
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 'var(--space-3)' }}>
          <button type="button" className="btn-primary" onClick={conferir} disabled={!balancete || !cpr || carregando}>
            {carregando ? <Loader2 size={16} className="animate-spin" /> : <ArrowLeftRight size={16} />}
            {carregando ? 'Conferindo fornecedores...' : 'Conferir fornecedores'}
          </button>
        </div>
      </div>
    );
  }

  // ---------------- Tela de resultado ----------------
  const { resumo } = dados;
  const filtros: { chave: Filtro; rotulo: string; qtd: number }[] = [
    { chave: 'todos', rotulo: 'Com saldo', qtd: dados.itens.length - resumo.zerado.qtd },
    { chave: 'presentes', rotulo: 'Presentes no CPR', qtd: resumo.confere.qtd + resumo.divergente.qtd },
    { chave: 'divergente', rotulo: 'Divergentes', qtd: resumo.divergente.qtd },
    { chave: 'ausente_cpr', rotulo: 'Ausentes no CPR', qtd: resumo.ausente_cpr.qtd },
    { chave: 'so_cpr', rotulo: 'Só no CPR', qtd: resumo.so_cpr.qtd },
    { chave: 'zerado', rotulo: 'Zerados', qtd: resumo.zerado.qtd },
  ];

  return (
    <div className="animate-fade-in" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      {/* Cabeçalho */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: '1rem' }}>
        <div>
          <div className="technical-label">Fornecedores · Balancete × CPR</div>
          <h1 style={{ fontSize: 'var(--type-h3)', fontWeight: 700, color: 'var(--ink)' }}>
            {dados.balancete.empresa || 'Conferência de fornecedores'}
          </h1>
          <div style={{ fontSize: '0.8rem', color: 'var(--text-secondary)', display: 'flex', gap: '1rem', flexWrap: 'wrap' }}>
            <span>
              <FileText size={12} style={{ display: 'inline', verticalAlign: '-2px' }} /> {dados.arquivos.balancete}
              {dados.balancete.periodo && ` (${dados.balancete.periodo})`}
            </span>
            <span>
              <FileText size={12} style={{ display: 'inline', verticalAlign: '-2px' }} /> {dados.arquivos.cpr}
              {dados.cpr.data_base && ` (base ${dados.cpr.data_base})`}
            </span>
          </div>
        </div>
        <div style={{ display: 'flex', gap: '0.5rem' }}>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => {
              const base = (dados.balancete.empresa || 'fornecedores').replace(/[^\w-]+/g, '_');
              baixarBlob(gerarCsv(dados), `conferencia_fornecedores_${base}.csv`);
            }}
          >
            <Download size={15} /> Exportar CSV
          </button>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => {
              setDados(null);
              setBalancete(null);
              setCpr(null);
            }}
          >
            <ArrowLeftRight size={15} color="var(--purple)" /> Nova conferência
          </button>
        </div>
      </div>

      {/* Totais */}
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          gap: '1.5rem',
          backgroundColor: 'var(--bg-surface)',
          border: '1px solid var(--border-subtle)',
          borderRadius: 'var(--radius-card)',
          padding: '1rem 1.25rem',
        }}
      >
        {[
          ['Fornecedores no balancete', dados.balancete.total_analiticas, `${dados.balancete.qtd_contas} contas`],
          ['Total do CPR', dados.cpr.total_geral, `${dados.cpr.qtd_fornecedores} fornecedores`],
          ['Diferença', resumo.diferenca_total, 'balancete − CPR'],
        ].map(([rotulo, valor, extra]) => (
          <div key={rotulo as string} style={{ minWidth: '180px' }}>
            <div className="technical-label">{rotulo}</div>
            <div
              className="font-mono tabular-nums"
              style={{
                fontSize: '1.15rem',
                fontWeight: 700,
                color: rotulo === 'Diferença' && valor !== 0 ? 'var(--red-lapis)' : 'var(--ink)',
              }}
            >
              {formatarMoeda(valor as number)}
            </div>
            <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>{extra}</div>
          </div>
        ))}
        {dados.balancete.total_analiticas !== dados.balancete.total_grupo && (
          <div style={{ fontSize: '0.75rem', color: 'var(--amber-text)', alignSelf: 'center' }}>
            Atenção: a soma das contas ({formatarMoeda(dados.balancete.total_analiticas)}) difere do total do grupo
            FORNECEDORES ({formatarMoeda(dados.balancete.total_grupo)}).
          </div>
        )}
      </div>

      {/* Métricas por status */}
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.75rem' }}>
        <Metrica rotulo="Conferem" qtd={resumo.confere.qtd} valor={resumo.confere.valor} cor="var(--green)" ativo={filtro === 'confere'} onClick={() => setFiltro('confere')} />
        <Metrica rotulo="Divergentes (dif.)" qtd={resumo.divergente.qtd} valor={resumo.divergente.valor} cor="var(--amber)" ativo={filtro === 'divergente'} onClick={() => setFiltro('divergente')} />
        <Metrica rotulo="Ausentes no CPR" qtd={resumo.ausente_cpr.qtd} valor={resumo.ausente_cpr.valor} cor="var(--red-lapis)" ativo={filtro === 'ausente_cpr'} onClick={() => setFiltro('ausente_cpr')} />
        <Metrica rotulo="Só no CPR" qtd={resumo.so_cpr.qtd} valor={resumo.so_cpr.valor} cor="var(--blue-lapis)" ativo={filtro === 'so_cpr'} onClick={() => setFiltro('so_cpr')} />
      </div>

      {/* Filtros e busca */}
      <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: '0.75rem', alignItems: 'center' }}>
        <div role="tablist" style={{ display: 'flex', flexWrap: 'wrap', gap: '0.35rem' }}>
          {filtros.map((f) => (
            <button
              key={f.chave}
              type="button"
              role="tab"
              aria-selected={filtro === f.chave}
              onClick={() => setFiltro(f.chave)}
              style={{
                padding: '0.35rem 0.75rem',
                borderRadius: 'var(--radius-control)',
                fontSize: '0.8125rem',
                fontWeight: filtro === f.chave ? 600 : 500,
                backgroundColor: filtro === f.chave ? 'var(--purple)' : 'var(--bg-surface)',
                color: filtro === f.chave ? 'var(--cream)' : 'var(--text-primary)',
                border: `1px solid ${filtro === f.chave ? 'var(--purple)' : 'var(--border-subtle)'}`,
              }}
            >
              {f.rotulo} <span className="font-mono" style={{ opacity: 0.75 }}>{f.qtd}</span>
            </button>
          ))}
        </div>
        <label style={{ position: 'relative', display: 'flex', alignItems: 'center' }}>
          <Search size={14} style={{ position: 'absolute', left: '0.6rem', color: 'var(--text-muted)' }} />
          <input
            type="search"
            placeholder="Buscar fornecedor ou CNPJ"
            value={busca}
            onChange={(e) => setBusca(e.target.value)}
            style={{
              padding: '0.45rem 0.75rem 0.45rem 2rem',
              border: '1px solid var(--border-strong)',
              borderRadius: 'var(--radius-control)',
              minWidth: '260px',
              backgroundColor: 'var(--bg-surface)',
            }}
          />
        </label>
      </div>

      {/* Tabela */}
      <div
        style={{
          backgroundColor: 'var(--bg-surface)',
          border: '1px solid var(--border-subtle)',
          borderRadius: 'var(--radius-card)',
          overflowX: 'auto',
        }}
      >
        <table style={{ fontSize: '0.8125rem' }}>
          <thead>
            <tr style={{ backgroundColor: 'var(--bg-surface-subtle)', textAlign: 'left' }}>
              {['Status', 'Fornecedor no balancete', 'Fornecedor no CPR', 'Saldo balancete', 'Saldo CPR', 'Diferença'].map((h, i) => (
                <th
                  key={h}
                  className="technical-label"
                  style={{ padding: '0.65rem 0.85rem', textAlign: i >= 3 ? 'right' : 'left', whiteSpace: 'nowrap' }}
                >
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {itensFiltrados.length === 0 && (
              <tr>
                <td colSpan={6} style={{ padding: '2rem', textAlign: 'center', color: 'var(--text-muted)' }}>
                  Nenhum fornecedor neste filtro.
                </td>
              </tr>
            )}
            {itensFiltrados.map((it, idx) => {
              const info = STATUS_INFO[it.status];
              return (
                <tr key={`${it.codigo_balancete ?? ''}-${it.codigo_cpr ?? ''}-${idx}`} style={{ borderTop: '1px solid var(--border-subtle)' }}>
                  <td style={{ padding: '0.6rem 0.85rem', whiteSpace: 'nowrap' }}>
                    <span className={`badge ${info.classe}`} title={info.descricao}>
                      {info.rotulo}
                    </span>
                  </td>
                  <td style={{ padding: '0.6rem 0.85rem' }}>
                    {it.nome_balancete ? (
                      <>
                        <div style={{ fontWeight: 600, color: 'var(--ink)' }}>{it.nome_balancete}</div>
                        <div className="font-mono" style={{ fontSize: '0.7rem', color: 'var(--text-muted)' }}>
                          {it.codigo_balancete} · {it.classificacao}
                          {it.generica && ' · conta genérica'}
                        </div>
                      </>
                    ) : (
                      <span style={{ color: 'var(--text-muted)' }}>—</span>
                    )}
                  </td>
                  <td style={{ padding: '0.6rem 0.85rem' }}>
                    {it.nome_cpr ? (
                      <>
                        <div style={{ fontWeight: 500, color: 'var(--ink)' }}>{it.nome_cpr}</div>
                        <div className="font-mono" style={{ fontSize: '0.7rem', color: 'var(--text-muted)' }}>
                          cód. {it.codigo_cpr}
                          {it.cnpj && ` · ${it.cnpj}`}
                          {it.criterio === 'valor' && ' · vinculado pelo valor'}
                        </div>
                      </>
                    ) : (
                      <span style={{ color: 'var(--text-muted)' }}>não consta</span>
                    )}
                  </td>
                  <td className="font-mono tabular-nums" style={{ padding: '0.6rem 0.85rem', textAlign: 'right', whiteSpace: 'nowrap' }}>
                    {formatarMoeda(it.saldo_balancete)}
                  </td>
                  <td className="font-mono tabular-nums" style={{ padding: '0.6rem 0.85rem', textAlign: 'right', whiteSpace: 'nowrap' }}>
                    {formatarMoeda(it.saldo_cpr)}
                  </td>
                  <td
                    className="font-mono tabular-nums"
                    style={{
                      padding: '0.6rem 0.85rem',
                      textAlign: 'right',
                      whiteSpace: 'nowrap',
                      fontWeight: 600,
                      color: it.diferenca ? 'var(--red-lapis)' : 'var(--text-muted)',
                    }}
                  >
                    {it.diferenca === null ? '—' : formatarMoeda(it.diferenca)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
        Exibindo {itensFiltrados.length} de {dados.itens.length} linhas. Saldos credores positivos; diferença =
        balancete − CPR.
      </p>
    </div>
  );
};
