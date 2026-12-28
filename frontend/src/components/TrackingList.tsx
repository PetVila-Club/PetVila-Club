import type { Tracking } from '../api/types';

/** Envio em mais de um volume: um rastreio para cada. */
export function TrackingList({ trackings }: { trackings: Tracking[] }) {
  return <div className="small"><p>Seu pedido vai em {trackings.length} volumes:</p>
    <ul>{trackings.map((t) => <li key={t.volume}>Volume {t.volume}: {t.tracking_url
      ? <a href={t.tracking_url} target="_blank" rel="noreferrer">{t.tracking_code}</a> : t.tracking_code}{t.carrier && ` (${t.carrier})`}{t.delivered && ' · entregue'}</li>)}</ul></div>;
}
