/**
 * Preparo das fotos no navegador antes de enviar ao importador:
 * - lê códigos de barras (EAN/UPC) da foto original, para o sistema achar o produto pelo EAN;
 * - reduz foto grande de celular para no máximo 2400 px (JPEG), para o envio ser rápido e caber no limite do servidor.
 * O leitor (zxing-wasm) só é baixado quando o importador é usado, e o arquivo .wasm vem do próprio site.
 */
import wasmUrl from 'zxing-wasm/reader/zxing_reader.wasm?url';

const MAX_SIDE = 2400;
const RESIZE_ABOVE_BYTES = 2.5 * 1024 * 1024;

let reader: Promise<typeof import('zxing-wasm/reader')> | null = null;

function loadReader() {
  reader ??= import('zxing-wasm/reader').then((mod) => {
    mod.prepareZXingModule({ overrides: { locateFile: (path: string, prefix: string) => (path.endsWith('.wasm') ? wasmUrl : prefix + path) } });
    return mod;
  });
  return reader;
}

/** Códigos de barras de produto (EAN-13, EAN-8, UPC) encontrados na foto. Falha silenciosa: devolve []. */
export async function readProductCodes(file: Blob): Promise<string[]> {
  try {
    const { readBarcodes } = await loadReader();
    const found = await readBarcodes(file, { formats: ['EAN13', 'EAN8', 'UPCA', 'UPCE'], tryHarder: true, maxNumberOfSymbols: 3 });
    return Array.from(new Set(found.filter((r) => r.isValid && r.text).map((r) => r.text.replace(/\D/g, '')).filter(Boolean)));
  } catch {
    return [];
  }
}

/** Reduz JPEG grande (ou muito grande em pixels) mantendo o nome do arquivo. PNG/WebP pequenos seguem como estão. */
export async function shrinkPhoto(file: File): Promise<File> {
  if (!/^image\/(jpeg|png|webp)$/.test(file.type)) return file;
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' });
  } catch {
    return file;
  }
  const big = Math.max(bitmap.width, bitmap.height);
  if (big <= MAX_SIDE && file.size <= RESIZE_ABOVE_BYTES) {
    bitmap.close();
    return file;
  }
  // PNG com transparência fica PNG (só reduz o tamanho); o resto vira JPEG.
  const keepPng = file.type === 'image/png' && file.size <= RESIZE_ABOVE_BYTES * 2;
  const scale = Math.min(1, MAX_SIDE / big);
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  const ctx = canvas.getContext('2d');
  if (!ctx) return file;
  if (!keepPng) {
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }
  ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const type = keepPng ? 'image/png' : 'image/jpeg';
  const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, type, 0.9));
  if (!blob || blob.size >= file.size) return file;
  const name = keepPng ? file.name : file.name.replace(/\.(png|webp|jpe?g)$/i, '') + '.jpg';
  return new File([blob], name, { type, lastModified: file.lastModified });
}
