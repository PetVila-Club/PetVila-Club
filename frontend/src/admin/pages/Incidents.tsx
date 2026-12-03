import { useState } from 'react';
import { useAdminApi } from '../api';
import { Card, EmptyState, ErrorBox, Loading, PageHeader } from '../ui';
import FulfillmentDrawer from './FulfillmentDrawer';
import { IncidentCard, type IncidentRow } from './ShipmentExtras';

export default function Incidents() {
  const [status, setStatus] = useState('open');
  const [open, setOpen] = useState<number | null>(null);
  const { data, error, loading, reload } = useAdminApi<{ incidents: IncidentRow[] }>(`/admin/incidents/?status=${status}`);
  return (
    <div>
      <PageHeader title="Ocorrências de entrega" subtitle="Atrasos, extravios, avarias e reclamações. Para registrar uma nova, abra o envio na Expedição." />
      <div className="adm-row adm-section">
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Situação">
          <option value="open">Abertas</option><option value="resolved">Resolvidas</option><option value="all">Todas</option></select>
      </div>
      <Card className="adm-section">
        {error ? <ErrorBox error={error} retry={reload} /> : !data ? <Loading /> : data.incidents.length === 0 ? <EmptyState title="Nenhuma ocorrência neste filtro" /> : (
          <div className="adm-grid" style={{ opacity: loading ? 0.6 : 1 }}>
            {data.incidents.map((i) => (
              <div key={i.id}>
                <p style={{ margin: '0 0 0.35rem' }}><button type="button" className="adm-link" onClick={() => setOpen(i.shipment.id)}>Envio {i.shipment.number}</button></p>
                <IncidentCard incident={i} codes={[]} canResend={false} canResolve onChange={reload} />
              </div>
            ))}
          </div>
        )}
      </Card>
      {open !== null && <FulfillmentDrawer kind="shipping" id={open} onClose={() => setOpen(null)} onChange={reload} />}
    </div>
  );
}
