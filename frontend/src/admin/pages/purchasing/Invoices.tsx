import { useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { type XmlImportResult, uploadPurchaseXml, useAdminApi } from '../../api';
import { Badge, Btn, Card, EmptyState, ErrorBox, fmt, Loading, PageHeader, useAdmin } from '../../ui';
import InvoiceReview from './InvoiceReview';
import { type InvoiceList, invoiceTone } from './types';

/** Compras › Notas fiscais: importar XML de NF-e de compra, histórico e abertura da conferência. */
export default function Invoices() {
  const { me, toast } = useAdmin();
  const [params, setParams] = useSearchParams();
  const [status, setStatus] = useState('');
  const [supplier, setSupplier] = useState('');
  const [q, setQ] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<XmlImportResult[] | null>(null);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const qs = new URLSearchParams({ status, supplier, q, from, to });
  const { data, error, loading, reload } = useAdminApi<InvoiceList>(`/admin/purchasing/invoices/?${qs.toString()}`);
  const openId = Number(params.get('nota')) || null;
  const open = (id: number | null) => {
    const next = new URLSearchParams(params);
    if (id) next.set('nota', String(id)); else next.delete('nota');
    setParams(next, { replace: true });
  };

  const send = async (files: File[]) => {
    const xml = files.filter((f) => /\.(xml|pdf)$/i.test(f.name) || f.type.includes('xml') || f.type === 'application/pdf');
    if (!xml.length) { toast('Escolha o XML ou o PDF (DANFE) da NF-e.', 'error'); return; }
    setBusy(true);
    try {
      const res = await uploadPurchaseXml(xml);
      setResults(res);
      reload();
      const ok = res.filter((r) => r.ok);
      if (ok.length === 1 && res.length === 1 && ok[0].invoice_id) open(ok[0].invoice_id);
      else if (ok.length) toast(`${ok.length} nota(s) importada(s). Abra cada uma para conferir.`);
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Não foi possível importar.', 'error');
    } finally {
      setBusy(false);
      if (input.current) input.current.value = '';
    }
  };

  const canImport = !!data?.can_import;
  return (
    <div className="adm-purchasing">
      <PageHeader title="Notas fiscais de compra"
        subtitle="Importe o XML ou o PDF (DANFE) da NF-e do fornecedor. A nota passa por conferência antes de mexer em produto, custo, estoque ou preço." />

      {canImport && (
        <Card className="adm-section">
          <div className={`adm-dropzone ${drag ? 'is-over' : ''}`}
            onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); send(Array.from(e.dataTransfer.files)); }}>
            <strong>Arraste aqui o XML ou o PDF da NF-e</strong>
            <span className="adm-muted">ou</span>
            <Btn variant="primary" busy={busy} onClick={() => input.current?.click()}>Escolher arquivos</Btn>
            <input ref={input} type="file" accept=".xml,.pdf,text/xml,application/xml,application/pdf" multiple hidden
              onChange={(e) => send(Array.from(e.target.files || []))} />
            <small className="adm-muted">
              Até 20 arquivos por vez (XML até 3 MB, PDF até 10 MB). Prefira o XML: o PDF nem sempre traz EAN e lotes, e não traz todos os impostos de cada item, e a leitura dele precisa de conferência. Só notas modelo 55 emitidas para o CNPJ da PetVila
              {data?.company_document ? ` (${data.company_document.replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, '$1.$2.$3/$4-$5')})` : ''}.
              A mesma chave não entra duas vezes.
            </small>
          </div>
          {!data?.company_document && data && (
            <div className="adm-callout adm-callout--warn" style={{ marginTop: '0.75rem' }}>
              O CNPJ da empresa não está cadastrado em Configurações › Operação e integrações › Nota fiscal. Sem ele a importação é recusada.
            </div>
          )}
          {results && (
            <div className="adm-table-wrap" style={{ marginTop: '0.75rem' }}>
              <table className="adm-table">
                <thead><tr><th>Arquivo</th><th>Resultado</th><th /></tr></thead>
                <tbody>{results.map((r, i) => (
                  <tr key={`${r.file}-${i}`}>
                    <td>{r.file}</td>
                    <td>{r.ok ? <Badge tone="ok">Importada{r.number ? ` · NF-e ${r.number}` : ''}</Badge>
                      : <span className="adm-neg">{r.error || 'Falhou'}</span>}</td>
                    <td className="r">{r.invoice_id ? <Btn size="sm" onClick={() => open(r.invoice_id!)}>Abrir</Btn> : null}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      <div className="adm-row adm-section" style={{ flexWrap: 'wrap' }}>
        <input className="adm-search" type="search" placeholder="Número, chave ou fornecedor" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Situação">
          <option value="">Todas, menos canceladas</option>
          <option value="all">Todas, com canceladas</option>
          {data?.statuses.map((s) => <option key={s.value} value={s.value}>{s.label}{data.status_counts[s.value] ? ` (${data.status_counts[s.value]})` : ''}</option>)}
        </select>
        <select value={supplier} onChange={(e) => setSupplier(e.target.value)} aria-label="Fornecedor">
          <option value="">Todos os fornecedores</option>
          {data?.suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
        <label className="adm-row">De <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label className="adm-row">até <input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
      </div>

      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : !data.invoices.length ? (
          <EmptyState title="Nenhuma nota por aqui">Importe o primeiro XML ou PDF acima. Ele fica guardado em área privada, nunca na loja.</EmptyState>
        ) : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="adm-table">
              <thead><tr><th>NF-e</th><th>Fornecedor</th><th>Emissão</th><th className="r">Itens</th><th className="r">Total</th><th>Situação</th><th>Importada por</th></tr></thead>
              <tbody>{data.invoices.map((i) => (
                <tr key={i.id} className="adm-tr-link" onClick={() => open(i.id)}>
                  <td><span className="adm-cell-title">{i.number ? `${i.number}${i.series ? `/${i.series}` : ''}` : '—'}</span>
                    <span className="adm-cell-sub adm-code">{i.access_key ? `${i.access_key.slice(0, 4)}…${i.access_key.slice(-6)}` : ''}</span></td>
                  <td><span className="adm-cell-title">{i.supplier || '—'}</span>
                    {!i.supplier_id && i.supplier_cnpj && <span className="adm-cell-sub">fornecedor ainda não cadastrado</span>}</td>
                  <td>{fmt.date(i.issued_at)}</td>
                  <td className="r">{i.items ?? '—'}</td>
                  <td className="r adm-num">{fmt.money(i.total_cents)}</td>
                  <td><Badge tone={invoiceTone(i.status)}>{i.status_label}</Badge>
                    {i.status === 'error' && i.error && <span className="adm-cell-sub adm-neg">{i.error.slice(0, 90)}</span>}
                    {i.source === 'pdf' && <span className="adm-cell-sub"><Badge>PDF</Badge></span>}
                    {i.warnings > 0 && i.status !== 'error' && <span className="adm-cell-sub">{i.warnings} aviso(s)</span>}</td>
                  <td><span className="adm-cell-sub">{i.imported_by}<br />{fmt.date(i.created_at)}</span></td>
                </tr>))}</tbody>
            </table>
          </div>
        )}
      </Card>
      {me && openId && <InvoiceReview id={openId} onClose={() => { open(null); reload(); }} />}
    </div>
  );
}
