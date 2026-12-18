import { useEffect, useState } from 'react';
import { api } from '../api/client';

export interface DeliveryDayOption {
  day: number; first_delivery_on: string; first_billing_on: string; first_ship_on: string; charged_now: boolean;
}
export interface DeliveryDays {
  enabled: boolean; days: DeliveryDayOption[]; transit_days: number | null; recommended: number | null;
  partial?: boolean; reason?: string;
}

const WEEKDAY = new Intl.DateTimeFormat('pt-BR', { weekday: 'short', timeZone: 'UTC' });
/** "qui, 15/01" a partir de AAAA-MM-DD, sem deslocar fuso. */
export function shortDay(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number);
  return `${WEEKDAY.format(new Date(Date.UTC(y, m - 1, d))).replace('.', '')}, ${String(d).padStart(2, '0')}/${String(m).padStart(2, '0')}`;
}

/**
 * Dia de receber: o assinante escolhe o dia do mês, entre os liberados no /admin.
 * Para cada dia, mostra quando chega a primeira entrega (para o CEP) e quando é a cobrança.
 * Devolve null em `onChange` quando o recurso está desligado ou não se aplica (ração quinzenal).
 */
export function DeliveryDayPicker({ kind, plan, items, cep, value, onChange, title }: {
  kind: 'kit' | 'food'; plan?: string; items?: { sku_id: number; quantity: number; frequency_days?: number }[];
  cep?: string | null; value: number | null; onChange: (day: number | null) => void; title?: string;
}) {
  const [data, setData] = useState<DeliveryDays | null>(null);
  const itemsKey = JSON.stringify(items ?? []);

  useEffect(() => {
    let alive = true;
    api<DeliveryDays>('/checkout/delivery-days/', { body: { kind, plan, items, cep: cep || undefined } })
      .then((d) => {
        if (!alive) return;
        setData(d);
        if (!d.enabled) onChange(null);
        else if (value === null || !d.days.some((o) => o.day === value)) onChange(d.recommended);
      })
      .catch(() => { if (alive) { setData(null); onChange(null); } });
    return () => { alive = false; };
  }, [kind, plan, itemsKey, cep]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!data) return null;
  if (!data.enabled) {
    return data.reason ? <p className="small muted">{data.reason}</p> : null;
  }
  return (
    <fieldset className="delivery-day">
      <legend>{title || 'Quando você quer receber?'}</legend>
      <p className="field__hint" style={{ marginBottom: '0.6rem' }}>
        Escolha o dia do mês. O 1º pagamento é feito agora e já vale para a primeira entrega. Nos meses seguintes, a gente cobra e despacha com antecedência para chegar até esse dia{cep ? ' no seu CEP' : ''}. Dá para trocar depois na Minha Vila.
      </p>
      <div className="choice-grid">
        {data.days.map((o) => (
          <label className="choice" key={o.day}>
            <input type="radio" name={`delivery-day-${kind}`} checked={value === o.day} onChange={() => onChange(o.day)} />
            <strong>Todo dia {o.day}</strong>
            <span className="small">1ª entrega até {shortDay(o.first_delivery_on)}</span>
            <span className="small muted">Depois, cobrança todo dia {Number(o.first_billing_on.slice(8, 10))}</span>
          </label>
        ))}
      </div>
      <p className="small muted" style={{ marginTop: '0.5rem' }}>
        Data prevista, contando o prazo da transportadora{data.transit_days ? ` (${data.transit_days} dias úteis)` : ''}.
        {data.partial ? ' A ração quinzenal não entra no dia escolhido: ela chega a cada 14 dias a partir da primeira.' : ''}
      </p>
    </fieldset>
  );
}
