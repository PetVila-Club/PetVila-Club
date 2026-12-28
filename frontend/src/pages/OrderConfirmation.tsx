import { TrackingList } from '../components/TrackingList';
import { useLiveRefresh } from '../lib/useLiveRefresh';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { AutoCardRedirect, BillingSwitch } from '../components/PayFlow';
import type { Order } from '../api/types';
import { Alert, Spinner, StatusBadge } from '../components/common';
import { PaymentBox } from '../components/PaymentBox';
import { money } from '../lib/format';
import { PageHero } from '../components/PageHero';
import { useApi } from '../lib/useApi';

export default function OrderConfirmation() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const { data: order, loading, error, reload } = useApi<Order>(`/me/orders/${id}/`);

  useLiveRefresh(reload);

  if (loading && !order) return <Spinner />;
  if (error || !order) return <div className="wrap page"><Alert tone="error">{error?.message || 'Pedido não encontrado.'}</Alert></div>;

  return (
    <>
    <PageHero tone="patinha" compact art="dog" label={`Pedido ${order.number}`} title={order.status === 'pending_payment' ? 'Pedido recebido' : order.status_label}>
      <p>
        Situação real do pedido: <StatusBadge status={order.status} label={order.status_label} />{' '}
        {order.status === 'pending_payment' && 'A separação começa assim que o pagamento for confirmado pelo provedor.'}
      </p>
    </PageHero>
    <div className="wrap page">
      <AutoCardRedirect payments={[order.payment]} enabled={params.get('pagar') === '1'} />
      {params.get('voltou') === '1' && order.status === 'pending_payment' && order.payment?.billing_type === 'CREDIT_CARD' && (
        <Alert tone="info">Voltamos do Asaas. Assim que o pagamento for aprovado, o pedido muda sozinho para “Pago”.</Alert>
      )}
      <section className="card stack" style={{ marginBottom: '1.5rem' }}>
        <h2 style={{ fontSize: 'var(--step-1)' }}>Acompanhe seu pedido</h2>
        <p>Pagamento confirmado → Em separação → Enviado → Entregue</p>
        {order.shipments.map((shipment) => <div key={shipment.id}>
          <strong>{shipment.number}</strong> · <StatusBadge status={shipment.status} label={shipment.status_label} />
          {(shipment.trackings?.length ?? 0) > 1 ? <TrackingList trackings={shipment.trackings!} /> : <>
          {shipment.tracking_code && <p>Rastreio: {shipment.tracking_code}</p>}
          {shipment.tracking_url && <a href={shipment.tracking_url} target="_blank" rel="noreferrer">Acompanhar entrega</a>}</>}
        </div>)}
        <button className="btn btn--sm btn--ghost" onClick={reload} disabled={loading}>Atualizar andamento</button>
      </section>
      <div className="grid grid--2" style={{ alignItems: 'start' }}>
        <div className="stack">
          {order.payment && order.payment.status !== 'DELETED' && <PaymentBox payment={order.payment} onChange={() => reload()} />}
          <BillingSwitch order={order} onChanged={() => reload()} />
        </div>
        <section className="card stack">
          <h2 style={{ fontSize: 'var(--step-1)' }}>Itens</h2>
          <ul className="list">
            {order.lines.map((l) => (
              <li className="list__item small" key={l.id}><span>{l.quantity} × {l.product_name} <span className="muted">({l.sku_code})</span></span><span>{money(l.total_cents)}</span></li>
            ))}
          </ul>
          <div className="summary">
            <div className="summary__row"><span>Frete{order.shipping_service ? ` (${order.shipping_service})` : ''}</span><span>{money(order.shipping_cents)}</span></div>
            {order.discount_cents > 0 && <div className="summary__row"><span>Preço de membro</span><span>− {money(order.discount_cents)}</span></div>}
            <div className="summary__row summary__row--total"><span>Total</span><span>{money(order.total_cents)}</span></div>
          </div>
          <Link to="/minha-vila/pedidos" className="btn btn--ghost">Acompanhar em Minha Vila</Link>
        </section>
      </div>
    </div>
    </>
  );
}
