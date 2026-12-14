import { describe, expect, it } from 'vitest';
import { plaqueSvg, qrMatrix, qrSvg } from './qrArt';

const URL = 'https://store.petvilaclub.com.br/q/feira-pet-dezembro';

describe('QR Code da campanha', () => {
  it('gera matriz quadrada com correção H', () => {
    const m = qrMatrix(URL);
    expect(m.length).toBeGreaterThanOrEqual(29);
    expect(m.every((row) => row.length === m.length)).toBe(true);
  });

  it('SVG sem currentColor (gráficas) e com o link na placa', () => {
    const qr = qrSvg(URL);
    const plaque = plaqueSvg(URL, { headline: 'Assine o Club com 20% off no primeiro box', subline: 'e ganhe 10% na loja', footer: 'Aponte a câmera' });
    expect(qr).not.toContain('currentColor');
    expect(plaque).not.toContain('currentColor');
    expect(plaque).toContain('store.petvilaclub.com.br/q/feira-pet-dezembro');
    expect(plaque).toContain('viewBox="0 0 1000 1414"');
  });
});
