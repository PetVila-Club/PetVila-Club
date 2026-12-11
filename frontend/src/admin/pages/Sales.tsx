import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { BILLING_LABEL } from '../../lib/format';
import { adminApi, type SaleRow, type SalesList, useAdminApi } from '../api';
import { Badge, Btn, Card, EmptyState, ErrorBox, fmt, Loading, useAction, useAdmin } from '../ui';
import FulfillmentDrawer from './FulfillmentDrawer';
import PaymentDrawer, { paymentTone } from './PaymentDrawer';
import SubscriptionDrawer from './SubscriptionDrawer';

const SORTS = [
  { value: 'new', label: 'Mais novas' }, { value: 'old', label: 'Mais antigas' },
  { value: 'value_desc', label: 'Maior valor' }, { value: 'value_asc', label: 'Menor valor' },
];

const dayFmt = new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', day: 'numeric', month: 'short' });
const timeFmt = new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', hour: '2-digit', minute: '2-digit' });
const fullFmt = new Intl.DateTimeFormat('pt-BR', {
  timeZone: 'America/Sao_Paulo', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
});

/** Número que aparece na coluna Venda: pedido, assinatura (e ciclo) ou troca de box. */
export function saleNumber(r: SaleRow): string {
  if (r.order) return r.order.number;
  if (r.subscription) return r.subscription.number + (r.cycle_number ? ` · ciclo ${r.cycle_number}` : '');
  return r.reference;
}

function shipTone(status: string): 'ok' | 'warn' | 'danger' | 'info' | '' {
  if (status === 'delivered') return 'ok';
  if (status === 'shipped' || status === 'checked') return 'info';
  if (status === 'exception' || status === 'canceled' || status === 'divergent') return 'danger';
  if (status === 'pending' || status === 'picking' || status === 'curation') return 'warn';
  return '';
}

const SHIP_ICON: Record<string, string> = {
  pending: '▣', picking: '▣', divergent: '!', checked: '➜', shipped: '➜', delivered: '✓', exception: '!', curation: '✦',
};

function csvCell(v: string | number): string {
  const s = String(v ?? '');
  return /[";\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** Planilha para Excel em português: ponto e vírgula, vírgula decimal e BOM para acentos. */
function downloadCsv(rows: SaleRow[], name: string) {
  const money = (c: number) => (c / 100).toFixed(2).replace('.', ',');
  const head = ['Venda', 'Data', 'Cliente', 'E-mail', 'Telefone', 'Origem', 'Total', 'Estornado', 'Produtos', 'Unidades',
    'Pagamento', 'Meio', 'Envio', 'Transportadora', 'Rastreio', 'ID no Asaas'];
  const lines = rows.map((r) => [
    saleNumber(r), fullFmt.format(new Date(r.created_at)), r.customer.name, r.customer.email, r.customer.phone || '',
    r.purpose_label, money(r.value_cents), money(r.refunded_cents), r.items.map((i) => `${i.quantity}x ${i.name}`).join(' | '),
    r.units, r.status_label, BILLING_LABEL[r.billing_type] || r.billing_type, r.shipment.status_label, r.shipment.carrier,
    r.shipment.tracking_code, r.external_id,
  ].map(csvCell).join(';'));
  const blob = new Blob(['﻿' + [head.join(';'), ...lines].join('\r\n')], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

type Open = { kind: 'payment' | 'order' | 'shipment' | 'subscription'; id: number } | null;

export default function Sales() {
  const { me, toast } = useAdmin();
  const canFinance = !!me.can.finance;
  const [qText, setQText] = useState('');
  const [q, setQ] = useState('');
  const [tab, setTab] = useState('all');
  const [sort, setSort] = useState('new');
  const [showFilters, setShowFilters] = useState(false);
  const [purpose, setPurpose] = useState('');
  const [billing, setBilling] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [menu, setMenu] = useState<number | null>(null);
  const [menuPos, setMenuPos] = useState<{ top: number; right: number; up: boolean }>({ top: 0, right: 0, up: false });
  const [open, setOpen] = useState<Open>(null);
  const [exporting, setExporting] = useState(false);
  const { busy, run } = useAction();

  useEffect(() => {
    const t = setTimeout(() => setQ(qText.trim()), 300);
    return () => clearTimeout(t);
  }, [qText]);

  const filterParams = useMemo(() => {
    const p = new URLSearchParams();
    if (q) p.set('q', q);
    if (purpose) p.set('purpose', purpose);
    if (billing) p.set('billing_type', billing);
    if (dateFrom) p.set('date_from', dateFrom);
    if (dateTo) p.set('date_to', dateTo);
    p.set('tab', tab);
    p.set('sort', sort);
    return p;
  }, [q, purpose, billing, dateFrom, dateTo, tab, sort]);

  // filtro novo volta para a página 1 e limpa a seleção
  useEffect(() => { setPage(1); setSelected(new Set()); }, [filterParams]);

  const { data, error, loading, reload } = useAdminApi<SalesList>(`/admin/sales/?${filterParams}&page=${page}`);
  const rows = data?.results || [];
  const activeFilters = [purpose, billing, dateFrom, dateTo].filter(Boolean).length;

  // fecha o menu de ações ao clicar fora
  const menuRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (menu === null) return;
    const close = (e: MouseEvent) => { if (!menuRef.current?.contains(e.target as Node)) setMenu(null); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenu(null); };
    const shut = () => setMenu(null);
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', esc);
    window.addEventListener('scroll', shut, true);
    window.addEventListener('resize', shut);
    return () => {
      document.removeEventListener('mousedown', close); document.removeEventListener('keydown', esc);
      window.removeEventListener('scroll', shut, true); window.removeEventListener('resize', shut);
    };
  }, [menu]);

  const toggle = (set: Set<number>, id: number) => { const n = new Set(set); if (n.has(id)) n.delete(id); else n.add(id); return n; };
  const allOnPage = rows.length > 0 && rows.every((r) => selected.has(r.id));
  const stamp = () => new Date().toISOString().slice(0, 10);

  const exportAll = async () => {
    setExporting(true);
    try {
      const all = await adminApi.get<SalesList>(`/sales/?${filterParams}&all=1`);
      downloadCsv(all.results, `vendas-petvila-${stamp()}.csv`);
      if (all.results.length < all.total) toast(`Exportadas as ${all.results.length} mais recentes de ${all.total}. Use os filtros para o restante.`);
    } catch {
      toast('Não foi possível exportar agora.', 'error');
    } finally {
      setExporting(false);
    }
  };

  const syncMany = (ids: number[]) => run(async () => {
    let failed = 0;
    for (const id of ids) {
      try { await adminApi.post(`/payments/${id}/sync/`); } catch { failed += 1; }
    }
    await reload();
    if (failed) throw new Error(`${failed} de ${ids.length} não responderam no Asaas. Tente de novo em alguns minutos.`);
  }, ids.length === 1 ? 'Cobrança conferida no Asaas' : `${ids.length} cobranças conferidas no Asaas`);

  const action = (fn: () => void) => () => { setMenu(null); fn(); };

  return (
    <div>
      <div className="adm-sales-head">
        <h2>Vendas {data && <span>{fmt.num(data.tabs.find((t) => t.key === 'all')?.count)} {q || activeFilters ? 'na busca' : 'no total'}</span>}</h2>
        <Btn onClick={exportAll} busy={exporting} title="Baixa uma planilha (CSV, abre no Excel) com a aba e os filtros atuais">⤓ Exportar lista</Btn>
      </div>

      <div className="adm-sales-bar">
        <input className="adm-search" type="search" placeholder="Buscar cliente, e-mail, PV-…, AS-…, produto" value={qText}
          onChange={(e) => setQText(e.target.value)} aria-label="Buscar vendas" />
        <div className="adm-chips" role="tablist" aria-label="Situação">
          {(data?.tabs || []).map((t) => (
            <button key={t.key} type="button" role="tab" aria-selected={tab === t.key}
              className={`adm-chip${tab === t.key ? ' is-active' : ''}`} onClick={() => setTab(t.key)}>
              {t.label} <span className="adm-chip__n">{t.count}</span>
            </button>
          ))}
        </div>
        <select className="adm-sales__sort" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Ordenar">
          {SORTS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
        <Btn variant={showFilters || activeFilters ? 'primary' : 'default'} onClick={() => setShowFilters((v) => !v)}>
          Filtrar{activeFilters ? ` (${activeFilters})` : ''}
        </Btn>
      </div>

      {showFilters && (
        <div className="adm-row adm-sales-filters">
          <select value={purpose} onChange={(e) => setPurpose(e.target.value)} aria-label="Origem">
            <option value="">Todas as origens</option><option value="order">Pedidos da loja</option>
            <option value="subscription">Boxes e ração (assinaturas)</option><option value="adjustment">Diferença de troca de box</option>
          </select>
          <select value={billing} onChange={(e) => setBilling(e.target.value)} aria-label="Meio de pagamento">
            <option value="">Todos os meios</option><option value="PIX">Pix</option><option value="CREDIT_CARD">Cartão de crédito</option>
            <option value="BOLETO">Boleto</option>
          </select>
          <label className="adm-check">De <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} /></label>
          <label className="adm-check">até <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} /></label>
          {activeFilters > 0 && <Btn variant="ghost" size="sm" onClick={() => { setPurpose(''); setBilling(''); setDateFrom(''); setDateTo(''); }}>Limpar filtros</Btn>}
        </div>
      )}

      {selected.size > 0 && (
        <div className="adm-bulk">
          <strong>{selected.size} {selected.size === 1 ? 'selecionada' : 'selecionadas'}</strong>
          <Btn size="sm" onClick={() => downloadCsv(rows.filter((r) => selected.has(r.id)), `vendas-selecionadas-${stamp()}.csv`)}>⤓ Exportar selecionadas</Btn>
          {canFinance && <Btn size="sm" busy={busy} onClick={() => syncMany([...selected])}>Conferir no Asaas</Btn>}
          <Btn size="sm" variant="ghost" onClick={() => setSelected(new Set())}>Limpar seleção</Btn>
        </div>
      )}

      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : rows.length === 0 ? <EmptyState title="Nenhuma venda nesta aba ou busca" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="adm-table adm-sales">
              <thead>
                <tr>
                  <th className="adm-sales__check"><input type="checkbox" aria-label="Selecionar todas desta página" checked={allOnPage}
                    onChange={() => setSelected(allOnPage ? new Set() : new Set(rows.map((r) => r.id)))} /></th>
                  <th>Venda</th>
                  <th>
                    <button type="button" className="adm-th-sort" onClick={() => setSort(sort === 'old' ? 'new' : 'old')}>
                      Data {sort === 'old' ? '↑' : sort === 'new' ? '↓' : ''}
                    </button>
                  </th>
                  <th>Cliente</th>
                  <th className="r">
                    <button type="button" className="adm-th-sort" onClick={() => setSort(sort === 'value_desc' ? 'value_asc' : 'value_desc')}>
                      Total {sort === 'value_desc' ? '↓' : sort === 'value_asc' ? '↑' : ''}
                    </button>
                  </th>
                  <th>Produtos</th><th>Pagamento</th><th>Envio</th><th aria-label="Ações" />
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const isOpen = expanded.has(r.id);
                  const d = new Date(r.created_at);
                  return (
                    <Fragment key={r.id}>
                      <tr className={selected.has(r.id) ? 'is-selected' : ''}>
                        <td className="adm-sales__check"><input type="checkbox" aria-label={`Selecionar ${saleNumber(r)}`} checked={selected.has(r.id)}
                          onChange={() => setSelected((s) => toggle(s, r.id))} /></td>
                        <td>
                          <button type="button" className="adm-link adm-cell-title adm-sales__num"
                            onClick={() => setOpen(r.order ? { kind: 'order', id: r.order.id } : { kind: 'payment', id: r.id })}>{saleNumber(r)}</button>
                          <div className="adm-cell-sub">{r.purpose_label}{r.order?.coupon_code ? ` · ${r.order.coupon_code}` : ''}</div>
                        </td>
                        <td className="adm-nowrap">{dayFmt.format(d).replace(' de ', ' ').replace('.', '')}<div className="adm-cell-sub">{timeFmt.format(d)}</div></td>
                        <td>
                          <span className="adm-cell-title">{r.customer.name}</span>
                          <div className="adm-cell-sub">{r.customer.email}</div>
                        </td>
                        <td className="r">{fmt.money(r.value_cents)}{r.refunded_cents > 0 && <div className="adm-cell-sub adm-neg">−{fmt.money(r.refunded_cents)} estornado</div>}</td>
                        <td>
                          <button type="button" className="adm-link adm-units" aria-expanded={isOpen} onClick={() => setExpanded((s) => toggle(s, r.id))}>
                            {r.units} unid. {isOpen ? '▴' : '▾'}
                          </button>
                        </td>
                        <td>
                          <Badge tone={paymentTone(r)}>$ {r.status_label}</Badge>
                          <div className="adm-cell-sub">Asaas · {BILLING_LABEL[r.billing_type] || r.billing_type}</div>
                        </td>
                        <td>
                          <Badge tone={shipTone(r.shipment.status)}>{SHIP_ICON[r.shipment.status] ? `${SHIP_ICON[r.shipment.status]} ` : ''}{r.shipment.status_label}</Badge>
                          {(r.shipment.carrier || r.shipment.tracking_code) && (
                            <div className="adm-cell-sub">{[r.shipment.carrier, r.shipment.tracking_code].filter(Boolean).join(' · ')}</div>
                          )}
                        </td>
                        <td className="r adm-sales__menu-cell">
                          <button type="button" className="adm-kebab" aria-label={`Ações de ${saleNumber(r)}`} aria-haspopup="menu"
                            aria-expanded={menu === r.id} onMouseDown={(e) => { if (menu === r.id) e.stopPropagation(); }}
                            onClick={(e) => {
                              if (menu === r.id) { setMenu(null); return; }
                              const b = e.currentTarget.getBoundingClientRect();
                              const up = b.bottom + 320 > window.innerHeight;
                              setMenuPos({ top: up ? b.top - 6 : b.bottom + 6, right: window.innerWidth - b.right, up });
                              setMenu(r.id);
                            }}>⋮</button>
                          {menu === r.id && (
                            <div className={`adm-menu${menuPos.up ? ' is-up' : ''}`} role="menu" ref={menuRef}
                              style={{ top: menuPos.top, right: menuPos.right }}>
                              {r.order && <button type="button" role="menuitem" onClick={action(() => setOpen({ kind: 'order', id: r.order!.id }))}>Abrir pedido e operar</button>}
                              <button type="button" role="menuitem" onClick={action(() => setOpen({ kind: 'payment', id: r.id }))}>Ver cobrança{canFinance ? ' e estornar' : ''}</button>
                              {r.shipment.id && <button type="button" role="menuitem" onClick={action(() => setOpen({ kind: 'shipment', id: r.shipment.id! }))}>Expedição, etiqueta e NF-e</button>}
                              {r.subscription && <button type="button" role="menuitem" onClick={action(() => setOpen({ kind: 'subscription', id: r.subscription!.id }))}>Ver assinatura</button>}
                              {r.shipment.label_print_url && <a role="menuitem" href={r.shipment.label_print_url} target="_blank" rel="noreferrer" onClick={() => setMenu(null)}>Imprimir etiqueta ↗</a>}
                              {r.shipment.tracking_url && <a role="menuitem" href={r.shipment.tracking_url} target="_blank" rel="noreferrer" onClick={() => setMenu(null)}>Rastrear envio ↗</a>}
                              {r.invoice_url && <a role="menuitem" href={r.invoice_url} target="_blank" rel="noreferrer" onClick={() => setMenu(null)}>Fatura no Asaas ↗</a>}
                              {r.invoice_url && <button type="button" role="menuitem" onClick={action(() => {
                                navigator.clipboard?.writeText(r.invoice_url).then(() => toast('Link de pagamento copiado'), () => toast('Não deu para copiar', 'error'));
                              })}>Copiar link de pagamento</button>}
                              {canFinance && <button type="button" role="menuitem" onClick={action(() => syncMany([r.id]))}>Conferir no Asaas</button>}
                            </div>
                          )}
                        </td>
                      </tr>
                      {isOpen && (
                        <tr className="adm-sales__items">
                          <td />
                          <td colSpan={8}>
                            <ul>
                              {r.items.map((it, i) => <li key={`${it.sku}-${i}`}><strong>{it.quantity}×</strong> {it.name}{it.sku && <span className="adm-cell-sub"> · {it.sku}</span>}</li>)}
                            </ul>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {data && data.pages > 1 && (
        <div className="adm-row adm-sales-pages">
          <Btn size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>‹ Anterior</Btn>
          <span className="adm-muted">Página {data.page} de {data.pages} · {fmt.num(data.total)} vendas</span>
          <Btn size="sm" disabled={page >= data.pages} onClick={() => setPage((p) => p + 1)}>Próxima ›</Btn>
        </div>
      )}

      {open?.kind === 'payment' && <PaymentDrawer id={open.id} onClose={() => setOpen(null)} onChange={reload} />}
      {open?.kind === 'order' && <FulfillmentDrawer kind="orders" id={open.id} onClose={() => setOpen(null)} onChange={reload} />}
      {open?.kind === 'shipment' && <FulfillmentDrawer kind="shipping" id={open.id} onClose={() => setOpen(null)} onChange={reload} />}
      {open?.kind === 'subscription' && <SubscriptionDrawer id={open.id} onClose={() => setOpen(null)} onChange={reload} />}
    </div>
  );
}
