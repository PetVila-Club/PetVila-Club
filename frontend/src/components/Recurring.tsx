/**
 * Ração como opção do pedido: ao pôr no carrinho, o cliente escolhe receber com recorrência (quinzenal, todo mês
 * ou a cada 60 dias, conforme liberado para a ração no /admin, com o desconto de recorrência) ou comprar só desta
 * vez. A escolha pode ser trocada no carrinho.
 */
import { useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import { money } from '../lib/format';
import { defaultFreq, FREQ_LABEL, freqText } from '../lib/foodFrequency';

export { defaultFreq, FREQ_LABEL, freqText, perText } from '../lib/foodFrequency';
import './recurring.css';

export const pct = (rate: number | null | undefined) => `${Math.round((rate ?? 0) * 100)}%`;

interface ChoiceProps {
  open: boolean;
  name: string;
  quantity: number;
  unitCents: number;
  recurringUnitCents: number;
  rate: number;
  /** Frequências que esta ração oferece (dias). Sem lista, só mensal. */
  frequencies?: number[];
  /** Preço por entrega no Club (preço de membro + recorrência), para quem ainda não assina. */
  clubUnitCents?: number | null;
  /** Rótulo do próximo passo ("ao carrinho" ou "ao checkout"). */
  next?: string;
  /** Frequência escolhida em dias, ou null para comprar só desta vez. */
  onChoose: (frequency: number | null) => void;
  onClose: () => void;
}

/** Janela aberta logo depois de "Adicionar ao carrinho" numa ração. */
export function RecurringChoiceDialog({ open, name, quantity, unitCents, recurringUnitCents, rate, frequencies, clubUnitCents, next, onChoose, onClose }: ChoiceProps) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dlg = ref.current;
    if (!dlg) return;
    if (open && !dlg.open) dlg.showModal?.();
    if (!open && dlg.open) dlg.close();
  }, [open]);
  const saving = (unitCents - recurringUnitCents) * quantity;
  const freqs = frequencies?.length ? frequencies : [30];
  const main = defaultFreq(freqs);
  const only = freqs.length === 1 ? freqs[0] : null;
  return (
    <dialog ref={ref} className="rec-dialog" aria-labelledby="rec-title" onClose={onClose}
      onClick={(e) => { if (e.target === ref.current) onClose(); }}>
      <div className="rec-dialog__in">
        <button type="button" className="rec-dialog__x" aria-label="Fechar" onClick={onClose}>×</button>
        <p className="rec-dialog__eyebrow">{quantity} × {name}</p>
        <h2 id="rec-title">{only ? `Quer receber esta ração ${freqText(only)}?` : 'Quer receber esta ração com recorrência?'}</h2>
        <div className="rec-options">
          {freqs.map((f) => (
            <button type="button" key={f} className={`rec-option${f === main ? ' rec-option--main' : ''}`} onClick={() => onChoose(f)} autoFocus={f === main}>
              <span className="rec-option__top">
                <strong>{f === 30 ? 'Receber todo mês' : f === 14 ? 'Receber a cada 15 dias' : 'Receber a cada 60 dias'}</strong>
                {rate > 0 && <span className="rec-badge">−{pct(rate)}</span>}
              </span>
              <span className="rec-option__price">
                {rate > 0 && <span className="price--old">{money(unitCents)}</span>}
                <span>{money(recurringUnitCents)}</span><small> cada entrega</small>
              </span>
              <span className="rec-option__copy">
                {saving > 0 ? `Economia de ${money(saving)} por entrega. ` : ''}
                {f === 14 ? 'Entrega e cobrança automática a cada 14 dias. ' : f === 60 ? 'Entrega e cobrança automática a cada 60 dias. ' : 'Cobrança automática todo mês. '}
                Pause ou cancele quando quiser pela Minha Vila.
              </span>
            </button>
          ))}
          <button type="button" className="rec-option" onClick={() => onChoose(null)}>
            <span className="rec-option__top"><strong>Comprar só desta vez</strong></span>
            <span className="rec-option__price"><span>{money(unitCents)}</span><small> cada</small></span>
            <span className="rec-option__copy">Compra única, no cartão ou Pix.</span>
          </button>
        </div>
        {clubUnitCents != null && clubUnitCents < recurringUnitCents && (
          <p className="rec-club">
            <strong>No Club, sai por {money(clubUnitCents)} cada entrega.</strong> Assinantes pagam preço de membro com o desconto de
            recorrência por cima, e o cão ganha um kit por mês. <Link to="/planos" onClick={onClose}>Conhecer o Club</Link>
          </p>
        )}
        {next && <p className="small muted">Depois de escolher, seguimos {next}.</p>}
      </div>
    </dialog>
  );
}

/** Seletor "Uma vez / Quinzenal / Todo mês / A cada 60 dias" de uma linha do carrinho (só as liberadas para a ração). */
export function RecurringToggle({ value, frequencies, rate, onChange, label }: {
  value: number | null; frequencies?: number[]; rate: number; onChange: (v: number | null) => void; label: string;
}) {
  const freqs = frequencies?.length ? frequencies : [30];
  const off = rate > 0 ? ` −${pct(rate)}` : '';
  return (
    <div className="rec-toggle" role="radiogroup" aria-label={`Como receber ${label}`}>
      <button type="button" role="radio" aria-checked={value === null} className={value === null ? 'is-on' : ''} onClick={() => onChange(null)}>Uma vez</button>
      {freqs.map((f) => (
        <button type="button" role="radio" key={f} aria-checked={value === f} className={value === f ? 'is-on' : ''} onClick={() => onChange(f)}>
          {freqs.length === 1 && f === 30 ? 'Todo mês' : FREQ_LABEL[f] || `${f} dias`}{freqs.length === 1 ? off : ''}
        </button>
      ))}
    </div>
  );
}
