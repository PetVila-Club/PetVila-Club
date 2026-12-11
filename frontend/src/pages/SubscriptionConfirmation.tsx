import { Link, useSearchParams } from 'react-router-dom';
import type { Order, Subscription } from '../api/types';
import { Alert, Spinner, StatusBadge } from '../components/common';
import { PaymentBox } from '../components/PaymentBox';
import { AutoCardRedirect, BillingSwitch } from '../components/PayFlow';
import { useLiveRefresh } from '../lib/useLiveRefresh';
import { money } from '../lib/format';
import { PageHero } from '../components/PageHero';
import { useApi } from '../lib/useApi';

export default function SubscriptionConfirmation() {
  const [params] = useSearchParams();
  const ids = (params.get('ids') || '').split(',').filter(Boolean);
  const { data, loading, reload } = useApi<Subscription[]>('/me/subscriptions/');
  const orderId = params.get('pedido');
  const order = useApi<Order>(orderId ? `/me/orders/${orderId}/` : null);
  useLiveRefresh(reload);

  if (loading && !data) return <Spinner />;
  const subs = (data || []).filter((s) => ids.includes(String(s.id)));
  if (!subs.length) return <div className="wrap page"><Alert tone="error">Não encontramos esta contratação. Veja em Minha Vila.</Alert></div>;
  const onlyFood = subs.every((s) => s.kind === 'food');

  return (
    <>
    <PageHero tone="patinha" compact art={onlyFood ? 'dog' : 'boxes'} title={onlyFood ? 'Ração todo mês,' : 'Bem-vindos'} emphasis={onlyFood ? 'confirmada.' : 'à Vila.'}>
      <p>{onlyFood
        ? 'Cada ração tem número e cobrança mensal próprios no cartão. A primeira entrega sai assim que o pagamento é confirmado.'
        : 'Cada assinatura tem número próprio e cobrança própria. O estado abaixo é o real: a curadoria só começa depois que o pagamento é confirmado.'}</p>
    </PageHero>
    <div className="wrap page">
      <AutoCardRedirect payments={[...subs.map((s) => s.pending_payment), order.data?.payment]} enabled={params.get('pagar') === '1'} />
      <div className="grid grid--2">
        {subs.map((s) => (
          <section className="card stack" key={s.id}>
            <div className="summary__row">
              <h2 style={{ fontSize: 'var(--step-1)' }}>{s.plan_name || s.sku_name}{s.dog_name ? ` · ${s.dog_name}` : ''}</h2>
              <StatusBadge status={s.status} label={s.status_label} />
            </div>
            <p className="small muted">Assinatura {s.number} · {money(s.total_per_cycle_cents)} por ciclo</p>
            {s.pending_payment ? <PaymentBox payment={s.pending_payment} onChange={() => reload()} /> : (
              s.status === 'active' ? <Alert tone="ok">{s.kind === 'food' ? 'Pagamento confirmado. A primeira entrega já está em separação.' : 'Pagamento confirmado. A curadoria do primeiro kit já começou.'}</Alert>
                : <Alert tone="info">A cobrança está sendo gerada pelo provedor. Atualize em instantes.</Alert>
            )}
          </section>
        ))}
        {order.data && (
          <section className="card stack">
            <div className="summary__row">
              <h2 style={{ fontSize: 'var(--step-1)' }}>Pedido da loja {order.data.number}</h2>
              <StatusBadge status={order.data.status} label={order.data.status_label} />
            </div>
            <p className="small muted">
              {order.data.lines.map((l) => `${l.quantity} × ${l.product_name}`).join(', ')} · {money(order.data.total_cents)}
              {order.data.member_pricing && order.data.discount_cents > 0 ? `, com ${money(order.data.discount_cents)} de preço de membro` : ''}
            </p>
            {order.data.payment && order.data.payment.status !== 'DELETED' && <PaymentBox payment={order.data.payment} onChange={() => order.reload()} />}
            <BillingSwitch order={order.data} onChanged={() => order.reload()} />
          </section>
        )}
      </div>
      {params.get('carrinho') === 'revisar' && (
        <Alert tone="warn">Os itens de compra única não entraram nesta contratação porque os valores mudaram. <Link to="/carrinho">Revise o carrinho</Link>.</Alert>
      )}
      <div className="btn-row" style={{ marginTop: '2rem' }}>
        <Link to="/minha-vila/assinaturas" className="btn">Ir para Minha Vila</Link>
      </div>
    </div>
    </>
  );
}
