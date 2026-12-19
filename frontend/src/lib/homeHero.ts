/** Topo da home do site quando não há banner da aba Home no ar. Editado no /admin (Banners › Home). */
export interface HomeHero {
  label: string;
  title: string;
  emphasis: string;
  text: string;
  cta_label: string;
  cta_url: string;
  secondary_label: string;
  secondary_url: string;
}

export const HOME_HERO_DEFAULT: HomeHero = {
  label: 'PetVila',
  title: 'Cuidado que faz parte',
  emphasis: 'da rotina.',
  text: 'A PetVila é uma marca de cuidados para cães. No Club, um box com curadoria chega todo mês para o seu cão. Na Store, você escolhe produtos avulsos selecionados com o mesmo olhar.',
  cta_label: 'Conheça o Club',
  cta_url: '/club',
  secondary_label: 'Explore a Store',
  secondary_url: '/store',
};
