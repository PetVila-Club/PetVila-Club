import { useEffect, useState } from 'react';
import { adminApi, type BoxStock, useAdminApi } from '../api';
import { Badge, Btn, Drawer, ErrorBox, fmt, Kpi, Loading, useAction } from '../ui';

const BASIS: Record<string, string> = {
  chosen: 'custo dos escolhidos',
  stock: 'média do estoque',
  catalog: 'sem estoque: média do cadastro',
  none: 'sem produto',
};

/** Montar o box com o estoque: para cada vaga, os produtos da loja que podem entrar, com saldo e custo. */
export default function BoxStockDrawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const { data, error, reload } = useAdminApi<BoxStock>(`/admin/composition-stock/${id}/`);
  const [result, setResult] = useState<BoxStock | null>(null);
  const [pick, setPick] = useState<Record<number, number[]>>({});
  const [onlyStock, setOnlyStock] = useState(true);
  const { busy, run } = useAction();
  const view = result ?? data;
  useEffect(() => { if (view) setPick(Object.fromEntries(view.lines.map((l) => [l.line_id, l.chosen]))); }, [view]);

  const dirty = !!view && view.lines.some((l) => [...(pick[l.line_id] ?? [])].sort().join() !== [...l.chosen].sort().join());
  const toggle = (line: number, sku: number) => setPick((p) => {
    const cur = p[line] ?? [];
    return { ...p, [line]: cur.includes(sku) ? cur.filter((x) => x !== sku) : [...cur, sku] };
  });
  const save = () => run(async () => {
    const res = await adminApi.put<BoxStock>(`/composition-stock/${id}/`, { choices: pick });
    setResult(res);
    onChange();
  }, 'Produtos do box salvos');

  const over = view?.max_cost_cents && view.estimated_cost_cents ? view.estimated_cost_cents > view.max_cost_cents : false;
  return (
    <Drawer open wide title={view ? `${view.plan} · montar com o estoque` : 'Montar com o estoque'} onClose={onClose}
      footer={view?.can_edit ? <Btn variant="primary" busy={busy} disabled={!dirty} onClick={save}>Salvar produtos do box</Btn> : undefined}>
      {error ? <ErrorBox error={error} retry={reload} /> : !view ? <Loading /> : (
        <div className="adm-grid">
          <p className="adm-note" style={{ margin: 0 }}>
            Todo item do box sai do estoque da loja. Marque, em cada vaga, os produtos que entram no box deste mês. A curadoria usa
            primeiro os marcados, se servirem para o cão e houver saldo; sem marcação, vale qualquer produto da vaga com estoque.
            O estoque é reservado quando o kit fecha e baixa na expedição.
          </p>
          <div className="adm-grid adm-grid--3">
            <Kpi label="Boxes possíveis com o estoque" value={fmt.num(view.boxes_possible)}
              hint={view.bottleneck ? `Vaga que limita: ${view.bottleneck}` : undefined} tone={view.boxes_possible ? undefined : 'danger'} />
            <Kpi label="Custo estimado do box" value={fmt.money(view.estimated_cost_cents)}
              hint={view.max_cost_cents ? `Teto ${fmt.money(view.max_cost_cents)}` : undefined} tone={over ? 'danger' : undefined} />
            <Kpi label="Base do custo" value={view.from_stock ? 'Estoque' : 'Incompleta'}
              hint={view.from_stock ? 'Vai para o Preço dos boxes' : 'Há vaga sem produto em estoque'} tone={view.from_stock ? undefined : 'warn'} />
          </div>
          {over && <div className="adm-callout adm-callout--warn">O custo estimado passa do teto do box. Escolha produtos mais baratos ou revise o teto.</div>}
          {view.lines_without_product.map((l) => <div key={l} className="adm-callout adm-callout--danger">{l}: nenhum produto cadastrado nas categorias da vaga.</div>)}
          <label className="adm-check"><input type="checkbox" checked={onlyStock} onChange={(e) => setOnlyStock(e.target.checked)} /> Mostrar só produtos com estoque</label>

          {view.lines.map((line) => {
            const chosen = pick[line.line_id] ?? [];
            const rows = line.products.filter((p) => !onlyStock || p.available > 0 || chosen.includes(p.sku_id));
            return (
              <div key={line.line_id} className="adm-sub-card">
                <div className="adm-row" style={{ justifyContent: 'space-between', flexWrap: 'wrap' }}>
                  <div>
                    <strong>{line.quantity} × {line.label}</strong>
                    <div className="adm-cell-sub">{line.categories.join(' ou ')} · {line.in_stock} produto{line.in_stock === 1 ? '' : 's'} com estoque</div>
                  </div>
                  <div className="adm-row">
                    <Badge tone={line.boxes_possible ? 'ok' : 'danger'}>{fmt.num(line.boxes_possible)} boxes</Badge>
                    <Badge tone={line.cost_basis === 'chosen' ? 'info' : line.cost_basis === 'stock' ? '' : 'warn'}>
                      {fmt.money(line.cost_cents)} · {BASIS[line.cost_basis]}</Badge>
                  </div>
                </div>
                {line.chosen_out_of_stock.length > 0 && (
                  <div className="adm-callout adm-callout--warn" style={{ marginTop: '0.5rem' }}>Sem estoque: {line.chosen_out_of_stock.join(', ')}. A curadoria usa outro produto da vaga.</div>
                )}
                <div className="adm-table-wrap" style={{ marginTop: '0.5rem' }}>
                  <table className="adm-table">
                    <thead><tr><th style={{ width: 36 }}></th><th>Produto</th><th className="r">Disponível</th><th className="r">Reservado</th><th className="r">Custo</th><th className="r">Preço</th></tr></thead>
                    <tbody>
                      {rows.length === 0 && <tr><td colSpan={6} className="adm-cell-sub">Nenhum produto com estoque nesta vaga. Dê entrada em Produtos e estoque.</td></tr>}
                      {rows.map((p) => (
                        <tr key={p.sku_id}>
                          <td><input type="checkbox" aria-label={`Usar ${p.name}`} disabled={!view.can_edit} checked={chosen.includes(p.sku_id)} onChange={() => toggle(line.line_id, p.sku_id)} /></td>
                          <td>{p.name}<div className="adm-cell-sub">{p.code} · {p.category}{!p.profile_ready && <> · <Badge tone="warn">cadastro de porte incompleto</Badge></>}</div></td>
                          <td className="r">{p.available > 0 ? fmt.num(p.available) : <Badge tone="danger">0</Badge>}</td>
                          <td className="r adm-cell-sub">{fmt.num(p.reserved)}</td>
                          <td className="r">{fmt.money(p.cost_cents)}</td>
                          <td className="r adm-cell-sub">{fmt.money(p.price_cents)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Drawer>
  );
}
