/**
 * Computador da expedição: liga o /admin ao QZ Tray instalado nesta máquina e imprime a fila de etiquetas.
 *
 * Fica num módulo único (não num componente) para que a aba Impressora e o aviso do rodapé vejam o mesmo estado,
 * e para que a fila continue rodando enquanto a pessoa navega pelo /admin. A escolha da impressora e o "este
 * computador imprime" ficam no navegador (localStorage), porque cada computador tem as suas impressoras.
 */
import { useSyncExternalStore } from 'react';
import { adminApi } from '../api';

export type StationStatus = 'off' | 'connecting' | 'ready' | 'no_qz' | 'no_printer' | 'error';
export interface StationState {
  enabled: boolean;
  status: StationStatus;
  version: string;
  printers: string[];
  printer: string;
  error: string;
  printing: string;
  lastPrinted: { number: string; at: number } | null;
}
interface QueueJob { id: number; shipment_number: string }
interface Claimed { claimed: boolean; format?: 'pdf' | 'zpl'; data?: string; job?: QueueJob }

const KEY_ENABLED = 'pv.printer.station';
const KEY_PRINTER = 'pv.printer.name';
const POLL_MS = 10_000;
/** Etiqueta de envio 10x15 cm. */
export const LABEL_SIZE_MM = { width: 100, height: 150 };

const read = (key: string) => { try { return localStorage.getItem(key) || ''; } catch { return ''; } };
const write = (key: string, value: string) => { try { if (value) localStorage.setItem(key, value); else localStorage.removeItem(key); } catch { /* modo privado */ } };

let state: StationState = {
  enabled: read(KEY_ENABLED) === '1', status: 'off', version: '', printers: [], printer: read(KEY_PRINTER),
  error: '', printing: '', lastPrinted: null,
};
const listeners = new Set<() => void>();
const set = (patch: Partial<StationState>) => { state = { ...state, ...patch }; listeners.forEach((fn) => fn()); };

export const station = {
  get: () => state,
  subscribe(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; },
};

/** Estado do computador da expedição para os componentes React. */
export function useStation(): StationState {
  return useSyncExternalStore(station.subscribe, station.get);
}

type Qz = typeof import('qz-tray').default;
let qzPromise: Promise<Qz> | null = null;

/** Carrega a biblioteca só quando precisa (quem não imprime não baixa nada a mais). */
function loadQz(): Promise<Qz> {
  qzPromise ??= import('qz-tray').then(({ default: qz }) => {
    // Certificado da PetVila (o mesmo do override.crt) e assinatura de cada pedido pelo servidor:
    // com isso o QZ Tray imprime sem abrir a janela de "Permitir".
    qz.security.setCertificatePromise((resolve, reject) => {
      adminApi.get<{ certificate: string }>('/label-printing/certificate/').then((r) => resolve(r.certificate), reject);
    });
    qz.security.setSignatureAlgorithm('SHA512');
    qz.security.setSignaturePromise((toSign) => (resolve, reject) => {
      adminApi.post<{ signature: string }>('/label-printing/sign/', { request: toSign }).then((r) => resolve(r.signature), reject);
    });
    qz.websocket.setClosedCallbacks(() => {
      if (state.enabled || state.status === 'ready') set({ status: 'no_qz', error: 'O QZ Tray foi fechado neste computador.' });
    });
    return qz;
  });
  return qzPromise;
}

function message(err: unknown): string {
  if (err instanceof Error) return err.message;
  return typeof err === 'string' ? err : 'Erro desconhecido';
}

/** Conecta ao QZ Tray deste computador e lista as impressoras. */
export async function connect(): Promise<boolean> {
  set({ status: 'connecting', error: '' });
  try {
    const qz = await loadQz();
    if (!qz.websocket.isActive()) await qz.websocket.connect({ retries: 2, delay: 1 });
    const [version, found] = await Promise.all([qz.api.getVersion(), qz.printers.find()]);
    const printers = (Array.isArray(found) ? found : [found]).filter(Boolean);
    let printer = state.printer;
    if (printer && !printers.includes(printer)) printer = '';
    set({ version, printers, printer, status: printer ? 'ready' : 'no_printer' });
    return true;
  } catch (err) {
    const text = message(err);
    const missing = /unable to establish|connection|websocket|refused/i.test(text);
    set({ status: missing ? 'no_qz' : 'error', error: missing ? 'O QZ Tray não está aberto neste computador.' : text });
    return false;
  }
}

export function choosePrinter(printer: string) {
  write(KEY_PRINTER, printer);
  set({ printer, status: printer ? 'ready' : 'no_printer' });
  if (printer) void poll();
}

export function setEnabled(enabled: boolean) {
  write(KEY_ENABLED, enabled ? '1' : '');
  set({ enabled, status: enabled ? state.status : 'off' });
  if (enabled) void start();
}

function pixelConfig(qz: Qz) {
  return qz.configs.create(state.printer, {
    units: 'mm', size: LABEL_SIZE_MM, margins: 0, scaleContent: true, colorType: 'blackwhite', interpolation: 'nearest-neighbor',
  });
}

/** Manda um arquivo de etiqueta para a impressora escolhida. */
async function send(format: 'pdf' | 'zpl', data: string) {
  const qz = await loadQz();
  if (format === 'zpl') {
    await qz.print(qz.configs.create(state.printer), [{ type: 'raw', format: 'command', flavor: 'plain', data }]);
  } else {
    await qz.print(pixelConfig(qz), [{ type: 'pixel', format: 'pdf', flavor: 'base64', data }]);
  }
}

/** Etiqueta de teste em 10x15, sem gastar etiqueta do Melhor Envio. */
export async function printTest() {
  if (!state.printer) throw new Error('Escolha a impressora primeiro.');
  const qz = await loadQz();
  const html = `<html><body style="margin:0;font-family:Arial,sans-serif">
    <div style="width:96mm;height:146mm;border:1mm solid #000;box-sizing:border-box;padding:6mm;display:flex;flex-direction:column;justify-content:space-between">
      <div><div style="font-size:9mm;font-weight:bold">PetVila Club</div><div style="font-size:5mm">Teste de impressão · etiqueta 10x15</div></div>
      <div style="font-size:4mm">Se este quadro saiu inteiro, com a borda em volta, a impressora está pronta para as etiquetas do Melhor Envio.</div>
      <div style="height:22mm;background:repeating-linear-gradient(90deg,#000 0 1mm,#fff 1mm 2mm)"></div>
      <div style="font-size:4mm">${new Date().toLocaleString('pt-BR')} · ${state.printer.replace(/[<>&]/g, '')}</div>
    </div></body></html>`;
  await qz.print(pixelConfig(qz), [{ type: 'pixel', format: 'html', flavor: 'plain', data: html }]);
}

let polling = false;
let timer: number | undefined;

/** Busca a fila e imprime o que estiver esperando, uma etiqueta por vez. */
export async function poll() {
  if (polling || !state.enabled || state.status !== 'ready') return;
  polling = true;
  try {
    const { jobs } = await adminApi.get<{ jobs: QueueJob[] }>('/label-printing/queue/');
    for (const job of jobs) {
      if (!state.enabled || state.status !== 'ready') break;
      let claimed: Claimed;
      try {
        claimed = await adminApi.post<Claimed>(`/label-printing/jobs/${job.id}/claim/`, { printer: state.printer });
      } catch {
        continue; // o servidor já marcou a falha (ex.: arquivo não veio) e criou o alerta
      }
      if (!claimed.claimed || !claimed.format || !claimed.data) continue;
      set({ printing: job.shipment_number });
      try {
        await send(claimed.format, claimed.data);
        await adminApi.post(`/label-printing/jobs/${job.id}/done/`, {});
        set({ lastPrinted: { number: job.shipment_number, at: Date.now() } });
      } catch (err) {
        await adminApi.post(`/label-printing/jobs/${job.id}/failed/`, { error: message(err).slice(0, 400) }).catch(() => undefined);
        set({ error: `${job.shipment_number}: ${message(err)}` });
      }
    }
  } catch {
    /* sem rede ou sessão vencida: tenta de novo no próximo ciclo */
  } finally {
    polling = false;
    set({ printing: '' });
    window.dispatchEvent(new Event('pv:print-queue-changed'));
  }
}

/** Liga o computador da expedição: conecta ao QZ Tray e passa a olhar a fila a cada 10 segundos. */
export async function start() {
  if (!state.enabled) return;
  if (state.status !== 'ready') await connect();
  if (timer === undefined) {
    timer = window.setInterval(() => {
      if (!state.enabled) return;
      if (state.status === 'no_qz') void connect(); else void poll();
    }, POLL_MS);
    // Quem pede uma etiqueta neste mesmo computador não espera o próximo ciclo.
    window.addEventListener('pv:print-queue', () => { void poll(); });
  }
  void poll();
}
