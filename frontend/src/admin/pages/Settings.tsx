import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import { FreeShippingCard } from './FreeShipping';
import { MelhorEnvioCard } from './MelhorEnvio';
import { NotaFiscalCard } from './NotaFiscal';
import { Badge, Btn, Card, Drawer, EmptyState, ErrorBox, Field, fmt, Loading, MoneyInput, PageHeader, Tabs, useAction, useAdmin } from '../ui';

type Value = number | boolean | string | string[];
interface SettingRow { key: string; value: Value; default: Value; description: string; customized: boolean; updated_at: string | null; type: string }
interface Zone { id: number; name: string; cep_start: string; cep_end: string; price_cents: number; eta_days: number; free_above_cents: number | null; is_active: boolean }
interface Integrations {
  asaas: { mode: string; label: string; base_url: string; webhook_token_set: boolean; webhook_url: string; last_event_at: string | null; last_event_type: string | null; events_7d: number; errors: number };
  email: { provider: string; from: string; reply_to: string; sent_7d: number; failed_7d: number; pending: number; last_sent_at: string | null };
}

const LABELS: Record<string, string> = {
  kit_models_max_active_per_plan: 'Modelos de kit ativos por box (máximo)',
  variety_window_cycles: 'Ciclos sem repetir o mesmo item no kit',
  cutoff_days_before_billing: 'Dias antes da cobrança em que o ciclo fecha',
  dog_required_fields: 'Campos obrigatórios do perfil do cão',
  fiscal_required_for_shipping: 'Exigir nota fiscal autorizada para expedir',
  refund_limit_cents_financeiro: 'Alçada de estorno do financeiro',
  store_order_expiration_hours: 'Horas para cancelar pedido da loja não pago',
  support_sla_hours: 'Prazo de retorno do atendimento (horas)',
  subscriber_price_enabled: 'Aplicar preço de membro a assinantes em dia',
  payment_fee_rate: 'Taxa média do meio de pagamento',
  low_stock_threshold: 'Estoque baixo abaixo de (unidades)',
  originals_enabled: 'PetVila Originals ligados',
  melhorenvio_quote_enabled: 'Frete pelo Melhor Envio no checkout',
  melhorenvio_handling_days: 'Dias de separação somados ao prazo do frete',
  melhorenvio_allow_content_declaration: 'Etiqueta real sem NF-e (declaração de conteúdo)',
  melhorenvio_auto_ship_on_post: 'Confirmar envio sozinho quando a transportadora postar',
  food_recurring_discount_rate: 'Desconto da ração todo mês',
  food_recurring_discount_with_member_price: 'Desconto da ração todo mês soma com preço de membro',
};
const isMoney = (k: string) => k.endsWith('_cents');
const isRate = (k: string) => k.endsWith('_rate');

function show(s: SettingRow): string {
  if (typeof s.value === 'boolean') return s.value ? 'Sim' : 'Não';
  if (Array.isArray(s.value)) return s.value.join(', ');
  if (isMoney(s.key)) return fmt.money(s.value as number);
  if (isRate(s.key)) return fmt.pct(s.value as number, 2);
  return String(s.value);
}

function SettingEditor({ s, onDone }: { s: SettingRow; onDone: () => void }) {
  const { busy, run } = useAction();
  const [v, setV] = useState<Value>(s.value);
  const save = (value: Value) => run(async () => { await adminApi.patch(`/settings/${s.key}/`, { value }); onDone(); }, 'Parâmetro salvo');
  return (
    <div className="adm-row">
      {typeof s.value === 'boolean' ? <select value={v ? '1' : '0'} onChange={(e) => setV(e.target.value === '1')}><option value="1">Sim</option><option value="0">Não</option></select>
        : Array.isArray(s.value) ? <input value={(v as string[]).join(', ')} onChange={(e) => setV(e.target.value.split(',').map((x) => x.trim()).filter(Boolean))} />
          : isMoney(s.key) ? <MoneyInput value={v as number} onChange={(c) => setV(c ?? 0)} />
            : isRate(s.key) ? <input type="number" step="0.01" min="0" value={Number(((v as number) * 100).toFixed(4))} onChange={(e) => setV((Number(e.target.value) || 0) / 100)} />
              : <input type="number" min="0" step={typeof s.default === 'number' && !Number.isInteger(s.default) ? '0.01' : '1'} value={v as number} onChange={(e) => setV(Number(e.target.value))} />}
      {isRate(s.key) && <span>%</span>}
      <Btn size="sm" variant="primary" busy={busy} onClick={() => save(v)}>Salvar</Btn>
      {s.customized && JSON.stringify(s.value) !== JSON.stringify(s.default) && <Btn size="sm" variant="ghost" busy={busy} onClick={() => save(s.default)}>Voltar ao padrão</Btn>}
    </div>
  );
}

function SettingsTab() {
  const { data, error, reload } = useAdminApi<{ settings: SettingRow[]; can_edit: boolean }>('/admin/settings/');
  const [edit, setEdit] = useState<string | null>(null);
  return (
    <Card className="adm-section" flush>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-table-wrap"><table className="adm-table">
          <thead><tr><th>Parâmetro</th><th>Valor</th><th /></tr></thead>
          <tbody>{data.settings.map((s) => (
            <tr key={s.key}>
              <td className="adm-cell-title">{LABELS[s.key] || s.key}<div className="adm-cell-sub">{s.description}</div></td>
              <td>{edit === s.key ? <SettingEditor s={s} onDone={() => { setEdit(null); reload(); }} /> : <>{show(s)} {s.customized && <Badge tone="info">ajustado</Badge>}</>}</td>
              <td className="r">{data.can_edit && edit !== s.key && <Btn size="sm" onClick={() => setEdit(s.key)}>Alterar</Btn>}</td>
            </tr>))}</tbody>
        </table></div>
      )}
    </Card>
  );
}

function ZoneForm({ zone, onClose, onSaved }: { zone: Partial<Zone>; onClose: () => void; onSaved: () => void }) {
  const { busy, run } = useAction();
  const [z, setZ] = useState<Partial<Zone>>({ is_active: true, ...zone });
  const save = () => run(async () => {
    const body = { ...z, cep_start: (z.cep_start || '').replace(/\D/g, ''), cep_end: (z.cep_end || '').replace(/\D/g, '') };
    if (z.id) await adminApi.patch(`/shipping-zones/${z.id}/`, body); else await adminApi.post('/shipping-zones/', body);
    onSaved(); onClose();
  }, 'Região de frete salva');
  return (
    <Drawer open title={z.id ? `Frete · ${z.name}` : 'Nova região de frete'} onClose={onClose} footer={<Btn variant="primary" busy={busy} onClick={save}>Salvar</Btn>}>
      <div className="adm-form">
        <Field label="Nome" wide><input value={z.name || ''} onChange={(e) => setZ({ ...z, name: e.target.value })} placeholder="Ex.: Grande São Paulo" /></Field>
        <Field label="CEP inicial"><input value={z.cep_start || ''} maxLength={9} onChange={(e) => setZ({ ...z, cep_start: e.target.value })} /></Field>
        <Field label="CEP final"><input value={z.cep_end || ''} maxLength={9} onChange={(e) => setZ({ ...z, cep_end: e.target.value })} /></Field>
        <Field label="Valor do frete"><MoneyInput value={z.price_cents ?? null} onChange={(c) => setZ({ ...z, price_cents: c ?? 0 })} /></Field>
        <Field label="Prazo (dias úteis)"><input type="number" min="0" value={z.eta_days ?? ''} onChange={(e) => setZ({ ...z, eta_days: Number(e.target.value) })} /></Field>
        <Field label="Frete grátis acima de (opcional)"><MoneyInput value={z.free_above_cents ?? null} onChange={(c) => setZ({ ...z, free_above_cents: c })} /></Field>
        <label className="adm-check adm-field--wide"><input type="checkbox" checked={!!z.is_active} onChange={(e) => setZ({ ...z, is_active: e.target.checked })} /> Ativa</label>
      </div>
    </Drawer>
  );
}

function ZonesTab() {
  const { data, error, reload } = useAdminApi<{ zones: Zone[]; can_edit: boolean }>('/admin/shipping-zones/');
  const [open, setOpen] = useState<Partial<Zone> | null>(null);
  return (
    <>
      <FreeShippingCard />
      <h3 className="adm-section">Regiões de entrega</h3>
      <p className="adm-muted">Regiões atendidas pela entrega, por faixa de CEP. Com o Melhor Envio ligado, o checkout da loja usa a cotação das transportadoras e esta tabela vira reserva (se o Melhor Envio não responder) e continua valendo para os boxes e a ração todo mês.</p>
      {data?.can_edit && <Btn variant="primary" onClick={() => setOpen({})}>Nova região</Btn>}
      <Card className="adm-section" flush>
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.zones.length === 0 ? <EmptyState title="Nenhuma região de frete" /> : (
          <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Região</th><th>CEPs</th><th className="r">Frete</th><th>Prazo</th><th>Grátis acima de</th><th>Situação</th></tr></thead>
            <tbody>{data.zones.map((z) => (
              <tr key={z.id} className={data.can_edit ? 'is-click' : ''} onClick={() => data.can_edit && setOpen(z)}>
                <td className="adm-cell-title">{z.name}</td><td>{z.cep_start} a {z.cep_end}</td><td className="r">{fmt.money(z.price_cents)}</td>
                <td>{z.eta_days} dias úteis</td><td>{z.free_above_cents ? fmt.money(z.free_above_cents) : '—'}</td>
                <td>{z.is_active ? <Badge tone="ok">Ativa</Badge> : <Badge>Inativa</Badge>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      {open && <ZoneForm zone={open} onClose={() => setOpen(null)} onSaved={reload} />}
    </>
  );
}

function IntegrationsTab() {
  const { data, error, reload } = useAdminApi<Integrations>('/admin/integrations/');
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const a = data.asaas; const e = data.email;
  return (
    <div className="adm-grid adm-grid--2 adm-section">
      <Card title="Pagamentos · Asaas" subtitle={a.label} actions={<Badge tone={a.mode === 'production' ? 'ok' : a.mode === 'sandbox' ? 'warn' : 'danger'}>{a.mode === 'production' ? 'Produção' : a.mode === 'sandbox' ? 'Sandbox' : 'Simulado'}</Badge>}>
        <p>Último aviso do webhook: {a.last_event_at ? `${dateTime(a.last_event_at)} (${a.last_event_type})` : 'nenhum ainda'}</p>
        <p>Avisos nos últimos 7 dias: {a.events_7d}{a.errors > 0 && <> · <Badge tone="danger">{a.errors} com erro</Badge> (veja em Cobranças › Eventos do Asaas)</>}</p>
        <p className="adm-muted">Endereço do webhook: {a.webhook_url} · token {a.webhook_token_set ? 'configurado' : 'NÃO configurado'}</p>
        <p className="adm-muted">Trocar entre sandbox e produção é feito no arquivo de configuração do servidor (chave do Asaas).</p>
      </Card>
      <Card title="E-mails" subtitle={`Provedor: ${e.provider}`} actions={<Badge tone={e.failed_7d ? 'warn' : 'ok'}>{e.failed_7d ? `${e.failed_7d} falha(s)` : 'Ok'}</Badge>}>
        <p>Enviados nos últimos 7 dias: {e.sent_7d} · na fila: {e.pending}</p>
        <p>Último envio: {e.last_sent_at ? dateTime(e.last_sent_at) : '—'}</p>
        <p className="adm-muted">Remetente: {e.from}{e.reply_to && ` · respostas para ${e.reply_to}`}</p>
        <p className="adm-muted">Modelos, histórico e reenvio ficam em Comunicação › E-mails.</p>
      </Card>
      <div style={{ gridColumn: '1 / -1' }}><NotaFiscalCard /></div>
      <div style={{ gridColumn: '1 / -1' }}><MelhorEnvioCard /></div>
    </div>
  );
}

export default function Settings() {
  const { me } = useAdmin();
  const [tab, setTab] = useState<'params' | 'zones' | 'integrations'>(
    () => new URLSearchParams(window.location.search).get('aba') === 'integracoes' ? 'integrations' : 'params');
  return (
    <div>
      <PageHeader title="Configurações da operação" subtitle="Regras do dia a dia (prazos, alçadas, curadoria), regiões de frete e situação das integrações." />
      <Tabs value={tab} onChange={setTab} items={[{ value: 'params', label: 'Parâmetros' }, { value: 'zones', label: 'Frete' },
        ...(me.can.finance ? [{ value: 'integrations' as const, label: 'Integrações' }] : [])]} />
      {tab === 'params' ? <SettingsTab /> : tab === 'zones' ? <ZonesTab /> : <IntegrationsTab />}
    </div>
  );
}
