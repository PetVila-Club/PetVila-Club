import { useMemo, useState } from 'react';
import { useApi } from '../../lib/useApi';
import { adminApi, type CostItem } from '../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, PageHeader, useAction, useAdmin } from '../ui';

type Draft = Partial<CostItem>;
const today = () => new Date().toISOString().slice(0, 10).replace(/-\d{2}$/, '-01');

const KIND_HELP: Record<string, string> = {
  fixed: 'Entra todo mês enquanto estiver vigente (aluguel, equipe, sistemas).',
  one_off: 'Entra uma vez, no mês de início (ex.: compra de equipamento).',
  per_box: 'Multiplicado pelos boxes pagos no mês (embalagem, brinde, frete médio do box).',
  per_order: 'Multiplicado pelos pedidos da loja pagos no mês (embalagem, frete médio).',
  percent_revenue: 'Percentual sobre a receita bruta do mês. Use categoria Impostos para o Simples.',
};

export default function Costs() {
  const { lookups } = useAdmin();
  const { data, error, reload } = useApi<CostItem[]>('/admin/costs/');
  const [draft, setDraft] = useState<Draft | null>(null);
  const { busy, run } = useAction();

  const summary = useMemo(() => {
    const active = (data || []).filter((c) => c.is_active && (!c.ends_on || c.ends_on >= new Date().toISOString().slice(0, 10)));
    return {
      fixed: active.filter((c) => c.kind === 'fixed').reduce((a, c) => a + c.amount_cents, 0),
      perBox: active.filter((c) => c.kind === 'per_box' && !c.plan).reduce((a, c) => a + c.amount_cents, 0),
      perOrder: active.filter((c) => c.kind === 'per_order').reduce((a, c) => a + c.amount_cents, 0),
      pct: active.filter((c) => c.kind === 'percent_revenue').reduce((a, c) => a + c.rate_bp, 0) / 10000,
    };
  }, [data]);

  const save = () => run(async () => {
    const body = { ...draft };
    if (draft?.id) await adminApi.patch(`/costs/${draft.id}/`, body);
    else await adminApi.post('/costs/', body);
    setDraft(null);
    reload();
  }, 'Custo salvo');

  const remove = (c: CostItem) => {
    if (!window.confirm(`Excluir o custo "${c.name}"? Para manter o histórico, prefira definir a data final.`)) return;
    run(async () => { await adminApi.del(`/costs/${c.id}/`); reload(); }, 'Custo excluído');
  };

  const set = (patch: Draft) => setDraft((d) => ({ ...d, ...patch }));

  return (
    <div>
      <PageHeader title="Custos da operação"
        subtitle="Tudo que não nasce de um pedido: equipe, aluguel, sistemas, embalagem, frete médio e impostos. Entra no resultado do mês e nas premissas da projeção."
        actions={<Btn variant="primary" onClick={() => setDraft({ kind: 'fixed', category: 'other', amount_cents: 0, rate_bp: 0, starts_on: today(), is_active: true })}>Novo custo</Btn>} />

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Custos fixos por mês" value={fmt.money(summary.fixed)} />
        <Kpi label="Custo por box (todos)" value={fmt.money(summary.perBox)} />
        <Kpi label="Custo por pedido da loja" value={fmt.money(summary.perOrder)} />
        <Kpi label="% sobre a receita" value={fmt.pct(summary.pct, 2)} />
      </div>

      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.length === 0 ? (
          <EmptyState title="Nenhum custo cadastrado">Comece pelos fixos do mês (equipe, aluguel, sistemas) e pelo imposto sobre a receita.</EmptyState>
        ) : (
          <div className="adm-table-wrap">
            <table className="adm-table">
              <thead><tr><th>Custo</th><th>Categoria</th><th>Tipo</th><th className="r">Valor</th><th>Vigência</th><th /></tr></thead>
              <tbody>
                {data.map((c) => (
                  <tr key={c.id} className="is-click" onClick={() => setDraft(c)}>
                    <td><div className="adm-cell-title">{c.name}</div>{c.plan_name && <div className="adm-cell-sub">só {c.plan_name}</div>}</td>
                    <td>{c.category_label}</td>
                    <td>{c.kind_label}</td>
                    <td className="r">{c.kind === 'percent_revenue' ? fmt.pct(c.rate_bp / 10000, 2) : fmt.money(c.amount_cents)}</td>
                    <td className="adm-cell-sub">{fmt.date(c.starts_on)} {c.ends_on ? `a ${fmt.date(c.ends_on)}` : 'em diante'}
                      {!c.is_active && <> · <Badge tone="danger">inativo</Badge></>}</td>
                    <td className="r"><Btn size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); remove(c); }}>Excluir</Btn></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Drawer open={!!draft} title={draft?.id ? 'Editar custo' : 'Novo custo'} onClose={() => setDraft(null)}
        footer={<><Btn onClick={() => setDraft(null)}>Cancelar</Btn><Btn variant="primary" busy={busy} onClick={save}>Salvar</Btn></>}>
        {draft && (
          <div className="adm-form">
            <Field label="Nome" wide><input value={draft.name || ''} onChange={(e) => set({ name: e.target.value })} placeholder="Ex.: Contador" /></Field>
            <Field label="Categoria">
              <select value={draft.category} onChange={(e) => set({ category: e.target.value })}>
                {lookups?.cost_categories.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </Field>
            <Field label="Tipo" hint={KIND_HELP[draft.kind || 'fixed']}>
              <select value={draft.kind} onChange={(e) => set({ kind: e.target.value })}>
                {lookups?.cost_kinds.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </Field>
            {draft.kind === 'percent_revenue' ? (
              <Field label="Percentual da receita">
                <span className="adm-input-affix adm-input-affix--end">
                  <input type="number" step="0.01" value={(draft.rate_bp || 0) / 100} onChange={(e) => set({ rate_bp: Math.round(Number(e.target.value) * 100) })} />
                  <span>%</span>
                </span>
              </Field>
            ) : (
              <Field label={draft.kind === 'per_box' ? 'Valor por box' : draft.kind === 'per_order' ? 'Valor por pedido' : 'Valor mensal'}>
                <MoneyInput value={draft.amount_cents} onChange={(v) => set({ amount_cents: v ?? 0 })} />
              </Field>
            )}
            {draft.kind === 'per_box' && (
              <Field label="Só para o box" hint="Vazio = vale para todos os boxes.">
                <select value={draft.plan ?? ''} onChange={(e) => set({ plan: e.target.value ? Number(e.target.value) : null })}>
                  <option value="">Todos os boxes</option>
                  {lookups?.plans.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </Field>
            )}
            <Field label="Vigente a partir de"><input type="date" value={draft.starts_on || ''} onChange={(e) => set({ starts_on: e.target.value })} /></Field>
            <Field label="Vigente até" hint="Vazio = sem data para acabar."><input type="date" value={draft.ends_on || ''} onChange={(e) => set({ ends_on: e.target.value || null })} /></Field>
            <Field label="Observações" wide><textarea value={draft.notes || ''} onChange={(e) => set({ notes: e.target.value })} /></Field>
            <label className="adm-check"><input type="checkbox" checked={draft.is_active ?? true} onChange={(e) => set({ is_active: e.target.checked })} /> Ativo</label>
          </div>
        )}
      </Drawer>
    </div>
  );
}
