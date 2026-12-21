/**
 * Ração todo mês: desconto de recorrência aplicado quando o cliente escolhe, no carrinho,
 * receber a ração todo mês. Vale para novas recorrências; as já contratadas mantêm o valor aceito.
 */
import { useEffect, useState } from 'react';
import { adminApi, useAdminApi } from '../api';
import { Badge, Btn, Card, EmptyState, ErrorBox, Field, fmt, Kpi, Loading, useAction } from '../ui';

const FREQ_SHORT: Record<number, string> = { 14: 'quinzenal', 30: 'mensal', 60: '60 dias' };

interface Row {
  sku_id: number; code: string; name: string; product_id: number; section: string; list_price_cents: number;
  member_price_cents: number; recurring_price_cents: number; recurring_member_price_cents: number; cost_cents: number;
  recurring_margin: number | null; recurring_member_margin: number | null; frequencies?: number[]; below_cost?: boolean;
}
interface Data {
  discount_rate: number; with_member_price: boolean; max_rate: number; can_edit: boolean; skus: Row[];
  subscriptions: { open: number; active: number; active_monthly_cents: number };
}

const marginTone = (m: number | null) => (m === null ? '' : m < 0.15 ? 'danger' : m < 0.3 ? 'warn' : 'ok');

export default function RecurringFood() {
  const { data, error, reload } = useAdminApi<Data>('/admin/recurring-food/');
  const { busy, run } = useAction();
  const [percent, setPercent] = useState('');
  const [stack, setStack] = useState(true);

  useEffect(() => {
    if (!data) return;
    setPercent(String(Math.round(data.discount_rate * 10000) / 100).replace('.', ','));
    setStack(data.with_member_price);
  }, [data]);

  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;

  const rate = Number(percent.replace(',', '.')) / 100;
  const invalid = Number.isNaN(rate) || rate < 0 || rate > data.max_rate;
  const changed = !invalid && (Math.abs(rate - data.discount_rate) > 0.00001 || stack !== data.with_member_price);
  const save = () => run(async () => {
    await adminApi.patch('/recurring-food/', { discount_rate: Math.round(rate * 10000) / 10000, with_member_price: stack });
    reload();
  }, 'Desconto de recorrência salvo');

  return (
    <>
      <p className="adm-muted adm-section">
        Ração não é mais um item do menu: ao pôr uma ração no carrinho, o cliente escolhe receber com recorrência (quinzenal, todo mês ou a cada 60 dias,
        conforme liberado no cadastro de cada ração) ou comprar só desta vez. O desconto abaixo vale para novas recorrências; quem já contratou mantém o valor aceito. Cupons não valem na recorrência.
      </p>
      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Desconto de recorrência" value={fmt.pct(data.discount_rate, 0)} hint={data.with_member_price ? 'soma com o preço de membro' : 'membro paga o menor preço'} />
        <Kpi label="Rações com recorrência" value={fmt.num(data.skus.length)} />
        <Kpi label="Recorrências de ração ativas" value={fmt.num(data.subscriptions.active)} hint={`${fmt.num(data.subscriptions.open)} em andamento no total`} />
        <Kpi label="Receita mensal da ração" value={fmt.money(data.subscriptions.active_monthly_cents)} hint="sem frete · quinzenal conta 2 entregas" />
      </div>

      <Card className="adm-section" title="Desconto de recorrência"
        subtitle="Aplicado sobre o preço que o cliente pagaria hoje (preço cheio, ou preço de membro para quem assina o Club).">
        <div className="adm-form">
          <Field label="Desconto (%)" hint={`De 0 a ${fmt.pct(data.max_rate, 0)}. Use 0 para oferecer a recorrência sem desconto.`}>
            <input inputMode="decimal" value={percent} onChange={(e) => setPercent(e.target.value)} disabled={!data.can_edit} aria-invalid={invalid} />
          </Field>
          <Field label="Assinante do Club" hint="Somar: membro paga o preço de membro com o desconto de recorrência por cima. Não somar: paga o menor dos dois.">
            <select value={stack ? '1' : '0'} onChange={(e) => setStack(e.target.value === '1')} disabled={!data.can_edit}>
              <option value="1">Somar com o preço de membro</option>
              <option value="0">Não somar (vale o menor preço)</option>
            </select>
          </Field>
        </div>
        {!stack && <p className="adm-note" style={{ color: 'var(--a-warn, #8a4b00)' }}>Sem somar, o assinante do Club pode pagar o mesmo que quem leva só a ração todo mês, e o Club perde força no funil.</p>}
        {invalid && <p className="adm-note" style={{ color: 'var(--a-danger)' }}>Informe um desconto entre 0 e {fmt.pct(data.max_rate, 0)}.</p>}
        {data.can_edit ? (
          <div className="adm-row" style={{ marginTop: '0.75rem' }}>
            <Btn variant="primary" busy={busy} disabled={!changed} onClick={save}>Salvar desconto</Btn>
            {changed && <span className="adm-note">A tabela abaixo mostra o valor salvo; salve para ver o efeito.</span>}
          </div>
        ) : <p className="adm-note">Só o Gestor altera o desconto.</p>}
      </Card>

      <Card className="adm-section" flush title="Preço de cada ração com recorrência"
        subtitle="Para incluir ou tirar uma ração, ou escolher as frequências (quinzenal, todo mês, 60 dias), abra o cadastro do produto (Produtos).">
        {data.skus.length === 0 ? <EmptyState title="Nenhuma ração marcada">Marque “Pode virar pedido recorrente” nos produtos de ração.</EmptyState> : (
          <div className="adm-table-wrap"><table className="adm-table">
            <thead><tr>
              <th>Ração</th><th className="r">Preço cheio</th><th className="r">Todo mês</th><th className="r">Margem</th>
              <th className="r">Membro</th><th className="r">Membro todo mês</th><th className="r">Margem</th>
            </tr></thead>
            <tbody>{data.skus.map((r) => (
              <tr key={r.sku_id}>
                <td className="adm-cell-title">{r.name}{r.below_cost && <> <Badge tone="danger">abaixo do custo</Badge></>}<div className="adm-cell-sub">{r.code}{r.section ? ` · ${r.section}` : ''}{r.frequencies?.length ? ` · ${r.frequencies.map((f) => FREQ_SHORT[f] || `${f} dias`).join(', ')}` : ''}</div></td>
                <td className="r adm-num">{fmt.money(r.list_price_cents)}</td>
                <td className="r adm-num"><strong>{fmt.money(r.recurring_price_cents)}</strong></td>
                <td className="r">{r.recurring_margin === null ? <span className="adm-muted">sem custo</span> : <Badge tone={marginTone(r.recurring_margin)}>{fmt.pct(r.recurring_margin, 0)}</Badge>}</td>
                <td className="r adm-num">{fmt.money(r.member_price_cents)}</td>
                <td className="r adm-num"><strong>{fmt.money(r.recurring_member_price_cents)}</strong></td>
                <td className="r">{r.recurring_member_margin === null ? <span className="adm-muted">sem custo</span> : <Badge tone={marginTone(r.recurring_member_margin)}>{fmt.pct(r.recurring_member_margin, 0)}</Badge>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
    </>
  );
}
