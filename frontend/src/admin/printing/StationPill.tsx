import { useEffect } from 'react';
import { Link } from 'react-router-dom';
import { start, station, useStation } from './station';

/**
 * Liga a fila de impressão quando este computador é o da expedição e mostra, no canto da tela, se a térmica
 * está pronta. Fica montado no /admin inteiro, então a etiqueta sai em qualquer tela que estiver aberta.
 */
export function StationPill() {
  const st = useStation();
  useEffect(() => { if (station.get().enabled) void start(); }, []);
  if (!st.enabled) return null;
  const tone = st.status === 'ready' ? '' : st.status === 'connecting' || st.status === 'no_printer' ? 'warn' : 'danger';
  const text = st.printing ? `Imprimindo ${st.printing}…`
    : st.status === 'ready' ? 'Impressora pronta'
      : st.status === 'connecting' ? 'Conectando à impressora…'
        : st.status === 'no_printer' ? 'Escolha a impressora'
          : 'QZ Tray desligado: etiquetas esperando';
  return <Link to="/admin/expedicao/impressora" className={`adm-station-pill ${tone ? `adm-station-pill--${tone}` : ''}`} title={st.error || st.printer}>
    <span className="adm-station-pill__dot" aria-hidden="true" />{text}
  </Link>;
}
