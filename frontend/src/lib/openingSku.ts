/** Variante com que a página do produto abre: a do link (`?sku=`, usado no catálogo de anúncios) ou a primeira à venda. */
export function openingSku<T extends { id: number; sellable: boolean }>(skus: T[], wanted: number | null): T | undefined {
  return skus.find((s) => s.id === wanted) ?? skus.find((s) => s.sellable) ?? skus[0];
}
