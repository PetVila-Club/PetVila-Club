import { describe, expect, it } from 'vitest';
import { AUTO_FRAMING, dragFocus, isWhole } from './framing';

describe('encaixe das fotos da Vila', () => {
  it('no automático, só a foto muito alta aparece inteira', () => {
    expect(isWhole({ ...AUTO_FRAMING, width: 900, height: 1600 })).toBe(true);
    expect(isWhole({ ...AUTO_FRAMING, width: 1094, height: 1437 })).toBe(false);
    expect(isWhole({ ...AUTO_FRAMING, width: 1600, height: 1200 })).toBe(false);
    expect(isWhole({ ...AUTO_FRAMING, width: null, height: null })).toBe(false);
  });

  it('a escolha de quem enviou vale mais que o formato', () => {
    expect(isWhole({ fit: 'cover', focus_x: 50, focus_y: 3, width: 900, height: 1600 })).toBe(false);
    expect(isWhole({ fit: 'contain', focus_x: 50, focus_y: 50, width: 1000, height: 1000 })).toBe(true);
  });

  it('arrastar para baixo mostra mais do alto, sem passar da borda', () => {
    expect(dragFocus(50, 50, 200)).toBe(25);
    expect(dragFocus(50, 500, 200)).toBe(0);
    expect(dragFocus(50, -500, 200)).toBe(100);
    expect(dragFocus(50, 10, 0)).toBe(50);
  });
});
