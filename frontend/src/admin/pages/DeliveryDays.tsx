import { useEffect, useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import { Badge, Btn, Card, ErrorBox, fmt, Loading, useAction } from '../ui';

interface DayOption { day: number; first_delivery_on: string; first_billing_on: string; first_ship_on: string; next_delivery_on?: string; next_billing_on?: string }
interface Offsets { ship: number; prep: number; billing: number }
interface DeliveryConfig {
  enabled: boolean; days: number[]; prep_days_kit: number; prep_days_food: number; payment_buffer_days: number;
  change_min_days: number; min_days_after_purchase: number; days_today: number[]; today: string; max_day: number; can_edit: boolean; transit_days: number; reserve_transit_days: number;
  offsets: { kit: Offsets; food: Offsets }; simulation: { kit: DayOption[]; food: DayOption[] };
  agenda: { ship_days: { date: string; kit: number; food: number; deliveries: string[] }[];
    by_day: { day: number; kit: number; food: number }[]; without_day: number };
}

const NUMBERS: [keyof DeliveryConfig, string, string][] = [
  ['prep_days_kit', 'Preparo do box (dias úteis)', 'Curadoria, aprovação e montagem antes de postar.'],
  ['prep_days_food', 'Preparo da ração (dias úteis)', 'Separação e embalagem antes de postar.'],
  ['payment_buffer_days', 'Folga do pagamento (dias corridos)', 'Entre a cobrança e o início do preparo: tempo para o Asaas tentar de novo um cartão recusado ou o cliente pagar o Pix.'],
  ['change_min_days', 'Troca pelo cliente (dias de antecedência)', 'Trocar o dia na Minha Vila só mexe em cobranças a pelo menos estes dias de hoje.'],
  ['min_days_after_purchase', 'Margem depois do dia da compra (dias)', 'O dia escolhido precisa ser o dia da compra ou depois, somado a esta margem. Com 0: quem compra no dia 18 escolhe 20 ou 25; com 7, só o 25.'],
];

/** Configurações › Dia de receber: dias liberados, prazos, simulação e agenda de despachos. */
export default function DeliveryDays() {
  const [frete, setFrete] = useState<number | null>(null);
  const { data, error, reload } = useAdminApi<DeliveryConfig>(`/admin/delivery-days/${frete ? `?frete=${frete}` : ''}`);
  const { busy, run } = useAction();
  const [days, setDays] = useState<number[]>([]);
  const [nums, setNums] = useState<Record<string, number>>({});

  useEffect(() => {
    if (!data) return;
    setDays(data.days);
    setNums({ prep_days_kit: data.prep_days_kit, prep_days_food: data.prep_days_food, payment_buffer_days: data.payment_buffer_days, change_min_days: data.change_min_days, min_days_after_purchase: data.min_days_after_purchase });
  }, [data]);

  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const save = (body: Record<string, unknown>, msg: string) => run(async () => { await adminApi.patch('/delivery-days/', body); await reload(); }, msg);
  const dirtyDays = days.join(',') !== data.days.join(',');
  const dirtyNums = NUMBERS.some(([k]) => nums[k as string] !== data[k]);
  const toggleDay = (d: number) => setDays((cur) => (cur.includes(d) ? cur.filter((x) => x !== d) : [...cur, d].sort((a, b) => a - b)));
  const maxCount = Math.max(1, ...data.agenda.ship_days.map((r) => r.kit + r.food));

  return (
    <div className="adm-grid adm-section">
      <p className="adm-muted">
        O assinante escolhe no checkout o dia do mês em que quer receber o box e a ração (mensal ou a cada 60 dias). A primeira entrega
        sai já, logo depois do pagamento; o dia escolhido vale a partir do mês seguinte. Só aparecem os dias iguais ou depois do dia da
        compra (quem compra depois do último dia liberado escolhe qualquer um). A loja calcula para trás: o dia de postar pelo prazo do
        frete do CEP, o preparo e a folga do pagamento, e leva essa data de cobrança ao Asaas, que repete o mesmo dia todo mês. Ração
        quinzenal não tem dia do mês. Assinaturas antigas seguem como estão até o cliente escolher um dia na Minha Vila.
      </p>

      <div className="adm-grid adm-grid--2">
        <Card title="Dias que o assinante pode escolher" subtitle="Clique para liberar ou tirar um dia. Vale de 1 a 28 (todo mês tem esses dias)."
          actions={data.enabled ? <Badge tone="ok">ligado</Badge> : <Badge>desligado</Badge>}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(7, minmax(2.4rem, 1fr))', gap: '0.35rem', margin: '0.5rem 0 0.9rem' }}>
            {Array.from({ length: data.max_day }, (_, i) => i + 1).map((d) => {
              const on = days.includes(d);
              const count = data.agenda.by_day.find((r) => r.day === d);
              return (
                <button key={d} type="button" disabled={!data.can_edit || busy} onClick={() => toggleDay(d)}
                  title={count ? `${count.kit} box(es) e ${count.food} ração(ões) recebem neste dia` : undefined}
                  className={on ? 'adm-btn adm-btn--primary adm-btn--sm' : 'adm-btn adm-btn--ghost adm-btn--sm'}
                  style={{ padding: '0.45rem 0', position: 'relative' }}>
                  {d}
                  {count && <span style={{ position: 'absolute', top: -6, right: -4, fontSize: '0.65rem', background: 'var(--adm-warn, #d97706)', color: '#fff', borderRadius: 99, padding: '0 0.3rem' }}>{count.kit + count.food}</span>}
                </button>
              );
            })}
          </div>
          <p className="adm-muted">Liberados: {days.length ? days.map((d) => `dia ${d}`).join(', ') : 'nenhum'}. Quem assina hoje ({fmt.date(data.today)}) pode escolher: {data.days_today.map((d) => `dia ${d}`).join(', ')}. O número em cima de um dia é quantos assinantes ativos recebem nele.</p>
          {data.can_edit && (
            <div className="adm-row">
              <Btn variant="primary" busy={busy} disabled={!dirtyDays || days.length === 0} onClick={() => save({ days }, 'Dias de receber salvos')}>Salvar dias</Btn>
              {dirtyDays && <Btn variant="ghost" onClick={() => setDays(data.days)}>Desfazer</Btn>}
              <Btn variant="ghost" busy={busy} onClick={() => save({ enabled: !data.enabled }, data.enabled ? 'Dia de receber desligado' : 'Dia de receber ligado')}>
                {data.enabled ? 'Desligar a escolha do dia' : 'Ligar a escolha do dia'}
              </Btn>
            </div>
          )}
          <p className="adm-muted" style={{ marginTop: '0.6rem' }}>Tirar um dia não muda quem já recebe nele: vale para novas escolhas.</p>
        </Card>

        <Card title="Prazos usados no cálculo" subtitle={`O prazo do frete vem do Melhor Envio para o CEP de cada assinante (ou ${data.reserve_transit_days} dias úteis, o frete de reserva).`}>
          {NUMBERS.map(([k, label, help]) => (
            <div key={k as string} style={{ margin: '0.5rem 0' }}>
              <label className="adm-row" style={{ alignItems: 'center' }}>
                <strong style={{ minWidth: '15rem' }}>{label}</strong>
                <input type="number" min={0} max={20} style={{ width: '5rem' }} disabled={!data.can_edit || busy}
                  value={nums[k as string] ?? 0} onChange={(e) => setNums((n) => ({ ...n, [k as string]: Number(e.target.value) }))} />
              </label>
              <div className="adm-cell-sub">{help}</div>
            </div>
          ))}
          {data.can_edit && <Btn variant="primary" busy={busy} disabled={!dirtyNums} onClick={() => save(nums, 'Prazos salvos')}>Salvar prazos</Btn>}
        </Card>
      </div>

      <Card title="Simulação" subtitle="Para um assinante que contrata hoje, quando cada etapa acontece."
        actions={<label className="adm-row" style={{ alignItems: 'center' }}>Frete de
          <input type="number" min={1} max={20} style={{ width: '4.5rem' }} value={frete ?? data.transit_days} onChange={(e) => setFrete(Number(e.target.value) || null)} /> dias úteis</label>}>
        <div className="adm-grid adm-grid--2">
          {(['kit', 'food'] as const).map((kind) => (
            <div key={kind}>
              <h4>{kind === 'kit' ? 'Box do Club' : 'Ração todo mês'}</h4>
              <p className="adm-muted">Nos meses seguintes: cobra {data.offsets[kind].billing} dias antes do dia de receber, começa o preparo {data.offsets[kind].prep} dias antes e posta até {data.offsets[kind].ship} dias antes.</p>
              <div className="adm-table-wrap"><table className="adm-table">
                <thead><tr><th>Dia</th><th>1ª entrega (sai já)</th><th>2ª cobrança</th><th>2ª entrega até</th></tr></thead>
                <tbody>{data.simulation[kind].map((o) => (
                  <tr key={o.day}><td className="adm-cell-title">dia {o.day}</td><td>até {fmt.date(o.first_delivery_on)}<div className="adm-cell-sub">postar até {fmt.date(o.first_ship_on)}</div></td><td>{fmt.date(o.next_billing_on)}</td><td>{fmt.date(o.next_delivery_on)}</td></tr>
                ))}</tbody>
              </table></div>
            </div>
          ))}
        </div>
        <p className="adm-muted">O cliente paga a 1ª mensalidade no checkout e a 1ª entrega sai já. No cartão, depois desse pagamento a loja muda no Asaas o vencimento da 2ª cobrança para o dia certo. No Pix, a 1ª entrega é uma cobrança avulsa e a assinatura já nasce no dia certo, para não derrubar o Pix Automático. Depois, o Asaas cobra sozinho todo mês nesse dia.</p>
      </Card>

      <Card title="Agenda de despachos" subtitle={`Próximas semanas: boxes e rações a postar por dia, já pagos ou previstos pelas assinaturas ativas.${data.agenda.without_day ? ` ${data.agenda.without_day} assinatura(s) ativa(s) ainda sem dia escolhido ficam fora.` : ''}`} flush>
        {data.agenda.ship_days.length === 0 ? <p className="adm-muted" style={{ padding: '1rem' }}>Nenhum despacho previsto ainda.</p> : (
          <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr><th>Postar até</th><th>Boxes</th><th>Rações</th><th>Volume</th><th>Clientes recebem até</th></tr></thead>
            <tbody>{data.agenda.ship_days.map((r) => (
              <tr key={r.date}>
                <td className="adm-cell-title">{fmt.date(r.date)}</td><td>{r.kit}</td><td>{r.food}</td>
                <td style={{ minWidth: '8rem' }}><div style={{ height: 8, borderRadius: 4, background: 'var(--adm-accent, #c2703d)', width: `${((r.kit + r.food) / maxCount) * 100}%` }} /></td>
                <td>{r.deliveries.map((d) => fmt.date(d)).join(', ')}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>
    </div>
  );
}
