const defaults = new Set(['alimentos', 'higiene-e-cuidado', 'mordedores', 'brinquedos', 'acessorios']);

export function CategoryArt({ slug, icon }: { slug: string; icon?: string | null }) {
  const fallback = '/atalhos/' + (defaults.has(slug) ? slug : 'brinquedos') + '.svg';
  return <img src={icon || fallback} alt="" draggable={false} onError={(event) => {
    if (event.currentTarget.getAttribute('src') !== fallback) event.currentTarget.src = fallback;
  }} />;
}
