import { useEffect } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Spinner } from '../components/common';
import { takeReturn } from '../components/PayFlow';

/**
 * Volta do Asaas depois do pagamento (callback successUrl). Não confirma nada sozinha: a confirmação real vem do
 * aviso do Asaas. Leva o cliente de volta à tela do pedido ou da assinatura, que segue para a próxima cobrança.
 */
export default function PaymentReturn() {
  const [params] = useSearchParams();
  const navigate = useNavigate();

  useEffect(() => {
    const ref = params.get('ref') || '';
    const [kind, id] = ref.split('-');
    let path = takeReturn();
    if (!path) {
      if (kind === 'order' && /^\d+$/.test(id || '')) path = `/pedido/${id}`;
      else if (kind === 'subscription' && /^\d+$/.test(id || '')) path = `/assinatura/confirmada?ids=${id}`;
      else path = '/minha-vila/pagamentos';
    }
    const url = new URL(path, window.location.origin);
    url.searchParams.set('pagar', '1');
    url.searchParams.set('voltou', '1');
    navigate(url.pathname + url.search, { replace: true });
  }, [params, navigate]);

  return <div className="wrap page"><p className="muted" style={{ textAlign: 'center' }}>Recebemos você de volta. Conferindo o pagamento…</p><Spinner /></div>;
}
