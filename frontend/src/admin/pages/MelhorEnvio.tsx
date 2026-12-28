import { useEffect, useState } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi, type ShippingLabel } from '../api';
import { LabelLine } from './ShippingLabels';
import { Badge, Btn, Card, ErrorBox, Field, fmt, Loading, useAction } from '../ui';

export type LabelInfo = {
  enabled: boolean; provider: string; external_id: string; external_status: string; service_id: number | null;
  cost_cents: number | null; print_url: string; commercial: boolean | null; fiscal_mode: 'invoice' | 'declaration' | 'blocked';
  fiscal_detail: string; pending_purchase: boolean; can_print: boolean;
  last_print: { id: number; status: string; status_label: string; error: string; printed_at: string | null; created_at: string } | null;
  package: BoxPackage | null; count: number; cancel_pending: boolean;
};
export type BoxPackage = {
  plan: string; box_weight_g: number; box_weight_missing: boolean; items_weight_g: number; total_weight_g: number;
  items_without_weight: string[]; length_cm: number; width_cm: number; height_cm: number; dimensions_missing: boolean;
};

export const grams = (g: number | null | undefined) => (g == null ? '—' : g >= 1000
  ? `${(g / 1000).toLocaleString('pt-BR', { maximumFractionDigits: 2 })} kg` : `${g.toLocaleString('pt-BR')} g`);
const cm = (v: number) => v.toLocaleString('pt-BR', { maximumFractionDigits: 1 });

/** Peso do envio do box: caixa vazia + itens, num volume só. É o que vai para a cotação e para a etiqueta. */
export function BoxPackageInfo({ pkg }: { pkg: BoxPackage }) {
  return <section className="adm-grid"><h4>Peso do envio</h4>
    <div className="adm-list">
      <div className="adm-list__item"><span>Caixa do {pkg.plan} (vazia)</span><strong className="adm-num">{pkg.box_weight_missing ? <Badge tone="warn">sem peso</Badge> : grams(pkg.box_weight_g)}</strong></div>
      <div className="adm-list__item"><span>Itens do box</span><strong className="adm-num">{grams(pkg.items_weight_g)}</strong></div>
      <div className="adm-list__item"><span>Peso real do envio</span><strong className="adm-num">{grams(pkg.total_weight_g)}</strong></div>
      <div className="adm-list__item"><span>Medidas da caixa</span><span className="adm-num">{cm(pkg.length_cm)} × {cm(pkg.width_cm)} × {cm(pkg.height_cm)} cm{pkg.dimensions_missing ? ' (padrão)' : ''}</span></div>
    </div>
    {(pkg.box_weight_missing || pkg.dimensions_missing) && <div className="adm-callout adm-callout--warn">
      Cadastre {pkg.box_weight_missing ? 'o peso' : ''}{pkg.box_weight_missing && pkg.dimensions_missing ? ' e ' : ''}{pkg.dimensions_missing ? 'as medidas' : ''} da caixa
      do {pkg.plan} em Boxes e preços › Editar box.{pkg.box_weight_missing ? ' Sem isso o frete sai só com o peso dos itens.' : ''}</div>}
    {pkg.items_without_weight.length > 0 && <div className="adm-callout adm-callout--warn">
      Sem peso cadastrado (contados como 300 g cada): {pkg.items_without_weight.join(', ')}. Complete em Produtos.</div>}
  </section>;
}
type Option = { id: number; label: string; price_cents: number; full_price_cents: number; eta_days: number | null };

const STATUS_LABEL: Record<string, string> = {
  pending: 'No carrinho do Melhor Envio', released: 'Paga', generated: 'Gerada, aguardando postagem', posted: 'Postada',
  delivered: 'Entregue', canceled: 'Cancelada', cancelled: 'Cancelada', undelivered: 'Não entregue', paused: 'Entrega pausada',
  suspended: 'Suspensa',
};

/** Etiqueta pelo Melhor Envio dentro da expedição: escolher serviço, comprar, imprimir, cancelar e atualizar rastreio. */
export function MelhorEnvioLabel({ shipmentId, label, labels, actions, onChange }: {
  shipmentId: number; label: LabelInfo; labels: ShippingLabel[]; actions: string[]; onChange: () => Promise<void>;
}) {
  const { busy, run } = useAction();
  const [options, setOptions] = useState<Option[] | null>(null);
  const [optionsError, setOptionsError] = useState('');
  const [service, setService] = useState<number | null>(label.service_id);
  const [attempt, setAttempt] = useState(0);
  const canBuy = actions.includes('buy_label');
  const act = (verb: string, body: unknown, message: string) => run(async () => {
    await adminApi.post(`/shipments/${shipmentId}/${verb}/`, body);
    await onChange();
  }, message);

  useEffect(() => {
    if (!canBuy || label.pending_purchase) return;
    adminApi.get<{ options: Option[]; chosen_service_id: number | null }>(`/shipments/${shipmentId}/shipping-options/`)
      .then((r) => {
        setOptions(r.options);
        setService((current) => current ?? r.chosen_service_id ?? r.options[0]?.id ?? null);
      })
      .catch((e: Error) => setOptionsError(e.message));
  }, [canBuy, shipmentId, label.pending_purchase, attempt]);

  const chosen = options?.find((o) => o.id === service);
  const hasLabel = label.provider === 'melhorenvio' && !!label.external_id;

  const history = labels.filter((l) => !l.active);
  const buy = async (option: Option) => {
    const ok = await act('buy_label', { service_id: option.id, expected_cents: option.full_price_cents }, 'Etiqueta comprada e rastreio registrado');
    if (!ok) { setAttempt((n) => n + 1); await onChange(); }  // preço ou situação podem ter mudado
  };

  if (!canBuy && !hasLabel && !labels.length) return null;
  return <section className="adm-grid"><h4>Etiqueta pelo Melhor Envio</h4>
    {label.fiscal_mode === 'blocked' && !hasLabel && <div className="adm-callout adm-callout--warn">{label.fiscal_detail}</div>}
    {label.fiscal_mode === 'declaration' && !hasLabel && <p className="adm-muted">Sem NF-e registrada: no ambiente de teste a etiqueta sai com declaração de conteúdo.</p>}
    {label.fiscal_mode === 'invoice' && !hasLabel && <p className="adm-muted">A etiqueta sai com a chave da NF-e registrada nesta expedição.</p>}
    {canBuy && !label.pending_purchase && <>
      {optionsError ? <div className="adm-callout adm-callout--warn">{optionsError}</div> : !options ? <Loading /> :
        options.length === 0 ? <p className="adm-callout">Nenhuma transportadora disponível para este CEP.</p> :
          <Field label="Serviço de entrega" hint="O cliente escolheu no checkout; troque só se precisar.">
            <select value={service ?? ''} onChange={(e) => setService(Number(e.target.value))}>
              {options.map((o) => <option key={o.id} value={o.id}>{o.label} · {fmt.money(o.full_price_cents)}{o.eta_days != null ? ` · ${o.eta_days} dias úteis` : ''}</option>)}
            </select>
          </Field>}
      <Btn variant="primary" busy={busy} disabled={!chosen || label.fiscal_mode === 'blocked'} onClick={() =>
        chosen && window.confirm(`Comprar a etiqueta ${chosen.label} por ${fmt.money(chosen.full_price_cents)}? O valor sai do saldo da carteira do Melhor Envio.`)
        && buy(chosen)}>Comprar etiqueta</Btn>
    </>}
    {label.cancel_pending && <div className="adm-callout adm-callout--warn">Cancelamento pedido, mas o Melhor Envio ainda não confirmou. O envio só é liberado depois da confirmação. Use Atualizar rastreio para consultar de novo.</div>}
    {label.pending_purchase && !label.cancel_pending && <div className="adm-callout adm-callout--warn">A compra parou no meio ({STATUS_LABEL[label.external_status] || label.external_status}).
      Confira o saldo da carteira do Melhor Envio e continue; a mesma etiqueta é aproveitada.
      <div><Btn variant="primary" busy={busy} onClick={() => act('buy_label', {}, 'Etiqueta comprada e rastreio registrado')}>Continuar compra</Btn></div></div>}
    {label.last_print && <p>Impressora: <Badge tone={label.last_print.status === 'printed' ? 'ok' : label.last_print.status === 'failed' ? 'danger' : 'warn'}>{label.last_print.status_label}</Badge>
      {label.last_print.printed_at && <span className="adm-muted"> · {dateTime(label.last_print.printed_at)}</span>}
      {label.last_print.error && <span className="adm-muted"> · {label.last_print.error}</span>}</p>}
    {hasLabel && <p>Situação no Melhor Envio: <Badge tone={label.external_status === 'delivered' ? 'ok' : 'info'}>{STATUS_LABEL[label.external_status] || label.external_status || '—'}</Badge>
      {label.cost_cents != null && <> · custo {fmt.money(label.cost_cents)}</>}
      {label.commercial === false && <> · declaração de conteúdo</>}{label.commercial && <> · com NF-e</>}</p>}
    {label.count > 1 && <div className="adm-list">{labels.filter((l) => l.active).sort((a, b) => a.volume - b.volume).map((l) => <LabelLine key={l.id} label={l} />)}</div>}
    <div className="adm-row">
      {label.can_print && actions.includes('print_label') && <Btn variant="primary" busy={busy} onClick={() => run(async () => {
        await adminApi.post(`/shipments/${shipmentId}/print_label/`, {});
        window.dispatchEvent(new Event('pv:print-queue'));
        await onChange();
      }, 'Etiqueta enviada para a fila da impressora')}>{label.last_print?.status === 'printed' ? 'Reimprimir na térmica' : 'Imprimir na térmica'}</Btn>}
      {label.print_url && <a className="adm-btn" href={label.print_url} target="_blank" rel="noreferrer">Abrir etiqueta ↗</a>}
      {actions.includes('sync_label') && <Btn busy={busy} onClick={() => act('sync_label', {}, 'Rastreio atualizado')}>Atualizar rastreio</Btn>}
      {actions.includes('cancel_label') && <Btn variant="danger" busy={busy} onClick={() => {
        const reason = window.prompt('Motivo do cancelamento da etiqueta');
        if (!reason?.trim()) return;
        if (window.confirm(`Cancelar ${label.count > 1 ? `as ${label.count} etiquetas deste envio` : 'esta etiqueta'}${label.cost_cents ? ` (${fmt.money(label.cost_cents)})` : ''}? O pedido, o pagamento, a nota e o estoque continuam como estão.`))
          act('cancel_label', { reason }, 'Cancelamento enviado ao Melhor Envio');
      }}>{label.count > 1 ? 'Cancelar etiquetas' : 'Cancelar etiqueta'}</Btn>}
    </div>
    {history.length > 0 && <details open><summary>Etiquetas anteriores ({history.length})</summary><div className="adm-list">{history.map((l) => <LabelLine key={l.id} label={l} />)}</div></details>}
  </section>;
}

type Sender = Record<string, string>;
type Status = {
  environment: string; app_configured: boolean; connected: boolean; connection: 'oauth' | 'token' | null;
  account_name: string; account_email: string; connected_at: string | null; expires_at: string | null; last_error: string;
  balance_cents: number | null; balance_error: string; callback_url: string; webhook_url: string; sender: Sender;
  sender_missing: string[]; quote_enabled: boolean; events_7d: number; event_errors: number; last_event_at: string | null;
  last_event: string | null; can_edit: boolean;
};
const SENDER_FIELDS: [string, string, boolean?][] = [
  ['name', 'Nome no remetente'], ['company_document', 'CNPJ'], ['state_register', 'Inscrição estadual'],
  ['document', 'CPF (só se não houver CNPJ)'],
  ['phone', 'Telefone'], ['email', 'E-mail'], ['postal_code', 'CEP de postagem'], ['address', 'Logradouro', true],
  ['number', 'Número'], ['complement', 'Complemento'], ['district', 'Bairro'], ['city', 'Cidade'], ['state_abbr', 'UF'],
];

/** Card da aba Integrações: conexão da conta, saldo, remetente e webhook. */
export function MelhorEnvioCard() {
  const { data, error, reload } = useAdminApi<Status>('/admin/integrations/melhorenvio/');
  const { busy, run } = useAction();
  const [sender, setSender] = useState<Sender | null>(null);
  const [notice] = useState(() => new URLSearchParams(window.location.search));
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const result = notice.get('melhorenvio');
  const form = sender ?? data.sender;
  const connect = () => run(async () => {
    const { url } = await adminApi.post<{ url: string }>('/integrations/melhorenvio/connect/', {});
    window.location.href = url;
  }, 'Abrindo o Melhor Envio');
  return <Card title="Frete e etiquetas · Melhor Envio" subtitle={data.environment === 'production' ? 'Produção (etiquetas reais)' : 'Sandbox (teste, sem postagem real)'}
    actions={<Badge tone={data.connected ? (data.environment === 'production' ? 'ok' : 'warn') : 'danger'}>{data.connected ? 'Conectado' : 'Não conectado'}</Badge>}>
    {result === 'conectado' && <div className="adm-callout">Conta do Melhor Envio conectada.</div>}
    {result === 'erro' && <div className="adm-callout adm-callout--warn">Não conectou: {notice.get('motivo')}</div>}
    {result === 'recusado' && <div className="adm-callout adm-callout--warn">A autorização foi recusada no Melhor Envio.</div>}
    {data.connection === 'oauth' && <p>Conta: <strong>{data.account_name || data.account_email || 'conectada'}</strong>{data.account_email && ` (${data.account_email})`}
      {data.expires_at && <span className="adm-muted"> · acesso renova sozinho (atual vale até {dateTime(data.expires_at)})</span>}</p>}
    {data.connection === 'token' && <p>Conectado pelo token fixo do servidor.</p>}
    {data.last_error && <div className="adm-callout adm-callout--warn">Último erro do Melhor Envio: {data.last_error}</div>}
    {data.connected && <p>Saldo da carteira: {data.balance_cents != null ? <strong>{fmt.money(data.balance_cents)}</strong> : <span className="adm-muted">{data.balance_error || '—'}</span>}
      <span className="adm-muted"> · as etiquetas são pagas com esse saldo</span></p>}
    <p>Cotação no checkout: {data.quote_enabled ? <Badge tone="ok">Ligada</Badge> : <Badge>Desligada</Badge>}
      <span className="adm-muted"> · liga e desliga na aba Parâmetros (Frete pelo Melhor Envio no checkout)</span></p>
    <p className="adm-muted">Avisos de rastreio nos últimos 7 dias: {data.events_7d}{data.last_event_at && ` · último ${dateTime(data.last_event_at)} (${data.last_event})`}
      {data.event_errors > 0 && <> · <Badge tone="danger">{data.event_errors} com erro</Badge></>}</p>
    <p className="adm-muted">No aplicativo do Melhor Envio: callback {data.callback_url} · webhook {data.webhook_url}</p>
    {data.can_edit && <div className="adm-row">
      {data.app_configured ? <Btn variant={data.connected ? 'default' : 'primary'} busy={busy} onClick={connect}>{data.connection === 'oauth' ? 'Reconectar conta' : 'Conectar conta do Melhor Envio'}</Btn>
        : <span className="adm-muted">Para conectar, o aplicativo do Melhor Envio precisa estar no arquivo de configuração do servidor.</span>}
      {data.connection === 'oauth' && <Btn variant="ghost" busy={busy} onClick={() => window.confirm('Desconectar a conta do Melhor Envio? O checkout passa a usar o frete de reserva.') &&
        run(async () => { await adminApi.post('/integrations/melhorenvio/disconnect/', {}); await reload(); }, 'Conta desconectada')}>Desconectar</Btn>}
    </div>}
    <h4>Remetente das etiquetas</h4>
    <p className="adm-muted">Use o mesmo documento da conta conectada no Melhor Envio: conta de empresa → CNPJ e inscrição estadual; conta de pessoa física → deixe o CNPJ vazio e preencha o CPF.</p>
    {data.sender_missing.length > 0 && <div className="adm-callout adm-callout--warn">Falta preencher: {data.sender_missing.join(', ')}. Sem isso não dá para comprar etiqueta nem cotar frete (o CEP de postagem é a origem).</div>}
    <div className="adm-form">{SENDER_FIELDS.map(([key, label, wide]) => <Field key={key} label={label} wide={wide}>
      <input value={form[key] || ''} disabled={!data.can_edit} onChange={(e) => setSender({ ...form, [key]: e.target.value })} />
    </Field>)}</div>
    {data.can_edit && sender && <Btn variant="primary" busy={busy} onClick={() => run(async () => {
      await adminApi.patch('/integrations/melhorenvio/', { sender }); setSender(null); await reload();
    }, 'Remetente salvo')}>Salvar remetente</Btn>}
  </Card>;
}
