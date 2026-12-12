import { Fragment, useMemo, useState } from 'react';
import { adminApi, type CenterResult, type CorporateFixed, type MonthResult, useAdminApi } from '../api';
import { Badge, Btn, Card, Drawer, ErrorBox, Field, fmt, Kpi, Loading, PageHeader, useAction, useAdmin } from '../ui';

function currentMonth(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

type Col = { key: string; label: string; values: Record<string, number | null>; margins: Record<string, number | null> };

const ROWS: { key: string; label: string; level: 0 | 1; sign?: -1; margin?: string }[] = [
  { key: 'revenue', label: 'Receita bruta', level: 0 },
  { key: 'refunds', label: '(−) Estornos', level: 1, sign: -1 },
  { key: 'taxes', label: '(−) Impostos', level: 1, sign: -1 },
  { key: 'cogs', label: '(−) Custo dos produtos', level: 1, sign: -1 },
  { key: 'gross', label: 'Margem bruta', level: 0, margin: 'gross' },
  { key: 'fees', label: '(−) Taxas de pagamento', level: 1, sign: -1 },
  { key: 'variable', label: '(−) Custos variáveis', level: 1, sign: -1 },
  { key: 'contribution', label: 'Margem após custos variáveis', level: 0, margin: 'contribution' },
  { key: 'direct_fixed', label: '(−) Fixos da própria operação', level: 1, sign: -1 },
  { key: 'fixed_shared', label: '(−) Despesas compartilhadas', level: 1, sign: -1 },
  { key: 'campaigns', label: '(−) Campanhas', level: 1, sign: -1 },
  { key: 'allocated', label: '(−) Rateio recebido / (+) rateio repassado', level: 1, sign: -1 },
  { key: 'result', label: 'Resultado após rateio', level: 0, margin: 'result' },
];

function centerCol(c: CenterResult): Col {
  return {
    key: c.key, label: c.label,
    values: {
      revenue: c.revenue_cents, refunds: c.refunds_cents, taxes: c.taxes_cents, cogs: c.cogs_cents,
      gross: c.gross_margin_cents, fees: c.fees_cents, variable: c.variable_cents, contribution: c.contribution_cents,
      direct_fixed: c.direct_fixed_cents, fixed_shared: null, campaigns: null, allocated: c.allocated_cents,
      result: c.result_after_allocation_cents,
    },
    margins: { gross: c.gross_margin, contribution: c.contribution_margin, result: c.after_allocation_margin },
  };
}

export default function Centers() {
  const [month, setMonth] = useState(currentMonth());
  const [edit, setEdit] = useState<CorporateFixed | null>(null);
  const { data, error, reload, loading } = useAdminApi<MonthResult>(`/admin/finance/result/?month=${month}`);
  const monthOptions = useMemo(() => Array.from({ length: 18 }, (_, i) => {
    const d = new Date(); const x = new Date(d.getFullYear(), d.getMonth() - i, 1);
    return `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}`;
  }), []);

  const cols: Col[] = useMemo(() => {
    if (!data?.centers || !data.corporate) return [];
    const centers = data.centers.map(centerCol);
    const corp = data.corporate;
    const corpCol: Col = {
      key: 'corporate', label: corp.label,
      values: { fixed_shared: corp.fixed_cents, campaigns: corp.campaigns_cents, allocated: -corp.allocated_out_cents, result: corp.result_cents },
      margins: {},
    };
    const lines = Object.fromEntries(data.lines.map((l) => [l.key, l.value_cents]));
    const total: Col = {
      key: 'total', label: 'Consolidado',
      values: {
        revenue: lines.gross, refunds: -lines.refunds, taxes: -lines.taxes, cogs: -lines.cogs, gross: lines.gross_profit,
        fees: -lines.fees, variable: -lines.variable, contribution: lines.contribution,
        direct_fixed: data.centers.reduce((a, c) => a + c.direct_fixed_cents, 0), fixed_shared: corp.fixed_cents,
        campaigns: -lines.campaigns, allocated: 0, result: lines.result,
      },
      margins: {
        gross: lines.gross ? lines.gross_profit / lines.gross : null,
        contribution: lines.gross ? lines.contribution / lines.gross : null,
        result: lines.gross ? lines.result / lines.gross : null,
      },
    };
    return [...centers, corpCol, total];
  }, [data]);

  const subs = data?.centers?.find((c) => c.key === 'subscriptions');
  const store = data?.centers?.find((c) => c.key === 'store');

  return (
    <div>
      <PageHeader title="Centros de resultado"
        subtitle="Assinaturas e Loja com as próprias receitas e custos; o Corporativo guarda as despesas compartilhadas. O rateio é gerencial: move despesa do Corporativo para as operações, nunca conta duas vezes e não muda preço publicado."
        actions={<select value={month} onChange={(e) => setMonth(e.target.value)} aria-label="Mês">
          {monthOptions.map((m) => <option key={m} value={m}>{fmt.month(m, true)}</option>)}
        </select>} />

      {error && <ErrorBox error={error} retry={reload} />}
      {!data ? <Loading /> : (
        <div style={{ opacity: loading ? 0.6 : 1 }}>
          <div className="adm-grid adm-grid--kpi">
            <Kpi label="Assinaturas após rateio" value={fmt.money(subs?.result_after_allocation_cents)}
              hint={`margem ${fmt.pct(subs?.after_allocation_margin)}`} tone={(subs?.result_after_allocation_cents ?? 0) < 0 ? 'danger' : 'ok'} />
            <Kpi label="Loja após rateio" value={fmt.money(store?.result_after_allocation_cents)}
              hint={`margem ${fmt.pct(store?.after_allocation_margin)}`} tone={(store?.result_after_allocation_cents ?? 0) < 0 ? 'danger' : 'ok'} />
            <Kpi label="Ficou no Corporativo" value={fmt.money(data.corporate ? data.corporate.fixed_cents - data.corporate.allocated_out_cents : 0)}
              hint="despesa compartilhada sem rateio" />
            <Kpi label="Participação da loja" value={fmt.pct(data.revenue.total ? (store?.revenue_cents ?? 0) / data.revenue.total : null)}
              hint="no faturamento do mês" />
          </div>

          <Card className="adm-section" flush title={`Resultado por centro · ${fmt.month(data.month, true)}`}
            subtitle={data.corporate?.reconciles === false ? 'Atenção: os centros não fecham com o consolidado. Avise o suporte técnico.' : 'A soma dos três centros é exatamente o consolidado.'}>
            <div className="adm-table-wrap">
              <table className="adm-table">
                <thead><tr><th>Linha</th>{cols.map((c) => <th key={c.key} className="r">{c.label}</th>)}</tr></thead>
                <tbody>
                  {ROWS.map((row) => (
                    <Fragment key={row.key}>
                      <tr className={row.level === 0 ? 'is-total' : ''}>
                        <td style={{ paddingLeft: row.level ? '1.6rem' : undefined, fontWeight: row.level ? 400 : 700 }}>{row.label}</td>
                        {cols.map((c) => {
                          const v = c.values[row.key];
                          const shown = v === null || v === undefined ? null : row.sign && v !== 0 ? -v : v;
                          return (
                            <td key={c.key} className="r" style={{ fontWeight: row.level ? 400 : 700, color: shown !== null && shown < 0 && row.level === 0 ? 'var(--adm-danger, #b42318)' : undefined }}>
                              {shown === null ? <span className="adm-cell-sub">—</span> : fmt.money(shown)}
                              {row.margin && c.margins[row.margin] !== undefined && <div className="adm-cell-sub">{fmt.pct(c.margins[row.margin])}</div>}
                            </td>
                          );
                        })}
                      </tr>
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card className="adm-section" flush title="Rateio das despesas compartilhadas"
            subtitle="Despesas fixas com operação Corporativo ou Todas. Escolha como dividir cada uma; sem base no mês (ex.: operação sem vendas), a despesa fica no Corporativo.">
            {!data.corporate?.fixed_items.length ? <p className="adm-cell-sub" style={{ padding: '1rem' }}>Nenhuma despesa compartilhada vigente neste mês.</p> : (
              <div className="adm-table-wrap">
                <table className="adm-table">
                  <thead><tr><th>Despesa</th><th>Critério</th><th className="r">Valor</th><th className="r">Assinaturas</th><th className="r">Loja</th><th className="r">Fica no Corporativo</th><th /></tr></thead>
                  <tbody>
                    {data.corporate.fixed_items.map((f) => (
                      <tr key={f.id}>
                        <td><div className="adm-cell-title">{f.name}</div></td>
                        <td><MethodLabel f={f} />{f.kept_reason && <div className="adm-cell-sub"><Badge tone="warn">{f.kept_reason}</Badge></div>}</td>
                        <td className="r">{fmt.money(f.value_cents)}</td>
                        <td className="r">{fmt.money(f.parts?.subscriptions ?? 0)}</td>
                        <td className="r">{fmt.money(f.parts?.store ?? 0)}</td>
                        <td className="r">{fmt.money(f.value_cents - f.allocated_cents)}</td>
                        <td className="r"><Btn size="sm" onClick={() => setEdit(f)}>Editar rateio</Btn></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <BasesCard data={data} />
        </div>
      )}
      <AllocationDrawer item={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); reload(); }} />
    </div>
  );
}

function MethodLabel({ f }: { f: CorporateFixed }) {
  const { lookups } = useAdmin();
  const label = lookups?.cost_allocations?.find((o) => o.value === f.allocation_method)?.label ?? f.allocation_method;
  if (f.allocation_method === 'manual') {
    return <span>{fmt.pct(f.allocation_subscriptions_bp / 10000, 0)} Assinaturas · {fmt.pct(1 - f.allocation_subscriptions_bp / 10000, 0)} Loja</span>;
  }
  return <span>{label}</span>;
}

function BasesCard({ data }: { data: MonthResult }) {
  const b = data.allocation_bases;
  if (!b) return null;
  const rows = [
    { label: 'Quantidade de pedidos', s: b.orders?.subscriptions, l: b.orders?.store, money: false, hint: 'boxes pagos · pedidos da loja e ração' },
    { label: 'Faturamento', s: b.revenue?.subscriptions, l: b.revenue?.store, money: true, hint: 'receita bruta de cada operação' },
    { label: 'Assinaturas e pedidos avulsos', s: b.units?.subscriptions, l: b.units?.store, money: false, hint: 'assinaturas ativas · pedidos da loja e ração' },
  ];
  return (
    <Card className="adm-section" flush title="Bases de rateio do mês" subtitle="Os critérios proporcionais dividem a despesa por estes números.">
      <div className="adm-table-wrap">
        <table className="adm-table">
          <thead><tr><th>Critério</th><th className="r">Assinaturas</th><th className="r">Loja</th><th className="r">Parte das Assinaturas</th></tr></thead>
          <tbody>
            {rows.map((r) => {
              const tot = (r.s ?? 0) + (r.l ?? 0);
              return (
                <tr key={r.label}>
                  <td><div className="adm-cell-title">{r.label}</div><div className="adm-cell-sub">{r.hint}</div></td>
                  <td className="r">{r.money ? fmt.money(r.s) : fmt.num(r.s)}</td>
                  <td className="r">{r.money ? fmt.money(r.l) : fmt.num(r.l)}</td>
                  <td className="r">{tot ? fmt.pct((r.s ?? 0) / tot) : <span className="adm-cell-sub">sem base</span>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function AllocationDrawer({ item, onClose, onSaved }: { item: CorporateFixed | null; onClose: () => void; onSaved: () => void }) {
  const { lookups } = useAdmin();
  const { busy, run } = useAction();
  const [method, setMethod] = useState('');
  const [subsPct, setSubsPct] = useState(0);
  const [reason, setReason] = useState('');
  const [loadedFor, setLoadedFor] = useState<number | null>(null);
  if (item && loadedFor !== item.id) {
    setLoadedFor(item.id);
    setMethod(item.allocation_method);
    setSubsPct(item.allocation_subscriptions_bp / 100);
    setReason('');
  }
  const save = () => item && run(async () => {
    await adminApi.patch(`/costs/${item.id}/`, {
      allocation_method: method, allocation_subscriptions_bp: Math.round(subsPct * 100), change_reason: reason,
    });
    setLoadedFor(null);
    onSaved();
  }, 'Rateio salvo');
  const valid = method !== 'manual' || (subsPct >= 0 && subsPct <= 100);
  return (
    <Drawer open={!!item} title={item ? `Rateio · ${item.name}` : ''} onClose={() => { setLoadedFor(null); onClose(); }}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} disabled={!valid} onClick={save}>Salvar</Btn></>}>
      {item && (
        <div className="adm-form">
          <Field label="Critério" wide>
            <select value={method} onChange={(e) => setMethod(e.target.value)}>
              {lookups?.cost_allocations?.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </Field>
          {method === 'manual' && (
            <>
              <Field label="Assinaturas">
                <span className="adm-input-affix adm-input-affix--end">
                  <input type="number" min={0} max={100} step="0.01" value={subsPct} onChange={(e) => setSubsPct(Number(e.target.value))} />
                  <span>%</span>
                </span>
              </Field>
              <Field label="Loja" hint="Sempre o que falta para 100%.">
                <span className="adm-input-affix adm-input-affix--end"><input value={Number((100 - subsPct).toFixed(2))} readOnly /><span>%</span></span>
              </Field>
              <p className="adm-cell-sub" style={{ gridColumn: '1 / -1' }}>
                {fmt.money(Math.round(item.value_cents * subsPct / 100))} para Assinaturas e {fmt.money(item.value_cents - Math.round(item.value_cents * subsPct / 100))} para a Loja por mês.
              </p>
            </>
          )}
          <Field label="Justificativa" hint="Fica no histórico do custo." wide>
            <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Ex.: loja concentra o uso do servidor" />
          </Field>
        </div>
      )}
    </Drawer>
  );
}
