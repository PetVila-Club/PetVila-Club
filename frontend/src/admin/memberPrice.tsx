import { Field, fmt, MoneyInput } from './ui';

type Prices = { price_cents: number | null; member_price_cents: number | null; member_price_auto?: boolean };

const pct = (bp: number) => (bp / 100).toLocaleString('pt-BR');

/** Preço de membro enquanto se edita: o salvo se o preço não mudou; senão, a conta do desconto sobre o preço novo. */
export function currentMemberPrice(value: Prices, saved: Prices | undefined, discountBp: number | null | undefined): number | null {
  if (discountBp === null || discountBp === undefined || !(value.member_price_auto ?? true)) return value.member_price_cents;
  if (saved && (saved.member_price_auto ?? true) && saved.price_cents === value.price_cents) return value.member_price_cents;
  return discounted(value.price_cents, discountBp);
}

const discounted = (price: number | null, bp: number) => (price && bp ? Math.floor((price * (10000 - bp)) / 10000) : null);

/**
 * Preço de membro do SKU. Com o desconto fixo ligado (discountBp), mostra o valor calculado a partir do preço público e
 * só abre o campo se a pessoa escolher definir à mão. O servidor refaz a conta ao salvar (custo e preço mínimo limitam).
 */
export function MemberPriceField({ value, saved, discountBp, disabled, onChange }: {
  value: Prices; saved?: Prices; discountBp: number | null | undefined; disabled?: boolean; onChange: (patch: Partial<Prices>) => void;
}) {
  if (discountBp === null || discountBp === undefined) {
    return <Field label="Preço de membro"><MoneyInput value={value.member_price_cents} onChange={(v) => onChange({ member_price_cents: v })} disabled={disabled} /></Field>;
  }
  const auto = value.member_price_auto ?? true;
  const full = discounted(value.price_cents, discountBp);
  const shown = currentMemberPrice(value, saved, discountBp);
  const limited = auto && full !== null && shown !== full;
  const hint = !auto ? 'Definido à mão: não acompanha o desconto fixo.'
    : limited ? `O desconto de ${pct(discountBp)}% não coube inteiro: iria abaixo do custo ou do preço mínimo.`
      : discountBp ? `Automático: ${pct(discountBp)}% abaixo do preço.` : 'Esta categoria está sem desconto de membro.';
  return (
    <div className="adm-field">
      <span className="adm-field__label">Preço de membro</span>
      {auto ? <input value={shown ? fmt.money(shown) : 'Sem desconto'} readOnly disabled aria-label="Preço de membro calculado" />
        : <MoneyInput value={value.member_price_cents} onChange={(v) => onChange({ member_price_cents: v })} disabled={disabled} aria-label="Preço de membro" />}
      <small className="adm-field__hint">{hint}</small>
      <label className="adm-check"><input type="checkbox" checked={!auto} disabled={disabled}
        onChange={(e) => onChange(e.target.checked ? { member_price_auto: false, member_price_cents: shown } : { member_price_auto: true })} /> Definir à mão</label>
    </div>
  );
}
