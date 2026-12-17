import { Fragment, useEffect, useMemo, useState } from 'react';
import { adminApi, downloadAdminFile, useAdminApi } from '../../api';
import { Badge, Btn, Drawer, ErrorBox, Field, fmt, Loading, MarginBar, MoneyInput, Tabs, useAction, useAdmin } from '../../ui';
import { ACTION_LABEL, type InvoiceDetail, type ItemRow, invoiceTone } from './types';

type Tab = 'itens' | 'custos' | 'precos' | 'boxes' | 'recebimento' | 'financeiro' | 'historico';

const bp = (v: number | null | undefined) => (v === null || v === undefined ? '—' : fmt.pct(v / 10000, 0));
const cnpj = (v: string) => v?.replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, '$1.$2.$3/$4-$5') || '';

/** Conferência da NF-e de compra: itens, custos, preços, boxes, recebimento, contas a pagar e histórico. */
export default function InvoiceReview({ id, onClose }: { id: number; onClose: () => void }) {
  const { data: loaded, error, reload } = useAdminApi<InvoiceDetail>(`/admin/purchasing/invoices/${id}/`);
  const [inv, setInv] = useState<InvoiceDetail | null>(null);
  const [tab, setTab] = useState<Tab>('itens');
  const { busy, run } = useAction();
  const [cancelText, setCancelText] = useState<string | null>(null);
  const [issued, setIssued] = useState<string | null>(null);
  useEffect(() => { if (loaded) setInv(loaded); }, [loaded]);

  const act = (verb: string, body: unknown = {}, ok?: string) =>
    run(async () => setInv(await adminApi.post<InvoiceDetail>(`/purchasing/invoices/${id}/${verb}/`, body)), ok);

  const title = inv ? `NF-e ${inv.number || '—'}${inv.series ? `/${inv.series}` : ''} · ${inv.supplier || 'fornecedor'}` : 'Nota fiscal';
  const s = inv?.summary;
  const blocking = (s?.blocking ?? 0) > 0;
  const footer = inv && (
    <>
      {inv.has_xml && <Btn size="sm" variant="ghost" onClick={() => downloadAdminFile(`/purchasing/invoices/${id}/xml/?format=xml`, 'nfe.xml')}>Baixar XML</Btn>}
      {inv.has_pdf && <Btn size="sm" variant="ghost" onClick={() => downloadAdminFile(`/purchasing/invoices/${id}/xml/?format=pdf`, 'danfe.pdf')}>Baixar PDF</Btn>}
      {inv.can.cancel && cancelText === null && (
        <Btn size="sm" variant="ghost" disabled={!!inv.can.cancel_blocker} title={inv.can.cancel_blocker || undefined}
          onClick={() => setCancelText('')}>{inv.is_locked ? 'Cancelar nota' : 'Cancelar importação'}</Btn>)}
      {inv.can.cancel && cancelText === null && inv.can.cancel_blocker && <span className="adm-muted">{inv.can.cancel_blocker}</span>}
      {inv.can.cancel && cancelText !== null && (
        <span className="adm-row"><input placeholder="Motivo" value={cancelText} onChange={(e) => setCancelText(e.target.value)} />
          <Btn size="sm" variant="danger" busy={busy} disabled={cancelText.trim().length < 3}
            onClick={() => act('cancel', { reason: cancelText }, inv.is_locked ? 'Nota cancelada' : 'Importação cancelada')}>Confirmar</Btn></span>)}
      <span className="adm-spacer" />
      {inv.can.edit && !inv.is_locked && <Btn size="sm" busy={busy} onClick={() => act('reprocess', {}, 'Nota reprocessada')}>Reprocessar</Btn>}
      {inv.can.approve && ['approved', 'partial', 'received'].includes(inv.status) && (
        <Btn size="sm" busy={busy} title="Cria em Financeiro › Preço dos produtos a proposta de preço de loja dos itens que ainda não têm uma"
          onClick={() => act('proposals', {}, 'Propostas de preço criadas em Financeiro › Preço dos produtos')}>Gerar propostas de preço</Btn>)}
      {inv.can.approve && ['imported', 'in_review'].includes(inv.status) && (
        <Btn variant="primary" busy={busy} disabled={blocking}
          title={blocking ? 'Resolva os itens com pendência bloqueante' : undefined}
          onClick={() => act('approve', {}, 'Nota aprovada. Agora registre o recebimento físico.')}>Aprovar nota</Btn>)}
    </>
  );

  return (
    <Drawer open wide xl title={title} onClose={onClose} footer={footer || undefined}>
      {error ? <ErrorBox error={error} retry={reload} /> : !inv ? <Loading /> : (
        <div className="adm-grid adm-purchasing">
          <div className="adm-row" style={{ flexWrap: 'wrap', gap: '0.5rem' }}>
            <Badge tone={invoiceTone(inv.status)}>{inv.status_label}</Badge>
            {inv.environment === '2' && <Badge tone="danger">Homologação</Badge>}
            {inv.source === 'pdf' && <Badge tone="warn">Lida do PDF</Badge>}
            <span className="adm-muted">Emissão {fmt.date(inv.issued_at)} · {fmt.money(inv.total_cents)} · chave <span className="adm-code">{inv.access_key}</span></span>
            {inv.can.edit_issued_at && (issued === null
              ? <Btn size="sm" variant="ghost" onClick={() => setIssued(inv.issued_at ? String(inv.issued_at).slice(0, 10) : '')}>
                {inv.issued_at ? 'Corrigir data de emissão' : 'Informar data de emissão'}</Btn>
              : <span className="adm-row"><input type="date" aria-label="Data de emissão" value={issued} onChange={(e) => setIssued(e.target.value)} />
                <Btn size="sm" busy={busy} disabled={!issued}
                  onClick={() => run(async () => { setInv(await adminApi.patch<InvoiceDetail>(`/purchasing/invoices/${inv.id}/`, { issued_at: issued })); setIssued(null); }, 'Data de emissão salva')}>Salvar</Btn>
                <Btn size="sm" variant="ghost" onClick={() => setIssued(null)}>Voltar</Btn></span>)}
          </div>
          {!inv.issued_at && inv.status !== 'error' && <div className="adm-callout adm-callout--warn">Nota sem data de emissão: ela entra no total "desde o início" da Central de Custos, mas em nenhum período. Informe a data acima.</div>}
          {inv.status === 'error' && <div className="adm-callout adm-callout--danger">{inv.error} {inv.can.edit && 'Corrija o que for preciso e clique em Reprocessar.'}</div>}
          {inv.warnings.length > 0 && <div className="adm-callout adm-callout--warn">{inv.warnings.map((w) => <div key={w}>{w}</div>)}</div>}
          {!inv.supplier_id && inv.status !== 'error' && (
            <div className="adm-callout adm-callout--warn adm-row" style={{ justifyContent: 'space-between' }}>
              <span>Fornecedor {inv.supplier_data.legal_name} ({cnpj(inv.supplier_data.cnpj)}) ainda não está cadastrado. Ele é criado na aprovação, ou agora:</span>
              {inv.can.edit && <Btn size="sm" busy={busy} onClick={() => act('create-supplier', {}, 'Fornecedor cadastrado')}>Cadastrar fornecedor</Btn>}
            </div>)}
          {s && (
            <div className="adm-grid adm-grid--kpi">
              <Mini label="Itens" value={`${s.items}`} hint={`${s.existing} existentes · ${s.new} novos · ${s.ignored} ignorados`} />
              <Mini label="Com pendência" value={`${s.with_issues}`} hint={s.blocking ? `${s.blocking} bloqueiam a aprovação` : 'nada bloqueia'} tone={s.blocking ? 'danger' : s.with_issues ? 'warn' : 'ok'} />
              <Mini label="Destinação" value={`${s.to_store} loja · ${s.to_boxes} box`} hint={`${s.operational} insumo/brinde/uso interno`} />
              <Mini label="Fiscal e preço" value={`${s.fiscal_pending} fiscal · ${s.pricing_pending} preço`} hint="pendências" tone={s.fiscal_pending || s.pricing_pending ? 'warn' : undefined} />
              <Mini label="Unidades" value={`${s.received_units} / ${s.units}`} hint="recebidas / compradas" />
              <Mini label="Custo fecha com a nota?" value={inv.costing.reconciles === false ? 'Não' : 'Sim'}
                hint={inv.costing.reconciles === false ? `diferença ${fmt.money(inv.costing.difference_cents)}` : `${fmt.money(inv.costing.expected_cents)} conciliado`}
                tone={inv.costing.reconciles === false ? 'warn' : 'ok'} />
            </div>)}
          <Tabs<Tab> value={tab} onChange={setTab} items={[
            { value: 'itens', label: 'Itens' }, { value: 'custos', label: 'Custos e rateio' },
            { value: 'precos', label: 'Preços' }, { value: 'boxes', label: `Boxes${inv.costing.boxes?.some((b) => b.needs_review) ? ' ⚠' : ''}` },
            { value: 'recebimento', label: 'Recebimento' }, { value: 'financeiro', label: 'Financeiro' },
            { value: 'historico', label: 'Histórico' },
          ]} />
          {tab === 'itens' && <ItemsTab inv={inv} onChange={setInv} />}
          {tab === 'custos' && <CostsTab inv={inv} onChange={setInv} />}
          {tab === 'precos' && <PricesTab inv={inv} />}
          {tab === 'boxes' && <BoxesTab inv={inv} />}
          {tab === 'recebimento' && <ReceiveTab inv={inv} onChange={setInv} />}
          {tab === 'financeiro' && <FinanceTab inv={inv} />}
          {tab === 'historico' && <HistoryTab inv={inv} />}
        </div>
      )}
    </Drawer>
  );
}

function Mini({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: 'ok' | 'warn' | 'danger' }) {
  return (
    <div className={`adm-kpi ${tone ? `adm-kpi--${tone}` : ''}`} style={{ padding: '0.6rem 0.75rem' }}>
      <span className="adm-kpi__label">{label}</span>
      <strong className="adm-kpi__value" style={{ fontSize: '1.05rem' }}>{value}</strong>
      {hint && <span className="adm-kpi__foot"><span className="adm-kpi__hint">{hint}</span></span>}
    </div>
  );
}

/* ------------------------------------------------------------------ itens */

function ItemsTab({ inv, onChange }: { inv: InvoiceDetail; onChange: (d: InvoiceDetail) => void }) {
  const [openRow, setOpenRow] = useState<number | null>(null);
  const [sel, setSel] = useState<number[]>([]);
  const [bulk, setBulk] = useState<{ destination?: string; category?: string; action?: string }>({});
  const { busy, run } = useAction();
  const edit = inv.can.edit;
  const applyBulk = () => run(async () => {
    const changes: Record<string, unknown> = {};
    if (bulk.destination) changes.destination = bulk.destination;
    if (bulk.action) changes.action = bulk.action;
    if (bulk.category) changes.category = Number(bulk.category);
    onChange(await adminApi.post<InvoiceDetail>(`/purchasing/invoices/${inv.id}/bulk/`, { items: sel, changes }));
    setSel([]); setBulk({});
  }, 'Itens atualizados');
  const all = sel.length === inv.lines.length;
  return (
    <div>
      {edit && sel.length > 0 && (
        <div className="adm-bulk">
          <strong>{sel.length} selecionado(s)</strong>
          <select value={bulk.action || ''} onChange={(e) => setBulk({ ...bulk, action: e.target.value })}>
            <option value="">Ação…</option>{inv.options.actions.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>
          <select value={bulk.destination || ''} onChange={(e) => setBulk({ ...bulk, destination: e.target.value })}>
            <option value="">Destinação…</option>{inv.options.destinations.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>
          <select value={bulk.category || ''} onChange={(e) => setBulk({ ...bulk, category: e.target.value })}>
            <option value="">Categoria…</option>{inv.options.categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
          <Btn size="sm" variant="primary" busy={busy} disabled={!bulk.action && !bulk.destination && !bulk.category} onClick={applyBulk}>Aplicar</Btn>
          <Btn size="sm" variant="ghost" onClick={() => setSel([])}>Limpar</Btn>
        </div>)}
      <div className="adm-table-wrap">
        <table className="adm-table adm-table--dense">
          <thead><tr>
            {edit && <th><input type="checkbox" aria-label="Selecionar todos" checked={all} onChange={() => setSel(all ? [] : inv.lines.map((l) => l.id))} /></th>}
            <th>#</th><th>Item da nota</th><th>Produto PetVila</th><th className="r">Qtd × fator</th><th className="r">Custo unit.</th><th>Destinação</th><th>Pendências</th>
          </tr></thead>
          <tbody>{inv.lines.map((l) => (
            <Fragment key={l.id}>
              <tr className="adm-tr-link" onClick={() => setOpenRow(openRow === l.id ? null : l.id)}>
                {edit && <td onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Selecionar item ${l.line}`} checked={sel.includes(l.id)}
                  onChange={(e) => setSel(e.target.checked ? [...sel, l.id] : sel.filter((x) => x !== l.id))} /></td>}
                <td>{l.line}</td>
                <td><span className="adm-cell-title">{l.description}</span>
                  <span className="adm-cell-sub">{l.supplier_code && `cód. ${l.supplier_code} · `}{l.gtin ? `EAN ${l.gtin}` : inv.source === 'pdf' ? 'sem EAN no PDF' : 'SEM GTIN'} · NCM {l.ncm || '—'}</span></td>
                <td>{l.action === 'ignore' ? <span className="adm-muted">Ignorado</span> : l.sku
                  ? <><span className="adm-cell-title">{l.sku.code}</span><span className="adm-cell-sub">{l.sku.name}{l.match_label ? ` · ${l.match_label}` : ''}</span></>
                  : <><Badge tone="info">Novo</Badge> <span className="adm-cell-sub">{l.commercial_name || 'sem nome'} · {l.category || 'sem categoria'}</span></>}</td>
                <td className="r adm-num">{l.quantity} {l.commercial_unit}{l.conversion_factor !== '1' && <> × {l.conversion_factor}<span className="adm-cell-sub">= {l.billed_units} un.</span></>}</td>
                <td className="r adm-num">{fmt.money(l.effective_unit_cents)}<span className="adm-cell-sub">nota {fmt.money(l.original_unit_cents)}</span></td>
                <td>{l.destination_label}</td>
                <td>{l.issues.length ? l.issues.slice(0, 2).map((i) => <div key={i.key}><Badge tone={i.level === 'danger' ? 'danger' : i.level === 'warn' ? 'warn' : 'info'}>{i.text.length > 48 ? `${i.text.slice(0, 46)}…` : i.text}</Badge></div>)
                  : <Badge tone="ok">ok</Badge>}{l.issues.length > 2 && <span className="adm-cell-sub">+{l.issues.length - 2}</span>}</td>
              </tr>
              {openRow === l.id && <tr><td colSpan={edit ? 8 : 7} style={{ background: 'var(--a-surface-2)' }}><ItemEditor inv={inv} item={l} onChange={onChange} /></td></tr>}
            </Fragment>))}</tbody>
        </table>
      </div>
    </div>
  );
}

function ItemEditor({ inv, item, onChange }: { inv: InvoiceDetail; item: ItemRow; onChange: (d: InvoiceDetail) => void }) {
  const { busy, run } = useAction();
  const [q, setQ] = useState('');
  const [found, setFound] = useState<{ id: number; code: string; name: string; purpose: string; cost_cents: number }[]>([]);
  const [f, setF] = useState({ commercial_name: item.commercial_name, brand: item.brand, conversion_factor: item.conversion_factor });
  const edit = inv.can.edit;
  const save = (data: Record<string, unknown>, ok = 'Item atualizado') =>
    run(async () => onChange(await adminApi.patch<InvoiceDetail>(`/purchasing/items/${item.id}/`, data)), ok);
  useEffect(() => {
    if (q.trim().length < 2) { setFound([]); return; }
    const t = setTimeout(() => adminApi.get<{ results: typeof found }>(`/purchasing/sku-search/?q=${encodeURIComponent(q)}`).then((r) => setFound(r.results)).catch(() => setFound([])), 250);
    return () => clearTimeout(t);
  }, [q]);
  const t = item;
  return (
    <div className="adm-grid" style={{ gap: '0.75rem' }}>
      {t.issues.length > 0 && <div className="adm-grid" style={{ gap: '0.25rem' }}>{t.issues.map((i) => (
        <div key={i.key} className={`adm-callout ${i.level === 'danger' ? 'adm-callout--danger' : 'adm-callout--warn'}`} style={{ padding: '0.35rem 0.55rem', fontSize: '0.82rem' }}>{i.text}</div>))}</div>}
      <div className="adm-form">
        <Field label="O que fazer com o item">
          <select disabled={!edit} value={t.action} onChange={(e) => save({ action: e.target.value })}>
            {inv.options.actions.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></Field>
        <Field label="Destinação" hint="Box ou insumo não aparece na loja. Brinde e uso interno viram consumo, nunca CMV.">
          <select disabled={!edit} value={t.destination} onChange={(e) => save({ destination: e.target.value })}>
            {inv.options.destinations.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></Field>
        {t.action !== 'ignore' && (
          <Field label="Produto PetVila" wide hint={t.sku ? `Vinculado: ${t.sku.code} · ${t.sku.name}` : 'Sem vínculo: um produto novo é criado em rascunho na aprovação.'}>
            {edit ? <div className="adm-grid" style={{ gap: '0.35rem' }}>
              <div className="adm-row">
                <input type="search" placeholder="Buscar por nome, código, EAN" value={q} onChange={(e) => setQ(e.target.value)} />
                {t.sku && <Btn size="sm" variant="ghost" busy={busy} onClick={() => save({ sku: null }, 'Vínculo removido')}>Cadastrar como novo</Btn>}
              </div>
              {(found.length > 0 || t.suggestions.length > 0) && <div className="adm-row" style={{ flexWrap: 'wrap', gap: '0.35rem' }}>
                {(found.length ? found.map((x) => ({ id: x.id, label: `${x.code} · ${x.name}` }))
                  : t.suggestions.map((x) => ({ id: x.sku_id, label: `${x.code} · ${x.name} (${Math.round(x.score * 100)}% parecido)` }))).map((x) => (
                  <Btn key={x.id} size="sm" onClick={() => { setQ(''); save({ sku: x.id }, 'Item vinculado'); }}>{x.label}</Btn>))}
                {!found.length && <span className="adm-muted" style={{ fontSize: '0.8rem' }}>Sugestões por nome: confirme antes de vincular.</span>}
              </div>}
            </div> : <span>{t.sku ? `${t.sku.code} · ${t.sku.name}` : 'Novo'}</span>}
          </Field>)}
        <Field label="Fator de conversão" hint={`1 ${t.commercial_unit || 'un.'} da nota = quantas unidades de estoque? Hoje: ${t.billed_units} un.`}>
          <span className="adm-row"><input disabled={!edit} inputMode="decimal" value={f.conversion_factor} onChange={(e) => setF({ ...f, conversion_factor: e.target.value })} />
            {edit && f.conversion_factor !== t.conversion_factor && <Btn size="sm" busy={busy} onClick={() => save({ conversion_factor: f.conversion_factor })}>Salvar</Btn>}</span></Field>
        {!t.sku && t.action === 'create' && <>
          <Field label="Categoria" hint="A mesma do produto: decide menu da loja, boxes, margem e prefixo do SKU.">
            <select disabled={!edit} value={t.category_id ?? ''} onChange={(e) => save({ category: e.target.value ? Number(e.target.value) : null })}>
              <option value="">Escolha</option>{inv.options.categories.map((c) => (
                <option key={c.id} value={c.id} disabled={c.has_children}>{c.parent ? '\u00a0\u00a0\u00a0' : ''}{c.name}{c.boxes.length ? ` · ${c.boxes.join(', ')}` : ''}</option>))}</select></Field>
          <Field label="Nome comercial" hint="Sugestão a partir da descrição da nota. Revise antes de publicar.">
            <span className="adm-row"><input disabled={!edit} value={f.commercial_name} onChange={(e) => setF({ ...f, commercial_name: e.target.value })} />
              {edit && f.commercial_name !== t.commercial_name && <Btn size="sm" busy={busy} onClick={() => save({ commercial_name: f.commercial_name })}>Salvar</Btn>}</span></Field>
          <Field label="Marca" hint="Só preenchida quando já existe no cadastro. Nada é inventado.">
            <span className="adm-row"><input disabled={!edit} value={f.brand} onChange={(e) => setF({ ...f, brand: e.target.value })} />
              {edit && f.brand !== t.brand && <Btn size="sm" busy={busy} onClick={() => save({ brand: f.brand })}>Salvar</Btn>}</span></Field>
        </>}
        {inv.allocation_method === 'manual' && <Field label="Rateio manual deste item">
          <MoneyInput value={t.manual_allocation_cents} disabled={!edit} onChange={() => undefined}
            onBlur={(e) => save({ manual_allocation_cents: Math.round(Number(e.target.value.replace(/\./g, '').replace(',', '.') || 0) * 100) })} /></Field>}
      </div>
      <div className="adm-sub-card">
        <strong>Composição do custo (total do item)</strong>
        <div className="adm-cost-grid">
          <span>Produtos</span><span>{fmt.money(t.total_cents)}</span>
          {t.discount_cents > 0 && <><span>(−) Desconto</span><span>{fmt.money(-t.discount_cents)}</span></>}
          {t.freight_cents > 0 && <><span>Frete no item</span><span>{fmt.money(t.freight_cents)}</span></>}
          {t.insurance_cents > 0 && <><span>Seguro</span><span>{fmt.money(t.insurance_cents)}</span></>}
          {t.other_cents > 0 && <><span>Outras despesas</span><span>{fmt.money(t.other_cents)}</span></>}
          {t.ipi_cents > 0 && <><span>IPI</span><span>{fmt.money(t.ipi_cents)}</span></>}
          {t.ipi_devol_cents > 0 && <><span>IPI devolvido</span><span>{fmt.money(t.ipi_devol_cents)}</span></>}
          {t.icms_st_cents > 0 && <><span>ICMS ST</span><span>{fmt.money(t.icms_st_cents)}</span></>}
          {t.fcp_st_cents > 0 && <><span>FCP ST</span><span>{fmt.money(t.fcp_st_cents)}</span></>}
          {t.ii_cents > 0 && <><span>Imposto de importação</span><span>{fmt.money(t.ii_cents)}</span></>}
          {t.icms_deson_cents > 0 && <><span>(−) ICMS desonerado</span><span>{fmt.money(-t.icms_deson_cents)}</span></>}
          {t.allocated_cents !== 0 && <><span>Rateio da nota (frete, despesas e impostos fora dos itens)</span><span>{fmt.money(t.allocated_cents)}</span></>}
          {t.credit_cents > 0 && <><span>(−) Créditos recuperáveis</span><span>{fmt.money(-t.credit_cents)}</span></>}
          <strong>Custo efetivo</strong><strong>{fmt.money(t.effective_total_cents)} · {fmt.money(t.effective_unit_cents)}/un.</strong>
        </div>
        {t.lots.length > 0 && <span className="adm-muted">Lotes na nota: {t.lots.map((x) => `${x.code} (val. ${x.expires_on ? fmt.date(x.expires_on) : '—'})`).join(', ')}</span>}
        <span className="adm-muted">CFOP {t.cfop || '—'} · CEST {t.cest || '—'} · origem {t.origin || '—'}{t.sku ? ` · NCM no cadastro ${t.sku.ncm || '—'}` : ''}</span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ custos */

function CostsTab({ inv, onChange }: { inv: InvoiceDetail; onChange: (d: InvoiceDetail) => void }) {
  const { busy, run } = useAction();
  const [f, setF] = useState({ allocation_method: inv.allocation_method, extra_freight_cents: inv.extra_freight_cents, extra_other_cents: inv.extra_other_cents });
  const dirty = f.allocation_method !== inv.allocation_method || f.extra_freight_cents !== inv.extra_freight_cents || f.extra_other_cents !== inv.extra_other_cents;
  const c = inv.costing;
  const edit = inv.can.edit;
  return (
    <div className="adm-grid">
      <div className="adm-form">
        <Field label="Regra de rateio" hint="Como o frete e as despesas que a nota não distribuiu nos itens são divididos.">
          <select disabled={!edit} value={f.allocation_method} onChange={(e) => setF({ ...f, allocation_method: e.target.value })}>
            {inv.options.allocations.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></Field>
        <Field label="Frete fora da nota (CT-e, transportadora)"><MoneyInput disabled={!edit} value={f.extra_freight_cents} onChange={(v) => setF({ ...f, extra_freight_cents: v ?? 0 })} /></Field>
        <Field label="Outros custos de aquisição"><MoneyInput disabled={!edit} value={f.extra_other_cents} onChange={(v) => setF({ ...f, extra_other_cents: v ?? 0 })} /></Field>
        {edit && <div className="adm-row" style={{ alignItems: 'end' }}><Btn variant="primary" busy={busy} disabled={!dirty}
          onClick={() => run(async () => onChange(await adminApi.patch<InvoiceDetail>(`/purchasing/invoices/${inv.id}/`, f)), 'Custos recalculados')}>Recalcular</Btn></div>}
      </div>
      <div className="adm-sub-card">
        <strong>Totais da nota</strong>
        <div className="adm-cost-grid">
          <span>Produtos</span><span>{fmt.money(inv.products_cents)}</span>
          <span>(−) Descontos</span><span>{fmt.money(-inv.discount_cents)}</span>
          <span>Frete</span><span>{fmt.money(inv.freight_cents)}</span>
          <span>Seguro + outras</span><span>{fmt.money(inv.insurance_cents + inv.other_cents)}</span>
          <span>IPI</span><span>{fmt.money(inv.ipi_cents)}</span>
          {inv.ipi_devol_cents > 0 && <><span>IPI devolvido</span><span>{fmt.money(inv.ipi_devol_cents)}</span></>}
          <span>ICMS ST</span><span>{fmt.money(inv.icms_st_cents)}</span>
          <span>FCP ST</span><span>{fmt.money(inv.fcp_st_cents)}</span>
          {inv.ii_cents > 0 && <><span>Imposto de importação</span><span>{fmt.money(inv.ii_cents)}</span></>}
          {inv.icms_deson_cents > 0 && <><span>(−) ICMS desonerado</span><span>{fmt.money(-inv.icms_deson_cents)}</span></>}
          <span>ICMS / PIS / COFINS destacados (já dentro do preço)</span><span>{fmt.money(inv.icms_cents)} / {fmt.money(inv.pis_cents)} / {fmt.money(inv.cofins_cents)}</span>
          <strong>Total da nota</strong><strong>{fmt.money(inv.total_cents)}</strong>
        </div>
      </div>
      {(c.components || []).length > 0 && <div className="adm-sub-card">
        <strong>O que entra no custo</strong>
        <table className="adm-table">
          <thead><tr><th>Valor da nota</th><th className="r">Na nota</th><th className="r">Já nos itens</th><th className="r">Rateado</th></tr></thead>
          <tbody>{(c.components || []).map((x) => (
            <tr key={x.key}><td>{x.sign < 0 ? '(−) ' : ''}{x.label}{x.credit ? ' · crédito, fora do custo' : ''}</td>
              <td className="r">{fmt.money(x.invoice_cents)}</td><td className="r">{fmt.money(x.items_cents)}</td>
              <td className="r">{fmt.money(x.allocated_cents)}</td></tr>))}</tbody>
        </table>
        <span className="adm-muted">Tudo o que a nota discrimina entra no custo do item: o que já veio no item fica nele, e o que veio só no total é rateado pela regra escolhida.</span>
      </div>}
      <div className="adm-sub-card">
        <strong>Conciliação</strong>
        <div className="adm-cost-grid">
          <span>Rateado entre os itens</span><span>{fmt.money(c.shared_cents)}</span>
          {(c.taxes_shared_cents || 0) !== 0 && <><span>… dos quais impostos da nota</span><span>{fmt.money(c.taxes_shared_cents)}</span></>}
          <span>Créditos fiscais ({(c.credits || []).join(', ').toUpperCase() || 'nenhum: Simples Nacional'})</span><span>{fmt.money(c.credits_cents)}</span>
          <span>Custo efetivo dos itens</span><span>{fmt.money(c.effective_cents)}</span>
          <span>Esperado (nota + custos fora dela)</span><span>{fmt.money(c.expected_cents)}</span>
          <strong>Diferença</strong><strong className={c.difference_cents ? 'adm-neg' : ''}>{fmt.money(c.difference_cents)}</strong>
        </div>
        {(c.warnings || []).map((w) => <div key={w} className="adm-callout adm-callout--warn">{w}</div>)}
        <span className="adm-muted">Impostos recuperáveis ficam em Configurações › purchase_tax_credits (vazio = Simples Nacional, tudo entra no custo).</span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ preços */

function PricesTab({ inv }: { inv: InvoiceDetail }) {
  const rows = inv.lines.filter((l) => l.action !== 'ignore');
  return (
    <div className="adm-grid">
      <p className="adm-note">Preços sugeridos com as metas e custos do Financeiro (versão da regra {inv.costing.pricing_rule?.id || '—'}). Nada é publicado
        sozinho: na aprovação viram propostas em Financeiro › Preço dos produtos, para o gestor aprovar uma a uma ou em lote.</p>
      <div className="adm-table-wrap">
        <table className="adm-table adm-table--dense">
          <thead><tr><th>Item</th><th className="r">Custo base</th><th className="r">Preço hoje</th><th className="r">Sugerido</th><th className="r">Assinante</th><th className="r">Piso</th><th>Margem</th><th>Pendências</th></tr></thead>
          <tbody>{rows.map((l) => {
            const p = l.pricing || {};
            const cmp = p.comparison;
            return (
              <tr key={l.id}>
                <td><span className="adm-cell-title">{l.sku?.code || l.commercial_name || l.description}</span><span className="adm-cell-sub">{l.destination_label}</span></td>
                <td className="r adm-num">{fmt.money(p.cost_basis_cents ?? l.effective_unit_cents)}
                  {cmp && <span className="adm-cell-sub">médio {fmt.money(cmp.cost_before_cents)} → {fmt.money(cmp.cost_after_cents)}</span>}</td>
                <td className="r adm-num">{fmt.money(cmp?.price_cents)}</td>
                <td className="r adm-num">{p.applies ? fmt.money(p.suggested_price_cents) : <span className="adm-muted">{p.box ? 'só box' : 'não vende'}</span>}</td>
                <td className="r adm-num">{p.applies ? fmt.money(p.member_price_cents) : '—'}{p.member_discount_bp != null && <span className="adm-cell-sub">−{bp(p.member_discount_bp)}</span>}</td>
                <td className="r adm-num">{p.applies ? fmt.money(p.min_price_cents) : '—'}</td>
                <td>{p.applies ? <MarginBar value={p.contribution_margin ?? null} target={(p.target_bp ?? 3500) / 10000} /> : '—'}
                  {cmp?.contribution_margin_before != null && <span className="adm-cell-sub">ao preço atual: {fmt.pct(cmp.contribution_margin_before)} → {fmt.pct(cmp.contribution_margin_after)}</span>}</td>
                <td>{(p.pending || []).map((x) => <div key={x}><Badge tone="warn">{x}</Badge></div>)}</td>
              </tr>);
          })}</tbody>
        </table>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ boxes */

function BoxesTab({ inv }: { inv: InvoiceDetail }) {
  const rows = inv.costing.boxes || [];
  if (!rows.length) return <p className="adm-note">Nenhum produto desta nota entra numa vaga de box atual. Nada muda no custo dos boxes.</p>;
  return (
    <div className="adm-grid">
      <p className="adm-note">Estimativa com o custo desta compra. Composição, preço e assinaturas não mudam sozinhos: se algo passar do teto ou da meta, revise em Boxes e preços.</p>
      <div className="adm-table-wrap">
        <table className="adm-table">
          <thead><tr><th>Box</th><th className="r">Custo antes</th><th className="r">Custo depois</th><th className="r">Teto</th><th>Margem antes → depois</th><th /></tr></thead>
          <tbody>{rows.map((b) => (
            <tr key={b.plan_id}>
              <td>{b.plan}</td><td className="r adm-num">{fmt.money(b.cost_before_cents)}</td><td className="r adm-num">{fmt.money(b.cost_after_cents)}</td>
              <td className="r adm-num">{fmt.money(b.budget_cents)}</td>
              <td>{b.margin_before != null ? `${fmt.pct(b.margin_before)} → ${fmt.pct(b.margin_after)}` : '—'} <span className="adm-muted">meta {bp(b.target_bp)}</span></td>
              <td>{b.needs_review ? <Badge tone="warn">{b.over_budget ? 'Acima do teto' : 'Abaixo da meta'}</Badge> : <Badge tone="ok">ok</Badge>}</td>
            </tr>))}</tbody>
        </table>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ recebimento */

function ReceiveTab({ inv, onChange }: { inv: InvoiceDetail; onChange: (d: InvoiceDetail) => void }) {
  const { busy, run } = useAction();
  const pending = useMemo(() => inv.lines.filter((l) => l.action !== 'ignore' && l.remaining_units > 0), [inv.lines]);
  const [rows, setRows] = useState<Record<number, { units: string; lot_code: string; expires_on: string; divergence_note: string }>>({});
  const [day, setDay] = useState(() => new Date().toISOString().slice(0, 10));
  const [notes, setNotes] = useState('');
  const [key] = useState(() => `ui-${inv.id}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
  const [reverse, setReverse] = useState<{ id: number; reason: string } | null>(null);
  useEffect(() => {
    setRows(Object.fromEntries(pending.map((l) => {
      const lot = l.lots[0];
      return [l.id, { units: String(l.remaining_units), lot_code: lot?.code || '', expires_on: lot?.expires_on || '', divergence_note: '' }];
    })));
  }, [pending]);
  const canReceive = inv.can.receive && ['approved', 'partial'].includes(inv.status);
  const submit = () => run(async () => {
    const lines = pending.map((l) => ({ item: l.id, units: Number(rows[l.id]?.units || 0), lot_code: rows[l.id]?.lot_code || '',
      expires_on: rows[l.id]?.expires_on || null, divergence_note: rows[l.id]?.divergence_note || '' })).filter((x) => x.units > 0);
    onChange(await adminApi.post<InvoiceDetail>(`/purchasing/invoices/${inv.id}/receive/`, { lines, received_on: day, notes, key }));
  }, 'Recebimento registrado: estoque e custo médio atualizados');
  return (
    <div className="adm-grid">
      {!['approved', 'partial', 'received'].includes(inv.status) && <p className="adm-note">Aprove a nota para registrar a chegada da mercadoria. O custo médio só muda no recebimento físico.</p>}
      {canReceive && pending.length > 0 && <>
        <div className="adm-table-wrap">
          <table className="adm-table adm-table--dense">
            <thead><tr><th>Produto</th><th className="r">Falta</th><th>Recebido agora</th><th>Lote</th><th>Validade</th><th>Divergência</th></tr></thead>
            <tbody>{pending.map((l) => {
              const r = rows[l.id] || { units: '', lot_code: '', expires_on: '', divergence_note: '' };
              const set = (k: keyof typeof r, v: string) => setRows({ ...rows, [l.id]: { ...r, [k]: v } });
              return (
                <tr key={l.id}>
                  <td><span className="adm-cell-title">{l.sku?.code || l.commercial_name || l.description}</span><span className="adm-cell-sub">{l.sku?.name || 'criado na aprovação'}</span></td>
                  <td className="r">{l.remaining_units}</td>
                  <td><input type="number" min="0" max={l.remaining_units} value={r.units} onChange={(e) => set('units', e.target.value)} style={{ width: '5.5rem' }} /></td>
                  <td><input value={r.lot_code} placeholder={l.sku?.tracks_lots ? 'obrigatório' : 'opcional'} onChange={(e) => set('lot_code', e.target.value)} style={{ width: '7rem' }} /></td>
                  <td><input type="date" value={r.expires_on || ''} onChange={(e) => set('expires_on', e.target.value)} /></td>
                  <td>{Number(r.units) < l.remaining_units && <input value={r.divergence_note} placeholder="ex.: faltou 1 caixa" onChange={(e) => set('divergence_note', e.target.value)} />}</td>
                </tr>);
            })}</tbody>
          </table>
        </div>
        <div className="adm-row" style={{ flexWrap: 'wrap' }}>
          <label className="adm-row">Data <input type="date" value={day} max={new Date().toISOString().slice(0, 10)} onChange={(e) => setDay(e.target.value)} /></label>
          <input placeholder="Observação (opcional)" value={notes} onChange={(e) => setNotes(e.target.value)} />
          <span className="adm-spacer" />
          <Btn variant="primary" busy={busy} onClick={submit}>Registrar recebimento</Btn>
        </div>
      </>}
      {inv.receipts.length > 0 && <div className="adm-grid">{inv.receipts.map((r) => (
        <div key={r.id} className="adm-sub-card">
          <div className="adm-row" style={{ justifyContent: 'space-between' }}>
            <strong>Recebimento de {fmt.date(r.received_on)} · {r.actor}</strong>
            <span className="adm-row"><Badge tone={r.status === 'posted' ? 'ok' : ''}>{r.status_label}</Badge>
              {r.status === 'posted' && inv.can.receive && (reverse?.id === r.id
                ? <><input placeholder="Motivo do estorno" value={reverse.reason} onChange={(e) => setReverse({ id: r.id, reason: e.target.value })} />
                  <Btn size="sm" variant="danger" busy={busy} disabled={reverse.reason.trim().length < 3}
                    onClick={() => run(async () => { onChange(await adminApi.post<InvoiceDetail>(`/purchasing/receipts/${r.id}/reverse/`, { reason: reverse.reason })); setReverse(null); }, 'Recebimento estornado')}>Estornar</Btn></>
                : <Btn size="sm" variant="ghost" onClick={() => setReverse({ id: r.id, reason: '' })}>Estornar</Btn>)}</span>
          </div>
          {r.lines.map((ln, i) => <span key={i} className="adm-muted">{ln.units} × {ln.sku} {ln.name} a {fmt.money(ln.unit_cost_cents)}{ln.lot_code ? ` · lote ${ln.lot_code}` : ''}{ln.expires_on ? ` · val. ${fmt.date(ln.expires_on)}` : ''}{ln.divergence_note ? ` · ${ln.divergence_note}` : ''}</span>)}
          {r.reversal_reason && <span className="adm-neg">Estornado: {r.reversal_reason}</span>}
        </div>))}</div>}
    </div>
  );
}

/* ------------------------------------------------------------------ financeiro e histórico */

function FinanceTab({ inv }: { inv: InvoiceDetail }) {
  const { me } = useAdmin();
  const dups = inv.payment.duplicates || [];
  return (
    <div className="adm-grid">
      <p className="adm-note">Na aprovação, cada duplicata vira uma conta a pagar (sem pagamento automático). O pagamento é marcado em Financeiro › Contas a pagar e não entra de novo no Resultado: o custo vai para o resultado pelo CMV, quando o produto é vendido.</p>
      {dups.length > 0 && !inv.payables.length && <div className="adm-sub-card"><strong>Duplicatas na nota</strong>
        {dups.map((d) => <span key={d.number}>{d.number} · vence {fmt.date(d.due_date)} · {fmt.money(d.amount_cents)}</span>)}</div>}
      {inv.payables.length > 0 && <div className="adm-table-wrap"><table className="adm-table">
        <thead><tr><th>Documento</th><th>Vencimento</th><th className="r">Valor</th><th>Situação</th></tr></thead>
        <tbody>{inv.payables.map((p) => <tr key={p.id}><td>{p.document || p.description}</td><td>{fmt.date(p.due_date)}</td><td className="r adm-num">{fmt.money(p.amount_cents)}</td>
          <td><Badge tone={p.status === 'paid' ? 'ok' : p.overdue ? 'danger' : 'warn'}>{p.overdue ? 'Vencida' : p.status_label}</Badge></td></tr>)}</tbody>
      </table></div>}
      {me.can.payables && <a className="adm-link" href="/admin/financeiro/contas-a-pagar">Abrir Contas a pagar</a>}
    </div>
  );
}

const ACTION_TEXT: Record<string, string> = {
  purchase_invoice_imported: 'Importou o XML', purchase_invoice_failed: 'Leitura falhou', purchase_invoice_approved: 'Aprovou a nota',
  purchase_invoice_canceled: 'Cancelou a importação', purchase_item_changed: 'Alterou item', purchase_invoice_costs_changed: 'Alterou custos/rateio',
  purchase_received: 'Registrou recebimento', purchase_receipt_reversed: 'Estornou recebimento', purchase_invoice_xml_downloaded: 'Baixou o XML',
};

function HistoryTab({ inv }: { inv: InvoiceDetail }) {
  return (
    <div className="adm-grid">
      <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
        <thead><tr><th>Quando</th><th>Quem</th><th>O quê</th><th>Detalhe</th></tr></thead>
        <tbody>{inv.history.map((h, i) => <tr key={i}><td className="adm-nowrap">{new Date(h.at).toLocaleString('pt-BR')}</td><td>{h.actor}</td>
          <td>{ACTION_TEXT[h.action] || h.action}</td><td className="adm-muted" style={{ fontSize: '0.78rem' }}>{h.reason || (h.changes && Object.keys(h.changes).length ? JSON.stringify(h.changes).slice(0, 160) : '')}</td></tr>)}</tbody>
      </table></div>
      {inv.movements.length > 0 && <><strong>Movimentos de estoque</strong>
        <div className="adm-table-wrap"><table className="adm-table adm-table--dense">
          <thead><tr><th>Quando</th><th>Tipo</th><th>SKU</th><th className="r">Qtd</th><th className="r">Custo unit.</th></tr></thead>
          <tbody>{inv.movements.map((m) => <tr key={m.id}><td>{new Date(m.created_at).toLocaleString('pt-BR')}</td><td>{m.kind}</td><td>{m.sku}</td><td className="r">{m.quantity}</td><td className="r">{fmt.money(m.unit_cost_cents)}</td></tr>)}</tbody>
        </table></div></>}
      <span className="adm-muted">Importada por {inv.imported_by || '—'}{inv.approved_by ? ` · aprovada por ${inv.approved_by} em ${fmt.date(inv.approved_at)}` : ''} · {inv.attempts} processamento(s) · {inv.source === 'pdf' ? 'PDF' : 'XML'} de {Math.round(inv.xml_size / 1024)} KB guardado em área privada.</span>
      <span className="adm-muted">{ACTION_LABEL.link}: EAN, código do fornecedor ou vínculo anterior. Semelhança de nome é só sugestão.</span>
    </div>
  );
}
