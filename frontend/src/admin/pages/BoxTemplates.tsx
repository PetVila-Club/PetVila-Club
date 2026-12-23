import { useMemo, useState } from 'react';
import { adminApi, type BoxTemplate, type BoxTemplatePlan, useAdminApi } from '../api';
import { boxColor } from '../charts';
import { Badge, Btn, BulkBar, Card, ConfirmDelete, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, PageHeader, SelectAllBox, SelectBox, useAction, useBulk, useSelection } from '../ui';

interface Payload { plans: BoxTemplatePlan[]; can_edit: boolean }
type Editing = { plan: BoxTemplatePlan; template: BoxTemplate | null };

/** Modelos de box: as composições que já deram certo, com custo, valor na loja e estoque de hoje. */
export default function BoxTemplates() {
  const { data, error, reload } = useAdminApi<Payload>('/admin/box-templates/');
  const [editing, setEditing] = useState<Editing | null>(null);
  const [archived, setArchived] = useState(false);
  const plans = useMemo(() => (data?.plans ?? []).map((p) => ({ plan: p, rows: p.templates.filter((t) => t.is_active !== archived) })), [data, archived]);
  const all = plans.flatMap((p) => p.rows);
  const canEdit = !!data?.can_edit;
  const sel = useSelection(canEdit ? all.map((t) => t.id) : []);
  const bulk = useBulk();
  const setActive = async (on: boolean) => {
    await bulk.run(sel.selected, (id) => adminApi.patch(`/box-templates/${id}/`, { is_active: on }), on ? 'Modelos reativados' : 'Modelos arquivados');
    sel.clear();
    reload();
  };
  const removeAll = async () => {
    await bulk.run(sel.selected, (id) => adminApi.del(`/box-templates/${id}/`), 'Modelos excluídos');
    sel.clear();
    reload();
  };

  return (
    <div>
      <PageHeader title={archived ? 'Modelos de box · arquivados' : 'Modelos de box'}
        subtitle="Composições que você já validou, prontas para reusar. Para usar, abra o kit em Curadoria › Ver e trocar itens. Custo, valor na loja e estoque são os de hoje."
        actions={<>
          {canEdit && all.length > 0 && <label className="adm-check"><SelectAllBox sel={sel} /> Selecionar todos</label>}
          <Btn variant="ghost" onClick={() => { setArchived((v) => !v); sel.clear(); }}>{archived ? 'Ver ativos' : 'Ver arquivados'}</Btn></>} />
      <BulkBar sel={sel}>
        <Btn size="sm" busy={bulk.busy} onClick={() => setActive(archived)}>{archived ? 'Reativar' : 'Arquivar'}</Btn>
        <ConfirmDelete label="Excluir" busy={bulk.busy} onConfirm={removeAll} />
      </BulkBar>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-grid">
          {plans.map(({ plan, rows }, i) => (
            <Card key={plan.id} title={<><span className="adm-box-dot" style={{ background: boxColor(plan.code, i) }} />{plan.name}</>}
              subtitle={plan.target_cents !== null
                ? `Os itens precisam valer ${fmt.money(plan.target_cents)} na loja${plan.max_cost_cents !== null ? ` e custar até ${fmt.money(plan.max_cost_cents)}` : ''}`
                : plan.max_cost_cents !== null ? `Custo de até ${fmt.money(plan.max_cost_cents)}` : undefined}
              actions={canEdit && !archived && plan.slots.length > 0 ? <Btn size="sm" variant="primary" onClick={() => setEditing({ plan, template: null })}>Novo modelo</Btn> : undefined}>
              {rows.length === 0
                ? <EmptyState title={archived ? 'Nenhum modelo arquivado' : 'Nenhum modelo ainda'}>{!archived && 'Abra um kit que deu certo na Curadoria e clique em “Salvar como modelo”, ou monte um do zero aqui.'}</EmptyState>
                : <div className="adm-grid adm-grid--3">{rows.map((t) => (
                  <article key={t.id} className="adm-tile" style={{ alignContent: 'start' }}>
                    <div className="adm-tile__top"><strong>{canEdit && <SelectBox sel={sel} id={t.id} label={t.name} />} {t.name}</strong>
                      <Badge tone={t.problems.length ? 'warn' : 'ok'}>{t.problems.length ? 'Precisa de ajuste' : 'Pronto para usar'}</Badge></div>
                    <ul>{t.items.map((x) => <li key={x.sku_id}>{x.name}</li>)}</ul>
                    <div className="adm-tile__meta">
                      <span className={t.within_budget ? '' : 'adm-neg'}>custo {fmt.money(t.cost_cents)}</span>
                      <span className={t.reaches_value ? '' : 'adm-neg'}>na loja {fmt.money(t.value_cents)}</span>
                    </div>
                    <div className="adm-tile__meta">
                      <span>{t.boxes_possible === 1 ? 'estoque para 1 caixa' : `estoque para ${fmt.num(t.boxes_possible)} caixas`}</span>
                      {!!t.times_used && <span>{t.times_used === 1 ? 'usado em 1 kit' : `usado em ${fmt.num(t.times_used)} kits`}</span>}
                    </div>
                    {t.notes && <div className="adm-cell-sub">{t.notes}</div>}
                    {t.problems.length > 0 && <div className="adm-callout adm-callout--warn" style={{ fontSize: '0.78rem', padding: '0.4rem 0.55rem' }}>{t.problems.map((x) => <div key={x}>{x}</div>)}</div>}
                    {canEdit && <div className="adm-tile__actions"><Btn size="sm" onClick={() => setEditing({ plan, template: t })}>Editar</Btn></div>}
                  </article>
                ))}</div>}
            </Card>
          ))}
        </div>
      )}
      {editing && <Editor key={editing.template?.id ?? `novo-${editing.plan.id}`} {...editing} onClose={() => setEditing(null)}
        onSaved={() => { setEditing(null); reload(); }} />}
    </div>
  );
}

function Editor({ plan, template, onClose, onSaved }: Editing & { onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [name, setName] = useState(template?.name ?? '');
  const [notes, setNotes] = useState(template?.notes ?? '');
  const [picked, setPicked] = useState<number[]>(template?.items.map((i) => i.sku_id) ?? []);
  const [q, setQ] = useState('');
  const [onlyReady, setOnlyReady] = useState(true);
  // Produto do modelo que hoje não está em nenhuma vaga continua contando e pode ser tirado.
  const known = useMemo(() => {
    const m = new Map<number, { name: string; price_cents: number; cost_cents: number }>();
    template?.items.forEach((i) => m.set(i.sku_id, i));
    plan.slots.forEach((s) => s.products.forEach((p) => m.set(p.sku_id, p)));
    return m;
  }, [plan, template]);
  const inSlots = new Set(plan.slots.flatMap((s) => s.products.map((p) => p.sku_id)));
  const orphans = picked.filter((id) => !inSlots.has(id));
  const toggle = (id: number) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  const value = picked.reduce((n, id) => n + (known.get(id)?.price_cents ?? 0), 0);
  const cost = picked.reduce((n, id) => n + (known.get(id)?.cost_cents ?? 0), 0);
  const missing = plan.target_cents !== null ? plan.target_cents - value : 0;
  const over = plan.max_cost_cents !== null && cost > plan.max_cost_cents;
  const term = q.trim().toLowerCase();
  const save = () => run(async () => {
    const body = { name, notes, sku_ids: picked };
    if (template) await adminApi.patch(`/box-templates/${template.id}/`, body);
    else await adminApi.post('/box-templates/', { ...body, plan_id: plan.id });
    onSaved();
  }, template ? 'Modelo atualizado' : 'Modelo criado');
  return (
    <Drawer open wide title={template ? `Editar modelo · ${plan.name}` : `Novo modelo · ${plan.name}`} onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" busy={busy} disabled={!name.trim() || !picked.length} onClick={save}>Salvar modelo</Btn></>}>
      <div className="adm-grid">
        <div className="adm-form">
          <Field label="Nome do modelo"><input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} placeholder="Ex.: Corda e mordedor" /></Field>
          <Field label="Observação (opcional)"><input value={notes} maxLength={1000} onChange={(e) => setNotes(e.target.value)} placeholder="Ex.: bom para cão que rói tudo" /></Field>
        </div>
        <div className="adm-grid adm-grid--3">
          <Kpi label="Itens escolhidos" value={fmt.num(picked.length)} />
          <Kpi label="Valor na loja" value={fmt.money(value)} tone={picked.length && missing > 0 ? 'warn' : undefined}
            hint={plan.target_cents === null ? undefined : missing > 0 ? `faltam ${fmt.money(missing)} para o preço do box` : `chega aos ${fmt.money(plan.target_cents)} do box`} />
          <Kpi label="Custo" value={fmt.money(cost)} tone={over ? 'danger' : undefined}
            hint={plan.max_cost_cents === null ? undefined : over ? `${fmt.money(cost - plan.max_cost_cents)} acima do limite` : `limite ${fmt.money(plan.max_cost_cents)}`} />
        </div>
        <div className="adm-row" style={{ flexWrap: 'wrap' }}>
          <input className="adm-search" type="search" placeholder="Buscar produto…" value={q} onChange={(e) => setQ(e.target.value)} />
          <label className="adm-check"><input type="checkbox" checked={onlyReady} onChange={(e) => setOnlyReady(e.target.checked)} /> Só os que podem ir no box hoje</label>
        </div>
        {orphans.length > 0 && <div className="adm-callout adm-callout--warn">
          {orphans.map((id) => <div key={id} className="adm-row">{known.get(id)?.name}: não pode mais entrar neste box. <Btn size="sm" variant="ghost" onClick={() => toggle(id)}>Tirar</Btn></div>)}
        </div>}
        {plan.slots.map((slot) => {
          const rows = slot.products.filter((p) => picked.includes(p.sku_id)
            || ((!onlyReady || !p.problem) && (!term || `${p.name} ${p.code}`.toLowerCase().includes(term))));
          const has = slot.products.some((p) => picked.includes(p.sku_id));
          return (
            <div key={slot.id} className="adm-sub-card">
              <div className="adm-row" style={{ justifyContent: 'space-between' }}><strong>{slot.label}</strong>
                {!has && <Badge tone="warn">escolha pelo menos um</Badge>}</div>
              <div className="adm-table-wrap">
                <table className="adm-table">
                  <thead><tr><th style={{ width: 36 }}></th><th>Produto</th><th className="r">Disponível</th><th className="r">Preço na loja</th><th className="r">Custo</th></tr></thead>
                  <tbody>
                    {rows.length === 0 && <tr><td colSpan={5} className="adm-cell-sub">Nenhum produto aqui com este filtro.</td></tr>}
                    {rows.map((p) => (
                      <tr key={p.sku_id}>
                        <td><input type="checkbox" aria-label={`Usar ${p.name}`} checked={picked.includes(p.sku_id)} onChange={() => toggle(p.sku_id)} /></td>
                        <td>{p.name}<div className="adm-cell-sub">{p.code} · {p.category}{p.problem && <> · <Badge tone="warn">{p.problem}</Badge></>}</div></td>
                        <td className="r">{fmt.num(p.available)}</td>
                        <td className="r">{p.price_cents ? fmt.money(p.price_cents) : 'não soma'}</td>
                        <td className="r">{fmt.money(p.cost_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          );
        })}
      </div>
    </Drawer>
  );
}
