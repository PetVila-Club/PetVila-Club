import { useAuth } from '../lib/auth';
import { cpfMask } from '../lib/format';
import { Field } from './common';

/**
 * Cartão digitado na loja (18/12/2026). Os dados vão direto para o Asaas na hora do pagamento: a PetVila
 * não guarda o cartão. Fica só em memória enquanto a tela está aberta.
 */
export type CardState = { holder_name: string; number: string; expiry: string; ccv: string; cpf: string; phone: string };

export const EMPTY_CARD: CardState = { holder_name: '', number: '', expiry: '', ccv: '', cpf: '', phone: '' };

const digits = (v: string) => v.replace(/\D/g, '');

function cardMask(v: string) {
  return digits(v).slice(0, 19).replace(/(\d{4})(?=\d)/g, '$1 ');
}

function expiryMask(v: string) {
  const d = digits(v).slice(0, 4);
  return d.length > 2 ? `${d.slice(0, 2)}/${d.slice(2)}` : d;
}

/** Preenchido o suficiente para mandar (o servidor e o Asaas validam de verdade). */
export function cardComplete(c: CardState, needsPhone: boolean) {
  return digits(c.number).length >= 13 && c.holder_name.trim().length >= 3 && digits(c.expiry).length === 4
    && digits(c.ccv).length >= 3 && (!needsPhone || digits(c.phone).length >= 10);
}

/** Corpo que a API espera: `card` e `holder` (titular). */
export function cardPayload(c: CardState) {
  const [month, year] = expiryMask(c.expiry).split('/');
  const holder: Record<string, string> = { name: c.holder_name };
  if (digits(c.cpf)) holder.cpf_cnpj = c.cpf;
  if (digits(c.phone)) holder.phone = c.phone;
  return {
    card: { holder_name: c.holder_name, number: c.number, expiry_month: month || '', expiry_year: year || '', ccv: c.ccv },
    holder,
  };
}

export function CardFields({ value, onChange, note }: { value: CardState; onChange: (c: CardState) => void; note?: string }) {
  const { user } = useAuth();
  const needsPhone = !digits(user?.phone || '');
  const set = (k: keyof CardState, v: string) => onChange({ ...value, [k]: v });
  return (
    <div className="stack card-fields" style={{ ['--stack' as string]: '0.85rem' }}>
      <Field label="Número do cartão">
        <input value={cardMask(value.number)} onChange={(e) => set('number', e.target.value)} inputMode="numeric"
          autoComplete="cc-number" placeholder="0000 0000 0000 0000" required />
      </Field>
      <Field label="Nome impresso no cartão">
        <input value={value.holder_name} onChange={(e) => set('holder_name', e.target.value)} autoComplete="cc-name" required />
      </Field>
      <div className="grid grid--4">
        <Field label="Validade">
          <input value={expiryMask(value.expiry)} onChange={(e) => set('expiry', e.target.value)} inputMode="numeric"
            autoComplete="cc-exp" placeholder="MM/AA" required />
        </Field>
        <Field label="Código de segurança">
          <input value={digits(value.ccv).slice(0, 4)} onChange={(e) => set('ccv', e.target.value)} inputMode="numeric"
            autoComplete="cc-csc" placeholder="CVV" required />
        </Field>
      </div>
      <Field label="CPF do titular" hint="Deixe em branco se o cartão é seu: usamos o CPF da sua conta.">
        <input value={cpfMask(value.cpf)} onChange={(e) => set('cpf', e.target.value)} inputMode="numeric" />
      </Field>
      {needsPhone && (
        <Field label="Celular do titular" hint="O banco pede um celular para aprovar o cartão.">
          <input value={value.phone} onChange={(e) => set('phone', e.target.value)} inputMode="tel" autoComplete="tel" required />
        </Field>
      )}
      <p className="small muted">
        {note || 'O cartão vai direto para o Asaas, nosso processador de pagamentos, em conexão segura. A PetVila não guarda os dados do cartão.'}
      </p>
    </div>
  );
}

export function useNeedsPhone() {
  const { user } = useAuth();
  return !digits(user?.phone || '');
}
