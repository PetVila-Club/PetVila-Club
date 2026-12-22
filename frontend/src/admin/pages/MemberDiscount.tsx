import { useEffect, useState } from 'react';
import { adminApi, type MemberDiscountData } from '../api';
import { Badge, Btn, Card, Drawer, ErrorBox, Field, fmt, Kpi, Loading, useAction, useAdmin } from '../ui';

// Desconto fixo de membro (21/12/2026): uma porcentagem para a loja; o preço de membro sai do preço público.

const pct = (bp: number) => `${(bp / 100).toLocaleString('pt-BR')}%`;
const LIMIT: Record<string, string> = { cost: 'limitado pelo custo', min_price: 'limitado pelo preço mínimo', recurring: 'limitado pelo custo na ração recorrente' };

export function MemberDiscountCard({ currentBp, onChanged }: { currentBp: number | null; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const { me } = useAdmin();
  const gestor = !!me?.roles.includes('gestor') || !!me?.is_superuser;
  return (
    <Card className="adm-section" title={<>Desconto de membro {currentBp === null ? <Badge tone="warn">desligado</Badge> : <Badge tone="ok">{pct(currentBp)}</Badge>}</>}
      subtitle={currentBp === null
        ? 'Defina uma porcentagem e o preço de membro passa a ser calculado sozinho: no produto você preenche só o preço.'
        : 'O preço de membro é calculado sozinho a partir do preço de cada produto. Categorias podem ter a própria porcentagem em Metas de margem.'}
      actions={<Btn variant="primary" onClick={() => setOpen(true)}>{!gestor ? 'Ver desconto' : currentBp === null ? 'Definir desconto' : 'Mudar desconto'}</Btn>}>
      <MemberDiscountDrawer open={open} onClose={() => setOpen(false)} onSaved={() => { setOpen(false); onChanged(); }} />
    </Card>
  );
}

function MemberDiscountDrawer({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: () => void }) {
  const { reloadLookups } = useAdmin();
  const { busy, run } = useAction();
  const [data, setData] = useState<MemberDiscountData | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [value, setValue] = useState<string | null>(null);
  const [replace, setReplace] = useState(true);
  const [reason, setReason] = useState('');
  const [onlyAlerts, setOnlyAlerts] = useState(false);
  const typed = value === null || value.trim() === '' ? null : Math.round(Number(value.replace(',', '.')) * 100);
  const invalid = value !== null && (typed === null || Number.isNaN(typed) || typed < 0 || typed > 9000);

  useEffect(() => { if (open) { setData(null); setError(null); setValue(null); setReplace(true); setReason(''); setOnlyAlerts(false); } }, [open]);
  useEffect(() => {
    if (!open || invalid) return;
    let alive = true;
    const t = setTimeout(() => {
      adminApi.get<MemberDiscountData>(`/pricing/member-discount/?${typed === null ? '' : `bp=${typed}&`}include_manual=${replace ? 1 : 0}`)
        .then((d) => { if (alive) { setData(d); setError(null); } }).catch((e: Error) => { if (alive) setError(e); });
    }, 250);
    return () => { alive = false; clearTimeout(t); };
  }, [open, typed, invalid, replace]);

  const bp = typed ?? data?.bp ?? 0;
  const stale = !data || data.bp !== bp;
  const send = (body: Record<string, unknown>, msg: string) => run(async () => {
    await adminApi.post('/pricing/member-discount/', { ...body, reason });
    reloadLookups();
    onSaved();
  }, msg);
  const s = data?.summary;
  const rows = (data?.rows ?? []).filter((r) => !onlyAlerts || r.limited_by || r.below_min_margin || r.goes_up || r.without_cost);
  return (
    <Drawer open={open} wide title="Desconto de membro na loja" onClose={onClose}
      footer={<>
        {data?.can_edit && data.current_bp !== null && <Btn variant="ghost" busy={busy} onClick={() => send({ bp: null }, 'Desconto fixo desligado. Os preços de membro ficaram como estavam.')}>Desligar</Btn>}
        <Btn onClick={onClose}>{data?.can_edit ? 'Cancelar' : 'Fechar'}</Btn>
        {data?.can_edit && <Btn variant="primary" busy={busy} disabled={invalid || stale} onClick={() => send({ bp, include_manual: replace }, 'Desconto de membro salvo')}>
          Aplicar {pct(bp)}</Btn>}</>}>
      {error ? <ErrorBox error={error} /> : !data || !s ? <Loading /> : <>
        <div className="adm-form">
          <Field label="Desconto para membros (%)" hint={<>Boxes à venda: {data.boxes.discounts.map((d) => `${d.label} ${pct(d.bp)}`).join(', ') || 'nenhum'}. Média dos que têm desconto: {pct(data.boxes.average_bp)}.</>}>
            <input type="number" min={0} max={90} step="0.5" disabled={!data.can_edit} value={value ?? String(data.bp / 100)} onChange={(e) => setValue(e.target.value)} />
          </Field>
          <Field label="Motivo (fica na auditoria)" wide><input value={reason} disabled={!data.can_edit} onChange={(e) => setReason(e.target.value)} /></Field>
        </div>
        {invalid && <div className="adm-callout adm-callout--danger">Use um desconto entre 0% e 90%.</div>}
        {(s.manual > 0) && <label className="adm-check" style={{ margin: '0.8rem 0' }}><input type="checkbox" checked={replace} disabled={!data.can_edit} onChange={(e) => setReplace(e.target.checked)} />
          {' '}Trocar também os {s.manual} preços de membro que foram digitados à mão</label>}
        {data.categories.length > 0 && <div className="adm-callout" style={{ marginBottom: '0.8rem' }}>
          Categorias com porcentagem própria, que vale no lugar desta: {data.categories.map((c) => `${c.name} ${pct(c.bp)}`).join(', ')}. Para mudar, use Metas de margem.</div>}
        <div className="adm-grid adm-grid--kpi">
          <Kpi label="Preços que mudam" value={fmt.num(s.changes)} hint={`de ${s.skus} produtos com preço`} />
          <Kpi label="Desconto não cabe inteiro" value={fmt.num(s.limited)} hint="param no custo ou no preço mínimo" tone={s.limited ? 'warn' : 'ok'} />
          <Kpi label="Abaixo da margem mínima" value={fmt.num(s.below_min_margin)} hint="no preço de membro" tone={s.below_min_margin ? 'warn' : 'ok'} />
          <Kpi label="Membro paga mais que hoje" value={fmt.num(s.goes_up)} hint="tinham desconto maior" tone={s.goes_up ? 'warn' : 'ok'} />
        </div>
        <label className="adm-check" style={{ margin: '0.8rem 0' }}><input type="checkbox" checked={onlyAlerts} onChange={(e) => setOnlyAlerts(e.target.checked)} /> Mostrar só os que pedem atenção</label>
        <div className="adm-table-wrap" style={{ opacity: stale ? 0.5 : 1 }}>
          <table className="adm-table adm-table--dense">
            <thead><tr><th>Produto</th><th className="r">Preço</th><th className="r">Membro hoje</th><th className="r">Membro novo</th><th>Observação</th></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.id}>
                <td><div className="adm-cell-title">{r.name}</div><div className="adm-cell-sub">{r.code}{!r.is_active && ' · inativo'}</div></td>
                <td className="r">{fmt.money(r.price_cents)}</td><td className="r">{r.before_cents ? fmt.money(r.before_cents) : '—'}</td>
                <td className="r"><strong>{r.after_cents ? fmt.money(r.after_cents) : 'sem desconto'}</strong>{!r.manual && r.discount_bp !== data.bp && <div className="adm-cell-sub">{pct(r.discount_bp)} da categoria</div>}</td>
                <td>{r.manual && <Badge>à mão</Badge>} {r.limited_by && <Badge tone="warn">{LIMIT[r.limited_by]}</Badge>} {r.below_min_margin && <Badge tone="warn">abaixo da margem mínima</Badge>} {r.goes_up && <Badge tone="info">sobe para o membro</Badge>} {r.without_cost && <Badge tone="warn">sem custo cadastrado</Badge>}</td>
              </tr>))}
              {!rows.length && <tr><td colSpan={5} className="adm-cell-sub">Nenhum produto aqui.</td></tr>}</tbody>
          </table>
        </div>
      </>}
    </Drawer>
  );
}
