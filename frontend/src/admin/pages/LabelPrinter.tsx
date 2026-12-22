import { useEffect } from 'react';
import { dateTime } from '../../lib/format';
import { adminApi, useAdminApi } from '../api';
import { choosePrinter, connect, printTest, setEnabled, station, useStation, type StationState } from '../printing/station';
import { Badge, Btn, Card, EmptyState, ErrorBox, Field, Loading, PageHeader, useAction } from '../ui';

type Job = {
  id: number; shipment_id: number; shipment_number: string; kind: 'label' | 'danfe'; kind_label: string; status: string; status_label: string; source: string;
  source_label: string; attempts: number; printer: string; error: string; created_at: string; printed_at: string | null;
  carrier: string; tracking_code: string; recipient: string;
};
type Overview = {
  settings: { auto_buy_on_invoice: boolean; auto_print: boolean; auto_print_danfe: boolean; file_format: 'pdf' | 'zpl' };
  formats: { value: string; label: string }[];
  certificate: { ready: boolean; source: string; fingerprint: string; expires_at: string | null; created_at: string | null; error?: string };
  melhorenvio_connected: boolean; melhorenvio_env: string; pending: number; jobs: Job[]; can_edit: boolean;
};

const JOB_TONE: Record<string, 'ok' | 'warn' | 'danger' | 'info' | ''> = {
  pending: 'warn', printing: 'info', printed: 'ok', failed: 'danger', canceled: '',
};

const STATUS_TEXT: Record<StationState['status'], [string, 'ok' | 'warn' | 'danger' | 'info' | '']> = {
  off: ['Desligado neste computador', ''], connecting: ['Conectando ao QZ Tray…', 'info'], ready: ['Pronto para imprimir', 'ok'],
  no_qz: ['QZ Tray não encontrado', 'danger'], no_printer: ['Escolha a impressora', 'warn'], error: ['Erro no QZ Tray', 'danger'],
};

/** Expedição › Impressora: térmica pelo QZ Tray, impressão automática depois da NF-e e fila de etiquetas. */
export default function LabelPrinter() {
  const { data, error, reload } = useAdminApi<Overview>('/admin/label-printing/');
  const { busy, run } = useAction();
  const st = useStation();

  useEffect(() => {
    if (station.get().status === 'off' || station.get().status === 'no_qz') void connect();
    const refresh = () => { void reload(); };
    window.addEventListener('pv:print-queue-changed', refresh);
    const timer = window.setInterval(refresh, 15_000);
    return () => { window.removeEventListener('pv:print-queue-changed', refresh); window.clearInterval(timer); };
  }, [reload]);

  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <Loading />;
  const cfg = data.settings;
  const save = (patch: Partial<Overview['settings']>, msg: string) => run(async () => {
    await adminApi.patch('/label-printing/', patch); await reload();
  }, msg);
  const downloadCert = () => run(async () => {
    const { certificate } = await adminApi.get<{ certificate: string }>('/label-printing/certificate/');
    const url = URL.createObjectURL(new Blob([certificate], { type: 'application/x-x509-ca-cert' }));
    const a = document.createElement('a');
    a.href = url; a.download = 'override.crt'; a.click();
    URL.revokeObjectURL(url);
  }, 'override.crt baixado');
  const generateCert = (replace: boolean) => {
    if (replace && !window.confirm('Gerar um certificado novo? O override.crt atual deixa de valer e precisa ser trocado no computador da expedição.')) return;
    run(async () => { await adminApi.post('/label-printing/certificate/', { replace }); await reload(); }, 'Certificado da PetVila gerado');
  };
  const jobAct = (job: Job, verb: string, msg: string) => run(async () => {
    await adminApi.post(`/label-printing/jobs/${job.id}/${verb}/`, {});
    window.dispatchEvent(new Event('pv:print-queue'));
    await reload();
  }, msg);
  const [statusText, statusTone] = STATUS_TEXT[st.status];

  return <div className="adm-printer-page">
    <PageHeader title="Impressora de etiquetas" subtitle="A etiqueta 10x15 sai sozinha na térmica assim que a NF-e é autorizada e a etiqueta do Melhor Envio é comprada, com a DANFE simplificada em seguida." />
    <div className="adm-grid adm-grid--2">
      <Card title="Este computador" subtitle="O computador que fica ligado à impressora, com o QZ Tray instalado"
        actions={<Badge tone={st.enabled ? statusTone : ''}>{st.enabled ? statusText : 'Não imprime'}</Badge>}>
        {st.status === 'no_qz' && <div className="adm-callout adm-callout--warn">O QZ Tray não respondeu. Abra o QZ Tray (ícone perto do relógio) ou instale pelo
          site <a href="https://qz.io/download/" target="_blank" rel="noreferrer">qz.io/download</a> e clique em Tentar de novo.</div>}
        {st.error && st.status !== 'no_qz' && <div className="adm-callout adm-callout--warn">{st.error}</div>}
        {st.version && <p className="adm-muted">QZ Tray {st.version} conectado.</p>}
        <Field label="Impressora" hint="Use a térmica ligada pelo cabo USB. Se ela não aparecer, confira se o driver está instalado no computador.">
          <select value={st.printer} disabled={!st.printers.length} onChange={(e) => choosePrinter(e.target.value)}>
            <option value="">{st.printers.length ? 'Escolha…' : 'Nenhuma impressora encontrada'}</option>
            {st.printers.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </Field>
        <label className="adm-check"><input type="checkbox" checked={st.enabled} onChange={(e) => setEnabled(e.target.checked)} />
          Este computador imprime as etiquetas da fila (deixe o /admin aberto numa aba)</label>
        <div className="adm-row" style={{ marginTop: '0.75rem' }}>
          <Btn busy={st.status === 'connecting'} onClick={() => void connect()}>{st.version ? 'Atualizar impressoras' : 'Tentar de novo'}</Btn>
          <Btn disabled={!st.printer || !st.version} busy={busy} onClick={() => run(printTest, 'Teste enviado para a impressora')}>Imprimir teste</Btn>
        </div>
        {st.printing && <p>Imprimindo {st.printing}…</p>}
        {st.lastPrinted && <p className="adm-muted">Última etiqueta: {st.lastPrinted.number} às {new Date(st.lastPrinted.at).toLocaleTimeString('pt-BR')}</p>}
      </Card>

      <Card title="Automático" subtitle="Vale para toda a loja">
        {!data.melhorenvio_connected && <div className="adm-callout adm-callout--warn">Conecte o Melhor Envio em Configurações › Integrações.</div>}
        <label className="adm-check"><input type="checkbox" checked={cfg.auto_buy_on_invoice} disabled={!data.can_edit}
          onChange={(e) => save({ auto_buy_on_invoice: e.target.checked }, e.target.checked ? 'Compra automática ligada' : 'Compra automática desligada')} />
          Comprar a etiqueta sozinha quando a NF-e for autorizada</label>
        <p className="adm-muted">Usa a transportadora que o cliente escolheu no checkout e paga com o saldo da carteira do Melhor Envio. Só vale para nota real (produção) e expedição conferida.</p>
        <label className="adm-check"><input type="checkbox" checked={cfg.auto_print} disabled={!data.can_edit}
          onChange={(e) => save({ auto_print: e.target.checked }, e.target.checked ? 'Impressão automática ligada' : 'Impressão automática desligada')} />
          Mandar para a impressora assim que a etiqueta for comprada</label>
        <label className="adm-check"><input type="checkbox" checked={cfg.auto_print && cfg.auto_print_danfe} disabled={!data.can_edit || !cfg.auto_print}
          onChange={(e) => save({ auto_print_danfe: e.target.checked }, e.target.checked ? 'DANFE automática ligada' : 'DANFE automática desligada')} />
          Imprimir a DANFE simplificada logo depois da etiqueta</label>
        <p className="adm-muted">Sai em uma segunda etiqueta, para acompanhar o pacote. Só para NF-e real emitida pela Focus.</p>
        <Field label="Formato da etiqueta" hint="A DANFE é sempre PDF. PDF funciona com qualquer térmica que tenha driver. ZPL só para térmicas compatíveis com Zebra.">
          <select value={cfg.file_format} disabled={!data.can_edit} onChange={(e) => save({ file_format: e.target.value as 'pdf' | 'zpl' }, 'Formato salvo')}>
            {data.formats.map((f) => <option key={f.value} value={f.value}>{f.label}</option>)}
          </select>
        </Field>
      </Card>

      <Card title="Certificado da PetVila" subtitle="Faz o QZ Tray imprimir sem pedir confirmação"
        actions={<Badge tone={data.certificate.ready ? 'ok' : 'warn'}>{data.certificate.ready ? 'Pronto' : 'Falta gerar'}</Badge>}>
        {data.certificate.error && <div className="adm-callout adm-callout--warn">{data.certificate.error}</div>}
        {data.certificate.ready ? <>
          <p className="adm-muted">Impressão digital {data.certificate.fingerprint} · vale até {dateTime(data.certificate.expires_at)}
            {data.certificate.source === 'server' && ' · configurado no servidor'}</p>
          <ol className="adm-steps">
            <li>Baixe o <strong>override.crt</strong> abaixo.</li>
            <li>No Mac: Finder › Aplicativos › QZ Tray › botão direito › Mostrar conteúdo do pacote › Contents › Resources. No Windows: C:\Program Files\QZ Tray. Copie o arquivo para essa pasta.</li>
            <li>Feche o QZ Tray (ícone perto do relógio › Exit) e abra de novo.</li>
            <li>Na primeira impressão, marque “Remember this decision” e clique em Allow. Depois disso não pergunta mais.</li>
          </ol>
          <div className="adm-row">
            <Btn variant="primary" busy={busy} onClick={downloadCert}>Baixar override.crt</Btn>
            {data.can_edit && data.certificate.source === 'admin' && <Btn variant="ghost" busy={busy} onClick={() => generateCert(true)}>Gerar outro</Btn>}
          </div>
        </> : <>
          <p>Sem o certificado o QZ Tray abre uma janela pedindo permissão a cada etiqueta.</p>
          {data.can_edit ? <Btn variant="primary" busy={busy} onClick={() => generateCert(false)}>Gerar certificado da PetVila</Btn>
            : <p className="adm-muted">Peça para um gestor gerar.</p>}
        </>}
      </Card>
    </div>

    <Card title="Fila de impressão" subtitle={data.pending ? `${data.pending} impressão(ões) esperando a impressora` : 'Nada esperando'} flush>
      {!data.jobs.length ? <EmptyState title="Nenhuma etiqueta impressa ainda">As etiquetas aparecem aqui quando são compradas ou quando alguém clica em Imprimir na térmica.</EmptyState> :
        <div className="adm-table-wrap"><table className="adm-table"><thead><tr>
          <th>Envio</th><th>Documento</th><th>Destinatário</th><th>Transportadora</th><th>Situação</th><th>Pedida</th><th>Impressa</th><th></th>
        </tr></thead><tbody>{data.jobs.map((j) => <tr key={j.id}>
          <td><strong>{j.shipment_number}</strong>{j.tracking_code && <div className="adm-muted">{j.tracking_code}</div>}</td>
          <td>{j.kind_label}</td>
          <td>{j.recipient}</td>
          <td>{j.carrier || '—'}</td>
          <td><Badge tone={JOB_TONE[j.status]}>{j.status_label}</Badge>{j.error && <div className="adm-muted" style={{ maxWidth: '22rem' }}>{j.error}</div>}</td>
          <td>{dateTime(j.created_at)}<div className="adm-muted">{j.source_label}</div></td>
          <td>{j.printed_at ? dateTime(j.printed_at) : '—'}{j.printer && <div className="adm-muted">{j.printer}</div>}</td>
          <td><div className="adm-row">
            {(j.status === 'printed' || j.status === 'failed' || j.status === 'canceled') &&
              <Btn size="sm" busy={busy} onClick={() => jobAct(j, 'reprint', `${j.kind_label} de volta na fila`)}>Reimprimir</Btn>}
            {(j.status === 'pending' || j.status === 'failed') &&
              <Btn size="sm" variant="ghost" busy={busy} onClick={() => jobAct(j, 'cancel', 'Tirada da fila')}>Tirar da fila</Btn>}
          </div></td>
        </tr>)}</tbody></table></div>}
    </Card>
  </div>;
}
