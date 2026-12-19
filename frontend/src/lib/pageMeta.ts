import { useEffect } from 'react';
import { isSiteHost } from './hosts';

/** Título e canonical por página (SPA). O canonical só sai no domínio principal, para não apontar para a landing antiga. */
const TITLES: [RegExp, string][] = [
  [/^\/$/, 'PetVila: cuidado que faz parte da rotina'],
  [/^\/club/, 'Club PetVila: boxes com curadoria para o seu cão'],
  [/^\/store/, 'PetVila Store: produtos selecionados para cães'],
  [/^\/loja/, 'Loja PetVila'],
  [/^\/sobre/, 'Sobre a PetVila'],
  [/^\/promocoes/, 'Promoções PetVila'],
  [/^\/ajuda/, 'Ajuda e atendimento · PetVila'],
];
const CANONICAL = 'https://petvilaclub.com.br';

export function usePageMeta(pathname: string) {
  useEffect(() => {
    const match = TITLES.find(([re]) => re.test(pathname));
    if (match) document.title = match[1];
    else document.title = 'PetVila Club';
    if (!isSiteHost()) return;
    let link = document.querySelector<HTMLLinkElement>('link[rel="canonical"]');
    if (!link) {
      link = document.createElement('link');
      link.rel = 'canonical';
      document.head.appendChild(link);
    }
    link.href = `${CANONICAL}${pathname === '/' ? '/' : pathname.replace(/\/$/, '')}`;
  }, [pathname]);
}
