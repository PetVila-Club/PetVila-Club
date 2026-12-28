import { useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import { FreeShippingCard } from './FreeShipping';
import { MelhorEnvioCard } from './MelhorEnvio';
import { NotaFiscalCard } from './NotaFiscal';
import { BoxSplitCard } from './BoxSplit';
import DeliveryDays from './DeliveryDays';
import { Badge, Btn, Card, ErrorBox, fmt, Loading, MoneyInput, PageHeader, Tabs, useAction, useAdmin } from '../ui';

type Value = number | boolean | string | string[];
interface SettingRow { key: string; value: Value; default: Value; description: string; customized: boolean; updated_at: string | null; type: string }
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
  low_stock_threshold: 'Estoque baixo: até quantas unidades',
  originals_enabled: 'PetVila Originals ligados',
  site_metrics_enabled: 'Medição de visitas e funil do site',
  melhorenvio_quote_enabled: 'Frete pelo Melhor Envio no checkout',
  melhorenvio_handling_days: 'Dias de separação somados ao prazo do frete',
  packaging_default_tare_g: 'Peso da embalagem quando nenhuma cadastrada serve (g)',
  packing_quote_alternatives: 'Combinações de embalagem cotadas por carrinho',
  shipping_reserve_price_cents: 'Frete de reserva (Melhor Envio fora do ar)',
  shipping_reserve_eta_days: 'Prazo do frete de reserva (dias úteis)',
  melhorenvio_allow_content_declaration: 'Etiqueta real sem NF-e (declaração de conteúdo)',
  melhorenvio_auto_ship_on_post: 'Confirmar envio sozinho quando a transportadora postar',
  food_recurring_discount_rate: 'Desconto da ração todo mês',
  food_recurring_discount_with_member_price: 'Desconto da ração todo mês soma com preço de membro',
  payment_store_card_enabled: 'Loja: aceitar cartão de crédito',
  payment_store_pix_enabled: 'Loja: aceitar Pix',
  payment_recurring_card_enabled: 'Assinaturas e ração todo mês: aceitar cartão de crédito',
  payment_recurring_pix_enabled: 'Assinaturas e ração todo mês: aceitar Pix',
};

const PAYMENT_GROUPS = [
  { title: 'Loja', subtitle: 'Compras avulsas de produtos.', keys: [['payment_store_card_enabled', 'Cartão de crédito'], ['payment_store_pix_enabled', 'Pix']] },
  { title: 'Assinaturas e ração todo mês', subtitle: 'Planos do Club e ração recorrente. No Pix, o Asaas oferece o Pix Automático: quem autoriza no banco tem a mensalidade debitada sozinha.',
    keys: [['payment_recurring_card_enabled', 'Cartão de crédito'], ['payment_recurring_pix_enabled', 'Pix (com Pix Automático)']] },
] as const;
const PAYMENT_KEYS: string[] = PAYMENT_GROUPS.flatMap((g) => g.keys.map(([k]) => k));
// Têm aba própria (Dia de receber), com validação e simulação.
const DELIVERY_KEYS = ['delivery_day_enabled', 'delivery_days_allowed', 'delivery_prep_days_kit', 'delivery_prep_days_food', 'delivery_payment_buffer_days', 'delivery_change_min_days'];

function PaymentsTab() {
  const { data, error, reload } = useAdminApi<{ settings: SettingRow[]; can_edit: boolean }>('/admin/settings/');
  const { busy, run } = useAction();
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const value = (k: string) => data.settings.find((x) => x.key === k)?.value !== false;
  const toggle = (k: string, on: boolean) => run(async () => { await adminApi.patch(`/settings/${k}/`, { value: on }); reload(); },
    on ? 'Meio de pagamento ligado' : 'Meio de pagamento desligado');
  return (
    <>
      <p className="adm-muted adm-section">Escolha o que o cliente vê no checkout. Desligar vale só para novas compras: pedidos e assinaturas já feitos continuam no meio escolhido. Cada grupo precisa de ao menos um meio ligado.</p>
      <div className="adm-grid adm-grid--2">
        {PAYMENT_GROUPS.map((g) => (
          <Card key={g.title} title={g.title} subtitle={g.subtitle}>
            {g.keys.map(([k, label]) => {
              const on = value(k);
              const last = on && g.keys.filter(([o]) => value(o)).length === 1;
              return (
                <label key={k} className="adm-check" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', margin: '0.5rem 0' }}>
                  <input type="checkbox" checked={on} disabled={!data.can_edit || busy || last} onChange={(e) => toggle(k, e.target.checked)} />
                  <strong>{label}</strong> {on ? <Badge tone="ok">ligado</Badge> : <Badge>desligado</Badge>}
                  {last && <span className="adm-muted">(único ligado)</span>}
                </label>
              );
            })}
          </Card>
        ))}
      </div>
    </>
  );
}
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

function SettingsTab({ only }: { only?: string[] }) {
  const { reloadLookups } = useAdmin();
  const { data, error, reload } = useAdminApi<{ settings: SettingRow[]; can_edit: boolean }>('/admin/settings/');
  const [edit, setEdit] = useState<string | null>(null);
  return (
    <Card className="adm-section" flush>
      {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : (
        <div className="adm-table-wrap"><table className="adm-table">
          <thead><tr><th>Parâmetro</th><th>Valor</th><th /></tr></thead>
          <tbody>{data.settings.filter((s) => (only ? only.includes(s.key) : !PAYMENT_KEYS.includes(s.key) && !DELIVERY_KEYS.includes(s.key))).map((s) => (
            <tr key={s.key}>
              <td className="adm-cell-title">{LABELS[s.key] || s.key}<div className="adm-cell-sub">{s.description}</div></td>
              <td>{edit === s.key ? <SettingEditor s={s} onDone={() => { setEdit(null); reload(); reloadLookups(); }} /> : <>{show(s)} {s.customized && <Badge tone="info">ajustado</Badge>}</>}</td>
              <td className="r">{data.can_edit && edit !== s.key && <Btn size="sm" onClick={() => setEdit(s.key)}>Alterar</Btn>}</td>
            </tr>))}</tbody>
        </table></div>
      )}
    </Card>
  );
}

const SHIPPING_KEYS = ['melhorenvio_quote_enabled', 'melhorenvio_handling_days', 'packaging_default_tare_g', 'packing_quote_alternatives', 'shipping_reserve_price_cents', 'shipping_reserve_eta_days'];

function ShippingTab() {
  return (
    <>
      <FreeShippingCard />
      <h3 className="adm-section">Cotação e frete de reserva</h3>
      <p className="adm-muted">O frete de cada entrega (loja e ração todo mês) vem do Melhor Envio, para qualquer CEP com transportadora. Se o Melhor Envio estiver desligado ou não responder, vale o frete de reserva abaixo, também com as regras de frete grátis.</p>
      <SettingsTab only={SHIPPING_KEYS} />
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
        <p className="adm-muted">Remetente: {e.from}{e.reply_to && ` · respostas ${e.reply_to}`}</p>
        <p className="adm-muted">Modelos, histórico e reenvio ficam em Comunicação › E-mails.</p>
      </Card>
      <div style={{ gridColumn: '1 / -1' }}><MelhorEnvioCard /></div>
    </div>
  );
}

function FiscalTab() {
  return <div className="adm-grid adm-section"><BoxSplitCard /><NotaFiscalCard /></div>;
}

export default function Settings() {
  const { me } = useAdmin();
  const [tab, setTab] = useState<'params' | 'payments' | 'delivery' | 'zones' | 'fiscal' | 'integrations'>(() => {
    const aba = new URLSearchParams(window.location.search).get('aba');
    return aba === 'integracoes' ? 'integrations' : aba === 'fiscal' ? 'fiscal' : aba === 'pagamentos' ? 'payments' : aba === 'dia-de-receber' ? 'delivery' : 'params';
  });
  return (
    <div>
      <PageHeader title="Configurações da operação" subtitle="Regras do dia a dia (prazos, alçadas, curadoria), meios de pagamento, dia de receber das assinaturas, frete, regras da nota fiscal e situação das integrações." />
      <Tabs value={tab} onChange={setTab} items={[{ value: 'params', label: 'Parâmetros' }, { value: 'payments', label: 'Pagamentos' }, { value: 'delivery', label: 'Dia de receber' }, { value: 'zones', label: 'Frete' },
        ...(me.can.finance ? [{ value: 'fiscal' as const, label: 'Fiscal' }, { value: 'integrations' as const, label: 'Integrações' }] : [])]} />
      {tab === 'params' ? <SettingsTab /> : tab === 'payments' ? <PaymentsTab /> : tab === 'delivery' ? <DeliveryDays /> : tab === 'zones' ? <ShippingTab /> : tab === 'fiscal' ? <FiscalTab /> : <IntegrationsTab />}
    </div>
  );
}
