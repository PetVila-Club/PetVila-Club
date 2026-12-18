import { useEffect, useState } from 'react';
import { health } from '../api/client';

/** Meios de pagamento ligados no /admin (Configurações › Pagamentos). O servidor confere de novo no checkout. */
export interface PaymentMethods { store: string[]; recurring: string[] }

const DEFAULT: PaymentMethods = { store: ['CREDIT_CARD', 'PIX'], recurring: ['CREDIT_CARD', 'PIX'] };
let cached: Promise<PaymentMethods> | null = null;

function load(): Promise<PaymentMethods> {
  if (!cached) {
    cached = health().then((h) => h.billing || DEFAULT).catch(() => {
      cached = null;
      return DEFAULT;
    });
  }
  return cached;
}

export function usePaymentMethods(): PaymentMethods {
  const [methods, setMethods] = useState<PaymentMethods>(DEFAULT);
  useEffect(() => {
    let alive = true;
    load().then((m) => { if (alive) setMethods(m); });
    return () => { alive = false; };
  }, []);
  return methods;
}
