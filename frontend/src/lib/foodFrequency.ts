/** Frequências da ração recorrente (dias entre entregas), liberadas por ração no /admin. 14 = quinzenal no Asaas (BIWEEKLY). */
export const FREQ_LABEL: Record<number, string> = { 14: 'Quinzenal', 30: 'Mensal', 60: '60 dias' };

/** Entre parênteses, ao lado do nome da ração. */
export const freqShort = (days: number) => ({ 14: 'quinzenal', 30: 'todo mês', 60: 'a cada 60 dias' } as Record<number, string>)[days] || `a cada ${days} dias`;

/** Trecho de frase: "receber esta ração {freqText(14)}". */
export const freqText = (days: number) =>
  ({ 14: 'a cada 14 dias (quinzenal)', 30: 'todo mês', 60: 'a cada 60 dias' } as Record<number, string>)[days] || `a cada ${days} dias`;

/** Rótulo do valor recorrente no resumo: "Por mês", "Por quinzena"... */
export const perText = (days: number) =>
  ({ 14: 'Por quinzena', 30: 'Por mês', 60: 'A cada 60 dias' } as Record<number, string>)[days] || 'Por entrega';

/** Frequência sugerida: mensal quando a ração oferece, senão a primeira liberada. */
export const defaultFreq = (freqs: number[] | undefined) => (!freqs?.length || freqs.includes(30) ? 30 : freqs[0]);

/** Selo do card da loja. */
export const recurringFlag = (freqs: number[] | undefined) =>
  !freqs?.length || freqs.includes(30) ? 'Receba todo mês' : freqs.includes(14) ? 'Receba a cada 15 dias' : 'Receba a cada 60 dias';
