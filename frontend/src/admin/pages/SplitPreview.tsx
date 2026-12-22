import { dateTime } from '../../lib/format';
import { useAdminApi } from '../api';
import { ErrorBox, fmt, Loading } from '../ui';

interface Row {
  sku_id: number; sku: string; name: string; quantity: number; reference_cents: number | null; reference_source: string; cost_cents?: number;
  cents: number | null; freight_cents: number; discount_cents: number;
}
interface Preview {
  issued: boolean;
  record: { attempt: number; created_at: string } | null;
  calculation: {
    criterion: string; criterion_label: string; price_cents: number; freight_cents: number; total_cents: number;
    payment: { label: string }; lines: Row[]; missing: string[];
  } | null;
  other: { criterion: string; criterion_label: string; missing: string[]; cents: (number | null)[] } | null;
}

/** Prévia do rateio do box antes de emitir a NF-e; depois da emissão, o cálculo que foi usado. */
export function SplitPreview({ docId }: { docId: number }) {
  const { data, error, reload } = useAdminApi<Preview>(`/admin/fiscal/${docId}/rateio/`);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const c = data.calculation;
  if (!c) return <p className="adm-muted">Esta nota foi emitida antes do registro do cálculo ou lançada à mão. O valor de cada item está no XML.</p>;
  const byRef = c.criterion === 'reference';
  const showCost = c.lines.some((l) => l.cost_cents !== undefined);
  const refTotal = c.lines.every((l) => l.reference_cents) ? c.lines.reduce((s, l) => s + l.reference_cents! * l.quantity, 0) : null;
  const costTotal = c.lines.reduce((s, l) => s + (l.cost_cents ?? 0) * l.quantity, 0);
  const other = data.other;
  return (
    <div className="adm-grid">
      <p style={{ margin: 0 }}><strong>{c.criterion_label}</strong>
        <span className="adm-muted"> · {data.issued ? 'cálculo usado nesta nota' : data.record ? `valores da tentativa ${data.record.attempt}, de ${dateTime(data.record.created_at)}: a nova tentativa repete` : 'prévia, nada foi enviado'}</span></p>
      {c.missing.length > 0 && <div className="adm-callout adm-callout--warn">Sem preço de referência: {c.missing.join(', ')}. O gestor cadastra o valor aprovado pela contadora em <a href="/admin/configuracoes?aba=fiscal">Configurações › Fiscal</a>. Até lá a nota não sai.</div>}
      <div className="adm-table-wrap"><table className="adm-table">
        <thead><tr><th>Produto</th><th className="r">Qtd.</th><th className="r">Referência</th>{showCost && <th className="r">Custo</th>}<th className="r">Na nota</th>{other && <th className="r">{other.criterion === 'cost' ? 'Se fosse por custo' : 'Se fosse por referência'}</th>}</tr></thead>
        <tbody>{c.lines.map((l, i) => <tr key={`${l.sku_id}-${i}`}>
          <td className="adm-cell-title">{l.name}<div className="adm-cell-sub">{l.sku}{l.reference_source === 'fiscal' && ' · referência fiscal'}</div></td>
          <td className="r">{l.quantity}</td>
          <td className="r">{l.reference_cents ? fmt.money(l.reference_cents * l.quantity) : 'sem referência'}{l.reference_cents && l.quantity > 1 ? <div className="adm-cell-sub">{fmt.money(l.reference_cents)} cada</div> : null}</td>
          {showCost && <td className="r">{fmt.money((l.cost_cents ?? 0) * l.quantity)}</td>}
          <td className="r"><strong>{fmt.money(l.cents)}</strong></td>
          {other && <td className="r adm-muted">{fmt.money(other.cents[i])}</td>}
        </tr>)}</tbody>
        <tfoot><tr><th>Total dos produtos</th><th /><th className="r">{fmt.money(refTotal)}</th>{showCost && <th className="r">{fmt.money(costTotal)}</th>}
          <th className="r">{fmt.money(c.missing.length ? null : c.price_cents)}</th>{other && <th className="r">{fmt.money(other.missing.length ? null : c.price_cents)}</th>}</tr></tfoot>
      </table></div>
      <p style={{ margin: 0 }}>Mensalidade cobrada no ciclo: <strong>{fmt.money(c.price_cents)}</strong> · Frete cobrado: {c.freight_cents ? fmt.money(c.freight_cents) : 'grátis'} · Total da nota: <strong>{fmt.money(c.total_cents)}</strong> · Pagamento: {c.payment.label}</p>
      {byRef && <p className="adm-muted" style={{ margin: 0 }}>A referência é o preço público da loja guardado no fechamento do kit. Mudança de preço depois disso não altera esta nota.</p>}
    </div>
  );
}
