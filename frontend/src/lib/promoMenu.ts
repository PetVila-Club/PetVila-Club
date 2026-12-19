import { useApi } from './useApi';

/** Link Promoções do menu/rodapé e cabeçalho padrão da vitrine. Vêm do /admin (Banners da store › Promoções). */
export interface PromoMenu {
  label: string;
  visibility: 'auto' | 'always' | 'off';
  title: string;
  emphasis: string;
  intro: string;
  description: string;
}

export const PROMO_MENU_DEFAULT: PromoMenu = {
  label: 'Promoções',
  visibility: 'auto',
  title: 'Promoções',
  emphasis: 'da Vila.',
  intro: 'Por tempo limitado',
  description: 'Todos os produtos com preço promocional, num lugar só. Quando a promoção acaba, o produto sai daqui.',
};

export function usePromoMenu(): PromoMenu {
  const { data } = useApi<PromoMenu>('/store/promo-menu/');
  return data ? { ...PROMO_MENU_DEFAULT, ...data } : PROMO_MENU_DEFAULT;
}
