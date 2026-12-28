/** Encaixe da foto na moldura do carrossel. O arquivo fica inteiro; muda só a parte que aparece. */
export interface Framing { fit: 'auto' | 'cover' | 'contain'; focus_x: number; focus_y: number }

export const AUTO_FRAMING: Framing = { fit: 'auto', focus_x: 50, focus_y: 50 };
/** Largura ÷ altura da área da foto na polaroid. */
export const FRAME_RATIO = 0.88;
/** Mais alta que isto (tela de celular é 0,56), a moldura cortaria mais de 1/4 da foto. */
export const TALL_RATIO = 0.66;

export interface FramedMedia extends Framing { width?: number | null; height?: number | null }

/** A foto aparece inteira, com o fundo desfocado? No automático, só as muito altas. */
export function isWhole(m: FramedMedia): boolean {
  if (m.fit !== 'auto') return m.fit === 'contain';
  return Boolean(m.width && m.height && m.width / m.height < TALL_RATIO);
}

/** Novo foco (0 a 100) depois de arrastar `delta` px uma foto que sobra `overflow` px para fora da moldura. */
export function dragFocus(focus: number, delta: number, overflow: number): number {
  if (overflow <= 0) return focus;
  return Math.min(100, Math.max(0, focus - (delta / overflow) * 100));
}

/** Campos do envio em formulário. */
export function framingFields(f: Framing): Record<string, string> {
  return { fit: f.fit, focus_x: String(f.focus_x), focus_y: String(f.focus_y) };
}
