/**
 * QR Code com a identidade da PetVila, gerado no navegador (sem serviço externo).
 * Dois formatos: só o QR (para aplicar em qualquer arte) e a placa pronta (proporção A4/A5) para imprimir.
 * Saída em SVG (vetor, para gráfica) e PNG em alta resolução.
 *
 * Os módulos ficam em marrom-escuro sobre branco: contraste alto para qualquer câmera ler. A cor da marca entra
 * na moldura, no selo do centro e na faixa da placa. Correção de erro H (30%) cobre o selo do centro.
 */
import qrcode from 'qrcode-generator';
import caoRaw from '../assets/brand/cao-petvila.svg?raw';
import logoRaw from '../assets/brand/logo-petvila.svg?raw';

export const BRAND = { patinha: '#e25d28', chamego: '#ffe1bc', terra: '#562a22', fucinho: '#301f03', white: '#ffffff' };
const FONT = "'Bricolage Grotesque', 'Arial Black', Arial, Helvetica, sans-serif";

function esc(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

/** Embute um SVG da marca (que usa currentColor) num retângulo, já com a cor fixa (gráficas não leem currentColor). */
function brandMark(raw: string, x: number, y: number, w: number, h: number, color: string): string {
  const viewBox = /viewBox="([^"]+)"/.exec(raw)?.[1] || '0 0 100 100';
  const inner = raw.slice(raw.indexOf('>') + 1, raw.lastIndexOf('</svg>')).replace(/currentColor/g, color);
  return `<svg x="${x}" y="${y}" width="${w}" height="${h}" viewBox="${viewBox}" preserveAspectRatio="xMidYMid meet">${inner}</svg>`;
}

export function qrMatrix(text: string): boolean[][] {
  const qr = qrcode(0, 'H');
  qr.addData(text, 'Byte');
  qr.make();
  const n = qr.getModuleCount();
  return Array.from({ length: n }, (_, r) => Array.from({ length: n }, (_, c) => qr.isDark(r, c)));
}

/** Desenha o QR no quadrado (x, y, size). Inclui a zona de silêncio. */
function qrGroup(text: string, x: number, y: number, size: number): string {
  const m = qrMatrix(text);
  const n = m.length;
  const quiet = 3;
  const cell = size / (n + quiet * 2);
  const ox = x + quiet * cell;
  const oy = y + quiet * cell;
  const finder = (r: number, c: number) => (r < 7 && c < 7) || (r < 7 && c >= n - 7) || (r >= n - 7 && c < 7);
  // Selo do centro: ~21% da largura, módulos por baixo são removidos (a correção H recupera).
  const badge = Math.round(n * 0.21) | 1;
  const b0 = (n - badge) / 2;
  const inBadge = (r: number, c: number) => r >= b0 - 0.5 && r < b0 + badge + 0.5 && c >= b0 - 0.5 && c < b0 + badge + 0.5;

  const parts: string[] = [];
  const d = cell * 0.92;
  const pad = (cell - d) / 2;
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      if (!m[r][c] || finder(r, c) || inBadge(r, c)) continue;
      parts.push(`<rect x="${(ox + c * cell + pad).toFixed(2)}" y="${(oy + r * cell + pad).toFixed(2)}" width="${d.toFixed(2)}" height="${d.toFixed(2)}" rx="${(d * 0.38).toFixed(2)}"/>`);
    }
  }
  const eyes = [[0, 0], [0, n - 7], [n - 7, 0]].map(([r, c]) => {
    const ex = ox + c * cell;
    const ey = oy + r * cell;
    return `<rect x="${(ex + cell / 2).toFixed(2)}" y="${(ey + cell / 2).toFixed(2)}" width="${(cell * 6).toFixed(2)}" height="${(cell * 6).toFixed(2)}" rx="${(cell * 1.8).toFixed(2)}" fill="none" stroke="${BRAND.fucinho}" stroke-width="${cell.toFixed(2)}"/>`
      + `<rect x="${(ex + cell * 2).toFixed(2)}" y="${(ey + cell * 2).toFixed(2)}" width="${(cell * 3).toFixed(2)}" height="${(cell * 3).toFixed(2)}" rx="${(cell * 0.9).toFixed(2)}" fill="${BRAND.fucinho}"/>`;
  }).join('');
  const bx = ox + b0 * cell;
  const bs = badge * cell;
  const seal = `<rect x="${bx.toFixed(2)}" y="${(oy + b0 * cell).toFixed(2)}" width="${bs.toFixed(2)}" height="${bs.toFixed(2)}" rx="${(bs * 0.28).toFixed(2)}" fill="${BRAND.patinha}"/>`
    + brandMark(caoRaw, bx + bs * 0.16, oy + b0 * cell + bs * 0.1, bs * 0.68, bs * 0.8, BRAND.chamego);
  return `<rect x="${x}" y="${y}" width="${size}" height="${size}" rx="${(size * 0.06).toFixed(2)}" fill="${BRAND.white}"/>`
    + `<g fill="${BRAND.fucinho}">${parts.join('')}</g>${eyes}${seal}`;
}

/** Só o QR, quadrado, com borda na cor da marca. */
export function qrSvg(url: string): string {
  const S = 1000;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${S}" height="${S}" viewBox="0 0 ${S} ${S}">`
    + `<rect width="${S}" height="${S}" rx="70" fill="${BRAND.patinha}"/>`
    + qrGroup(url, 36, 36, S - 72)
    + `</svg>`;
}

export interface PlaqueText {
  headline: string;
  subline: string;
  footer: string;
}

function lines(text: string, max: number): string[] {
  const out: string[] = [];
  let cur = '';
  for (const word of text.split(/\s+/).filter(Boolean)) {
    if ((cur + ' ' + word).trim().length > max && cur) {
      out.push(cur);
      cur = word;
    } else cur = (cur + ' ' + word).trim();
  }
  if (cur) out.push(cur);
  return out.slice(0, 3);
}

/** Placa pronta para imprimir (proporção A4/A5: 1 x 1,414). */
export function plaqueSvg(url: string, t: PlaqueText): string {
  const W = 1000;
  const H = 1414;
  const head = lines(t.headline, 22);
  const sub = lines(t.subline, 40);
  const headSize = 66;
  let y = 250;
  const headSvg = head.map((l) => {
    const s = `<text x="${W / 2}" y="${y}" text-anchor="middle" font-family="${FONT}" font-weight="800" font-size="${headSize}" fill="${BRAND.fucinho}">${esc(l)}</text>`;
    y += headSize * 1.1;
    return s;
  }).join('');
  y += 6;
  const subSvg = sub.map((l) => {
    const s = `<text x="${W / 2}" y="${y}" text-anchor="middle" font-family="${FONT}" font-weight="600" font-size="34" fill="${BRAND.terra}">${esc(l)}</text>`;
    y += 44;
    return s;
  }).join('');
  const qrSize = 620;
  const qrY = Math.max(y + 10, 470);
  const bandY = H - 190;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">`
    + `<rect width="${W}" height="${H}" fill="${BRAND.chamego}"/>`
    + brandMark(logoRaw, W / 2 - 230, 60, 460, 117, BRAND.fucinho)
    + headSvg + subSvg
    + `<rect x="${W / 2 - qrSize / 2 - 18}" y="${qrY - 18}" width="${qrSize + 36}" height="${qrSize + 36}" rx="56" fill="${BRAND.patinha}"/>`
    + qrGroup(url, W / 2 - qrSize / 2, qrY, qrSize)
    + `<rect y="${bandY}" width="${W}" height="${H - bandY}" fill="${BRAND.patinha}"/>`
    + `<text x="${W / 2}" y="${bandY + 82}" text-anchor="middle" font-family="${FONT}" font-weight="800" font-size="46" fill="${BRAND.chamego}">${esc(t.footer)}</text>`
    + `<text x="${W / 2}" y="${bandY + 135}" text-anchor="middle" font-family="${FONT}" font-weight="600" font-size="28" fill="${BRAND.fucinho}">${esc(url.replace(/^https?:\/\//, ''))}</text>`
    + `</svg>`;
}

export function downloadBlob(blob: Blob, name: string) {
  const href = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = href;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(href), 1500);
}

export function downloadSvg(svg: string, name: string) {
  downloadBlob(new Blob([svg], { type: 'image/svg+xml' }), name);
}

/** Rasteriza o SVG em PNG com a largura pedida (ex.: 3000 px para o QR, 2480 px = A4 a 300 dpi na placa). */
export async function svgToPng(svg: string, width: number): Promise<Blob> {
  const vb = /viewBox="0 0 ([\d.]+) ([\d.]+)"/.exec(svg);
  const ratio = vb ? Number(vb[2]) / Number(vb[1]) : 1;
  const img = new Image();
  const src = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }));
  try {
    await new Promise<void>((resolve, reject) => {
      img.onload = () => resolve();
      img.onerror = () => reject(new Error('Não foi possível gerar a imagem.'));
      img.src = src;
    });
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = Math.round(width * ratio);
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Navegador sem suporte a canvas.');
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    return await new Promise<Blob>((resolve, reject) => canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('Falha ao gerar PNG.'))), 'image/png'));
  } finally {
    URL.revokeObjectURL(src);
  }
}
