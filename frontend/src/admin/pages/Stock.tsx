import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import type { Option } from '../api';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, PageHeader, Tabs, useAction } from '../ui';

interface Level { sku_id: number; sku_code: string; name: string; physical: number; reserved: number; available: number; damaged: number; quarantine: number; in_transit: number; updated_at: string }
interface LotRow { id: number; code: string; sku_code: string; name: string; expires_on: string | null; days_to_expire: number | null; received_on: string; quantity_received: number; quantity_remaining: number; storage_conditions: string; is_blocked: boolean }
interface Movement { id: number; created_at: string; kind: string; kind_label: string; sku_code: string; name: string; quantity: number; lot: string; reason: string; actor: string; reference: string }

function LevelDrawer({ level, onClose, onChange }: { level: Level; onClose: () => void; onChange: () => void }) {
  const { busy, run } = useAction();
  const [mode, setMode] = useState<'receive' | 'inspect'>(level.quarantine > 0 ? 'inspect' : 'receive');
  const [qty, setQty] = useState('');
  const [lot, setLot] = useState('');
  const [expires, setExpires] = useState('');
  const [storage, setStorage] = useState('');
  const [approved, setApproved] = useState(true);
  const [reason, setReason] = useState('');
  const n = Number(qty);
  const submit = () => run(async () => {
    if (mode === 'receive') await adminApi.post(`/stock/${level.sku_id}/receive/`, { quantity: n, lot_code: lot, expires_on: expires || null, storage });
    else await adminApi.post(`/stock/${level.sku_id}/inspect/`, { quantity: n, approved, reason });
    onChange(); onClose();
  }, mode === 'receive' ? 'Entrada registrada' : approved ? 'Itens aprovados e de volta ao estoque vendável' : 'Itens reprovados e baixados como avaria');
  return (
    <Drawer open title={`${level.name} · ${level.sku_code}`} onClose={onClose}>
      <div className="adm-grid">
        <p>Físico {level.physical} · reservado {level.reserved} · <strong>disponível {level.available}</strong> · em inspeção {level.quarantine} · avariado {level.damaged}</p>
        <Tabs value={mode} onChange={setMode} items={[{ value: 'receive', label: 'Entrada com lote' }, { value: 'inspect', label: `Inspeção de devolução (${level.quarantine})` }]} />
        {mode === 'receive' ? (
          <div className="adm-form">
            <Field label="Quantidade recebida"><input type="number" min="1" value={qty} onChange={(e) => setQty(e.target.value)} /></Field>
            <Field label="Lote (opcional)"><input value={lot} onChange={(e) => setLot(e.target.value)} /></Field>
            <Field label="Validade (opcional)"><input type="date" value={expires} onChange={(e) => setExpires(e.target.value)} /></Field>
            <Field label="Armazenamento (opcional)"><input value={storage} onChange={(e) => setStorage(e.target.value)} placeholder="Ex.: local seco, até 25 °C" /></Field>
          </div>
        ) : level.quarantine === 0 ? <p className="adm-muted">Nada aguardando inspeção neste item.</p> : (
          <div className="adm-form">
            <Field label="Quantidade inspecionada"><input type="number" min="1" max={level.quarantine} value={qty} onChange={(e) => setQty(e.target.value)} /></Field>
            <Field label="Resultado"><select value={approved ? '1' : '0'} onChange={(e) => setApproved(e.target.value === '1')}>
              <option value="1">Aprovado: volta a vendável</option><option value="0">Reprovado: baixa como avaria</option></select></Field>
            <Field label="Laudo / motivo" wide><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          </div>
        )}
        {(mode === 'receive' || level.quarantine > 0) && <div><Btn variant="primary" busy={busy}
          disabled={!(n > 0) || (mode === 'inspect' && (n > level.quarantine || reason.trim().length < 3))} onClick={submit}>
          {mode === 'receive' ? 'Registrar entrada' : 'Registrar inspeção'}</Btn></div>}
      </div>
    </Drawer>
  );
}

function Levels() {
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState('');
  const [open, setOpen] = useState<Level | null>(null);
  const params = new URLSearchParams();
  if (q.trim()) params.set('q', q.trim());
  if (filter) params.set('filter', filter);
  const { data, error, loading, reload } = useAdminApi<{ levels: Level[]; can_edit: boolean; totals: { quarantine: number; damaged: number } }>(`/admin/stock/?${params}`);
  return (
    <>
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Itens na lista" value={fmt.num(data?.levels.length)} />
        <Kpi label="Aguardando inspeção" value={fmt.num(data?.totals.quarantine)} tone={data?.totals.quarantine ? 'warn' : undefined} />
        <Kpi label="Avariados" value={fmt.num(data?.totals.damaged)} />
      </div>
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Produto ou SKU" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filtro"><option value="">Todos</option><option value="quarantine">Em inspeção</option><option value="damaged">Com avaria</option></select>
      </div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.levels.length === 0 ? <EmptyState title="Nada encontrado" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
            <thead><tr><th>Produto</th><th className="r">Físico</th><th className="r">Reservado</th><th className="r">Disponível</th><th className="r">Em inspeção</th><th className="r">Avariado</th><th>Atualizado</th></tr></thead>
            <tbody>{data.levels.map((l) => (
              <tr key={l.sku_id} className={data.can_edit ? 'is-click' : ''} onClick={() => data.can_edit && setOpen(l)}>
                <td className="adm-cell-title">{l.name}<div className="adm-cell-sub">{l.sku_code}</div></td>
                <td className="r">{l.physical}</td><td className="r">{l.reserved}</td><td className="r"><strong>{l.available}</strong></td>
                <td className="r">{l.quarantine ? <Badge tone="warn">{l.quarantine}</Badge> : '—'}</td><td className="r">{l.damaged || '—'}</td>
                <td>{fmt.date(l.updated_at)}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      {open && <LevelDrawer level={open} onClose={() => setOpen(null)} onChange={reload} />}
    </>
  );
}

function Lots() {
  const [filter, setFilter] = useState('open');
  const [q, setQ] = useState('');
  const params = new URLSearchParams({ filter });
  if (q.trim()) params.set('q', q.trim());
  const { data, error, loading, reload } = useAdminApi<{ lots: LotRow[]; can_edit: boolean }>(`/admin/lots/?${params}`);
  const { busy, run } = useAction();
  const toggle = (lot: LotRow) => {
    const reason = window.prompt(lot.is_blocked ? 'Motivo da liberação do lote' : 'Motivo do bloqueio (qualidade)');
    if (reason?.trim()) run(async () => { await adminApi.patch(`/lots/${lot.id}/`, { is_blocked: !lot.is_blocked, reason }); await reload(); }, lot.is_blocked ? 'Lote liberado' : 'Lote bloqueado');
  };
  return (
    <>
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Lote, produto ou SKU" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filtro">
          <option value="open">Com saldo</option><option value="expiring">Vencem em 60 dias</option><option value="blocked">Bloqueados</option><option value="all">Todos</option></select>
      </div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.lots.length === 0 ? <EmptyState title="Nenhum lote" >Lotes são criados ao registrar uma entrada com código de lote.</EmptyState> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
            <thead><tr><th>Lote</th><th>Produto</th><th>Validade</th><th>Recebido</th><th className="r">Saldo</th><th>Situação</th><th /></tr></thead>
            <tbody>{data.lots.map((l) => (
              <tr key={l.id}>
                <td className="adm-cell-title">{l.code}{l.storage_conditions && <div className="adm-cell-sub">{l.storage_conditions}</div>}</td>
                <td>{l.name}<div className="adm-cell-sub">{l.sku_code}</div></td>
                <td>{fmt.date(l.expires_on)}{l.days_to_expire !== null && l.days_to_expire <= 60 && <div><Badge tone={l.days_to_expire < 0 ? 'danger' : 'warn'}>{l.days_to_expire < 0 ? 'vencido' : `${l.days_to_expire} dias`}</Badge></div>}</td>
                <td>{fmt.date(l.received_on)}</td><td className="r">{l.quantity_remaining} / {l.quantity_received}</td>
                <td>{l.is_blocked ? <Badge tone="danger">Bloqueado</Badge> : <Badge tone="ok">Liberado</Badge>}</td>
                <td className="r">{data.can_edit && <Btn size="sm" busy={busy} onClick={() => toggle(l)}>{l.is_blocked ? 'Liberar' : 'Bloquear'}</Btn>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
    </>
  );
}

function Movements() {
  const [kind, setKind] = useState('');
  const [q, setQ] = useState('');
  const params = new URLSearchParams();
  if (kind) params.set('kind', kind);
  if (q.trim()) params.set('q', q.trim());
  const { data, error, loading, reload } = useAdminApi<{ kinds: Option[]; movements: Movement[] }>(`/admin/stock-movements/?${params}`);
  return (
    <>
      <div className="adm-row adm-section">
        <input className="adm-search" type="search" placeholder="Produto, SKU, motivo ou referência" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Tipo"><option value="">Todos os tipos</option>{data?.kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}</select>
      </div>
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.movements.length === 0 ? <EmptyState title="Nenhum movimento" /> : (
          <div className="adm-table-wrap" style={{ opacity: loading ? 0.6 : 1 }}><table className="adm-table">
            <thead><tr><th>Quando</th><th>Tipo</th><th>Produto</th><th className="r">Qtd.</th><th>Lote</th><th>Motivo</th><th>Quem</th></tr></thead>
            <tbody>{data.movements.map((m) => (
              <tr key={m.id}><td>{dateTime(m.created_at)}</td><td>{m.kind_label}</td><td>{m.name}<div className="adm-cell-sub">{m.sku_code}</div></td>
                <td className="r">{m.quantity > 0 && m.kind === 'adjust' ? '+' : ''}{m.quantity}</td><td>{m.lot || '—'}</td>
                <td>{m.reason}{m.reference && <div className="adm-cell-sub">{m.reference}</div>}</td><td>{m.actor}</td></tr>))}</tbody>
          </table></div>
        )}
      </Card>
    </>
  );
}

export default function Stock() {
  const [tab, setTab] = useState<'levels' | 'lots' | 'moves'>('levels');
  return (
    <div>
      <PageHeader title="Estoque" subtitle="Saldos por item, entrada de mercadoria com lote e validade, inspeção de devoluções, bloqueio de lotes e histórico de movimentos. Para ajustar a quantidade disponível de um produto, use também Produtos e estoque." />
      <Tabs value={tab} onChange={setTab} items={[{ value: 'levels', label: 'Saldos' }, { value: 'lots', label: 'Lotes e validade' }, { value: 'moves', label: 'Movimentos' }]} />
      {tab === 'levels' ? <Levels /> : tab === 'lots' ? <Lots /> : <Movements />}
    </div>
  );
}
