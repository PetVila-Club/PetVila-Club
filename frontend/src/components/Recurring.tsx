/**
 * Ração como opção do pedido: ao pôr no carrinho, o cliente escolhe receber todo mês (com o desconto
 * de recorrência configurado no /admin) ou comprar só desta vez. A escolha pode ser trocada no carrinho.
 */
import { useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import { money } from '../lib/format';
import './recurring.css';

export const pct = (rate: number | null | undefined) => `${Math.round((rate ?? 0) * 100)}%`;

interface ChoiceProps {
  open: boolean;
  name: string;
  quantity: number;
  unitCents: number;
  recurringUnitCents: number;
  rate: number;
  /** Preço por entrega no Club (preço de membro + recorrência), para quem ainda não assina. */
  clubUnitCents?: number | null;
  /** Rótulo do próximo passo ("ao carrinho" ou "ao checkout"). */
  next?: string;
  onChoose: (recurring: boolean) => void;
  onClose: () => void;
}

/** Janela aberta logo depois de "Adicionar ao carrinho" numa ração. */
export function RecurringChoiceDialog({ open, name, quantity, unitCents, recurringUnitCents, rate, clubUnitCents, next, onChoose, onClose }: ChoiceProps) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dlg = ref.current;
    if (!dlg) return;
    if (open && !dlg.open) dlg.showModal?.();
    if (!open && dlg.open) dlg.close();
  }, [open]);
  const saving = (unitCents - recurringUnitCents) * quantity;
  return (
    <dialog ref={ref} className="rec-dialog" aria-labelledby="rec-title" onClose={onClose}
      onClick={(e) => { if (e.target === ref.current) onClose(); }}>
      <div className="rec-dialog__in">
        <button type="button" className="rec-dialog__x" aria-label="Fechar" onClick={onClose}>×</button>
        <p className="rec-dialog__eyebrow">{quantity} × {name}</p>
        <h2 id="rec-title">Quer receber esta ração todo mês?</h2>
        <div className="rec-options">
          <button type="button" className="rec-option rec-option--main" onClick={() => onChoose(true)} autoFocus>
            <span className="rec-option__top">
              <strong>Receber todo mês</strong>
              {rate > 0 && <span className="rec-badge">−{pct(rate)}</span>}
            </span>
            <span className="rec-option__price">
              {rate > 0 && <span className="price--old">{money(unitCents)}</span>}
              <span>{money(recurringUnitCents)}</span><small> cada entrega</small>
            </span>
            <span className="rec-option__copy">
              {saving > 0 ? `Economia de ${money(saving)} por mês. ` : ''}
              Cobrança mensal no cartão de crédito. Pause ou cancele quando quiser pela Minha Vila.
            </span>
          </button>
          <button type="button" className="rec-option" onClick={() => onChoose(false)}>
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

/** Seletor "Uma vez / Todo mês" de uma linha do carrinho. */
export function RecurringToggle({ recurring, rate, onChange, label }: { recurring: boolean; rate: number; onChange: (v: boolean) => void; label: string }) {
  return (
    <div className="rec-toggle" role="radiogroup" aria-label={`Como receber ${label}`}>
      <button type="button" role="radio" aria-checked={!recurring} className={!recurring ? 'is-on' : ''} onClick={() => onChange(false)}>Uma vez</button>
      <button type="button" role="radio" aria-checked={recurring} className={recurring ? 'is-on' : ''} onClick={() => onChange(true)}>
        Todo mês{rate > 0 ? ` −${pct(rate)}` : ''}
      </button>
    </div>
  );
}
