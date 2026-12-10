/** Ícones de traço das categorias da loja (home, cabeçalho das páginas da loja). */
export function CategoryArt({ slug }: { slug: string }) {
  const paths: Record<string, string> = {
    alimentos: 'M7 28h50l-5 23H12L7 28Zm6-8h38M22 14V7m10 7V4m10 10V7',
    'higiene-e-cuidado': 'M21 22h22v33H21V22Zm5-9h12v9H26v-9Zm6 0V7h15M27 36h10m-5-5v10',
    mordedores: 'M21 18a8 8 0 1 0-12 10c-2 8 8 13 13 7l20 12c-2 8 9 13 14 7 6-6 1-15-6-14L30 26c4-8-4-15-9-8Z',
    brinquedos: 'M32 56a24 24 0 1 0 0-48 24 24 0 0 0 0 48ZM13 17c18 2 32 16 34 32M17 51c2-18 16-32 34-34',
    acessorios: 'M17 13a9 9 0 1 1 18 0v10a9 9 0 0 1-18 0V13Zm9 19v9c0 15 27 15 27 0v-9M49 32h8v-9h-8v9',
  };
  return <svg viewBox="0 0 64 64" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[slug] || paths.brinquedos} /></svg>;
}
