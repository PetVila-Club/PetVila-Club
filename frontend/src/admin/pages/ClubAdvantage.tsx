/**
 * Vantagem do Club (Campanhas e cupons): configura a calculadora "quanto você economiza sendo da Vila" da loja e a
 * vantagem mostrada no carrinho/checkout. Os números vêm da precificação real; aqui só se escolhe o que entra na
 * conta, os textos e os valores sugeridos.
 */
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { type ClubAdvantageData, computeAdvantage, defaultInput } from '../../lib/clubAdvantage';
import { COMMITMENT_LABEL } from '../../lib/format';
import { storeUrl } from '../../lib/hosts';
import { adminApi, useAdminApi } from '../api';
import { Badge, Btn, Card, ErrorBox, Field, fmt, Kpi, Loading, MoneyInput, useAction } from '../ui';

interface Config {
  enabled: boolean; title: string; subtitle: string; shipping_basis: 'orders' | 'fixed' | 'off';
  shipping_fixed_cents: number | null; orders_per_month_default: number; spend_defaults: Record<string, number>;
  spend_default_cents: number; spend_max_cents: number; include_box_value: boolean; show_in_cart: boolean;
  show_in_product: boolean; highlight_count: number;
}
interface Shipping {
  per_order_cents: number; estimate_cents: number; source: 'orders' | 'fixed' | 'fixed_fallback'; basis: string;
  members_rule: boolean; conditions: string[]; orders_sample: number; orders_avg_cents: number | null; fixed_cents: number;
  rules: { id: number; name: string; describe: string }[];
}
interface Data { config: Config; preview: ClubAdvantageData; shipping: Shipping; warnings: string[]; can_edit: boolean }

const SOURCE: Record<Shipping['source'], string> = {
  orders: 'média do frete cotado dos pedidos pagos (90 dias)',
  fixed: 'valor fixo',
  fixed_fallback: 'valor fixo, até haver 5 pedidos pagos em 90 dias',
};

export default function ClubAdvantage() {
  const { data, error, reload } = useAdminApi<Data>('/admin/club-advantage/');
  const { busy, run } = useAction();
  const [form, setForm] = useState<Config | null>(null);
  useEffect(() => { if (data) setForm(data.config); }, [data]);

  const preview = useMemo(() => {
    if (!data || !form) return null;
    const draft: ClubAdvantageData = {
      ...data.preview,
      departments: data.preview.departments.map((d) => ({ ...d, default_spend_cents: form.spend_defaults[d.slug] ?? d.default_spend_cents })),
    };
    return computeAdvantage(draft, defaultInput(draft));
  }, [data, form]);

  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data || !form) return <Loading />;

  const edit = data.can_edit;
  const set = <K extends keyof Config>(k: K, v: Config[K]) => setForm((f) => (f ? { ...f, [k]: v } : f));
  const changed = JSON.stringify(form) !== JSON.stringify(data.config);
  const save = () => run(async () => { await adminApi.patch('/club-advantage/', form); reload(); }, 'Calculadora do Club salva');
  const ship = data.shipping;
  const p = data.preview;

  return (
    <>
      <p className="adm-muted adm-section">
        A calculadora fica na página do Club da loja (Planos) e é chamada pela faixa do Club, pela página do produto e pelo carrinho.
        A conta usa o desconto de membro de cada departamento, o frete grátis só para membros e o valor na loja dos produtos do box.
        Mude preços em Financeiro › Preço dos produtos; a calculadora acompanha em até 5 minutos.
      </p>

      {data.warnings.length > 0 && (
        <Card className="adm-section" title="Pontos de atenção">
          <ul className="adm-list" style={{ margin: 0, paddingLeft: '1.1rem' }}>{data.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
        </Card>
      )}

      <div className="adm-grid adm-grid--kpi">
        <Kpi label="Calculadora na loja" value={data.config.enabled ? 'Ligada' : 'Desligada'} tone={data.config.enabled ? 'ok' : 'warn'} />
        <Kpi label="Departamentos com preço de membro" value={`${p.departments.filter((d) => d.skus_with_member_price).length} de ${p.departments.length}`} />
        <Kpi label="Frete grátis por pedido" value={fmt.money(ship.per_order_cents)} hint={ship.members_rule ? SOURCE[ship.source] : 'sem regra só para membros'} />
        <Kpi label="Abre mostrando" value={preview ? `${fmt.money(preview.monthly)}/mês` : '—'} hint="com os gastos sugeridos abaixo" />
      </div>

      <Card className="adm-section" title="Na loja" subtitle="Textos da calculadora e onde a vantagem do Club aparece.">
        <div className="adm-form">
          <Field label="Calculadora">
            <select value={form.enabled ? '1' : '0'} disabled={!edit} onChange={(e) => set('enabled', e.target.value === '1')}>
              <option value="1">Ligada</option><option value="0">Desligada</option>
            </select>
          </Field>
          <Field label="Título" wide><input value={form.title} maxLength={90} disabled={!edit} onChange={(e) => set('title', e.target.value)} /></Field>
          <Field label="Texto" wide><textarea value={form.subtitle} maxLength={300} rows={2} disabled={!edit} onChange={(e) => set('subtitle', e.target.value)} /></Field>
          <Field label="Carrinho e checkout" hint="Membro vê quanto economizou no pedido (preço de membro + frete grátis).">
            <select value={form.show_in_cart ? '1' : '0'} disabled={!edit} onChange={(e) => set('show_in_cart', e.target.value === '1')}>
              <option value="1">Mostrar a economia de membro</option><option value="0">Não mostrar</option>
            </select>
          </Field>
          <Field label="Página do produto" hint="Link “Calcular quanto economizo no mês” no aviso do Club.">
            <select value={form.show_in_product ? '1' : '0'} disabled={!edit} onChange={(e) => set('show_in_product', e.target.value === '1')}>
              <option value="1">Mostrar o link</option><option value="0">Não mostrar</option>
            </select>
          </Field>
        </div>
      </Card>

      <Card className="adm-section" title="Frete grátis na conta"
        subtitle={<>Só entra se houver regra de frete grátis ativa “só membros do Club” em <Link to="/admin/configuracoes">Configurações › Frete</Link>. O limite “frete cotado até” da regra corta o valor.</>}>
        <div className="adm-form">
          <Field label="Valor do frete por pedido">
            <select value={form.shipping_basis} disabled={!edit} onChange={(e) => set('shipping_basis', e.target.value as Config['shipping_basis'])}>
              <option value="orders">Média dos pedidos reais (90 dias)</option>
              <option value="fixed">Valor fixo</option>
              <option value="off">Não contar o frete</option>
            </select>
          </Field>
          <Field label="Valor fixo" hint={`Vazio = frete de reserva (${fmt.money(ship.fixed_cents)}). Também vale enquanto houver menos de 5 pedidos.`}>
            <MoneyInput value={form.shipping_fixed_cents} disabled={!edit} onChange={(v) => set('shipping_fixed_cents', v)} placeholder="frete de reserva" />
          </Field>
        </div>
        <p className="adm-note">
          Pedidos pagos nos últimos 90 dias com frete cotado: {fmt.num(ship.orders_sample)}{ship.orders_avg_cents ? ` · média ${fmt.money(ship.orders_avg_cents)}` : ''}.
          {' '}Regras só para membros: {ship.rules.length ? ship.rules.map((r) => `${r.name} (${r.describe})`).join('; ') : <Badge tone="warn">nenhuma</Badge>}
        </p>
      </Card>

      <Card className="adm-section" flush title="Desconto de membro por departamento"
        subtitle="Média sobre a soma dos preços da loja dos produtos à venda (sem promoção). Produto sem preço de membro conta como 0%. O gasto sugerido é onde a régua da calculadora começa.">
        <div className="adm-table-wrap"><table className="adm-table">
          <thead><tr>
            <th>Departamento</th><th className="r">Produtos</th><th className="r">Com preço de membro</th>
            <th className="r">Desconto médio</th><th className="r">Maior desconto</th><th className="r">Gasto sugerido/mês</th>
          </tr></thead>
          <tbody>{p.departments.map((d) => (
            <tr key={d.slug}>
              <td className="adm-cell-title">{d.name}</td>
              <td className="r adm-num">{fmt.num(d.skus)}</td>
              <td className="r adm-num">{d.skus_with_member_price ? fmt.num(d.skus_with_member_price) : <Badge tone="warn">nenhum</Badge>}</td>
              <td className="r adm-num"><strong>{fmt.pct(d.discount_pct, 1)}</strong></td>
              <td className="r adm-num">{fmt.pct(d.best_pct, 0)}</td>
              <td className="r" style={{ minWidth: '9rem' }}>
                <MoneyInput value={form.spend_defaults[d.slug] ?? d.default_spend_cents} disabled={!edit}
                  onChange={(v) => set('spend_defaults', { ...form.spend_defaults, [d.slug]: v ?? 0 })} />
              </td>
            </tr>))}</tbody>
        </table></div>
        <div className="adm-form" style={{ padding: '1rem 1.25rem' }}>
          <Field label="Máximo da régua" hint="Gasto mensal máximo por departamento.">
            <MoneyInput value={form.spend_max_cents} disabled={!edit} onChange={(v) => set('spend_max_cents', v ?? 60000)} />
          </Field>
          <Field label="Pedidos por mês (início)">
            <input type="number" min={1} max={8} value={form.orders_per_month_default} disabled={!edit}
              onChange={(e) => set('orders_per_month_default', Math.min(8, Math.max(1, Number(e.target.value) || 1)))} />
          </Field>
        </div>
      </Card>

      <Card className="adm-section" flush title="Valor do box na conta"
        subtitle="Soma na loja dos produtos do box (Financeiro › Preço dos boxes › Valor na loja) menos a mensalidade da modalidade escolhida. Só entra quando a soma é maior.">
        <div className="adm-form" style={{ padding: '1rem 1.25rem 0' }}>
          <Field label="Produtos a mais no box">
            <select value={form.include_box_value ? '1' : '0'} disabled={!edit} onChange={(e) => set('include_box_value', e.target.value === '1')}>
              <option value="1">Entra na economia</option><option value="0">Não entra</option>
            </select>
          </Field>
        </div>
        <div className="adm-table-wrap"><table className="adm-table">
          <thead><tr><th>Box</th><th className="r">Valor na loja</th>{[1, 3, 6, 12].map((m) => <th key={m} className="r">{COMMITMENT_LABEL[m]}</th>)}</tr></thead>
          <tbody>{p.plans.map((plan) => (
            <tr key={plan.code}>
              <td className="adm-cell-title">{plan.name}</td>
              <td className="r adm-num">{plan.store_value_cents ? fmt.money(plan.store_value_cents) : <span className="adm-muted">—</span>}</td>
              {[1, 3, 6, 12].map((m) => {
                const price = plan.prices.find((x) => x.months === m)?.price_cents;
                if (!price) return <td key={m} className="r adm-muted">—</td>;
                const extra = plan.store_value_cents ? plan.store_value_cents - price : null;
                return (
                  <td key={m} className="r adm-num">{fmt.money(price)}
                    {extra !== null && <div className="adm-cell-sub">{extra > 0 ? <Badge tone="ok">+{fmt.money(extra)}</Badge> : <Badge tone="warn">não entra</Badge>}</div>}
                  </td>
                );
              })}
            </tr>))}</tbody>
        </table></div>
      </Card>

      <Card className="adm-section" title="O que fica na mesa sem o Club"
        subtitle="Produtos à venda com a maior diferença em reais para o preço de membro, mostrados abaixo da calculadora.">
        <div className="adm-form">
          <Field label="Quantos produtos" hint="0 esconde a faixa.">
            <input type="number" min={0} max={12} value={form.highlight_count} disabled={!edit}
              onChange={(e) => set('highlight_count', Math.min(12, Math.max(0, Number(e.target.value) || 0)))} />
          </Field>
        </div>
        {p.highlights.length > 0 && (
          <p className="adm-note">Hoje: {p.highlights.map((h) => `${h.name} (${fmt.money(h.list_price_cents)} → ${fmt.money(h.member_price_cents)})`).join(' · ')}</p>
        )}
      </Card>

      <div className="adm-row adm-section">
        {edit ? <Btn variant="primary" busy={busy} disabled={!changed} onClick={save}>Salvar</Btn> : <span className="adm-note">Só Gestor e Financeiro alteram.</span>}
        <a className="adm-link" href={`${storeUrl()}planos#calculadora`} target="_blank" rel="noreferrer">Ver a calculadora na loja ↗</a>
        {changed && <span className="adm-note">A prévia dos números acima só muda depois de salvar.</span>}
      </div>
    </>
  );
}
