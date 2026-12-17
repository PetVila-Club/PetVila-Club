import './shortcut-icons.css';
import { useEffect, useRef, useState } from 'react';
import type { Department } from '../../api/types';
import { CategoryArt } from '../../components/CategoryArt';
import { adminApi, useAdminApi } from '../api';
import { Btn, Card, ErrorBox, Loading, PageHeader, useAction, useAdmin } from '../ui';

function IconCard({ department, onChange }: { department: Department; onChange: (next: Department) => void }) {
  const { me, toast } = useAdmin();
  const { busy, run } = useAction();
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState<{ file: File; url: string } | null>(null);
  useEffect(() => () => { if (draft) URL.revokeObjectURL(draft.url); }, [draft]);
  const path = '/home-banners/icons/' + encodeURIComponent(department.slug) + '/';
  const save = () => run(async () => {
    if (!draft) return;
    const form = new FormData();
    form.append('image', draft.file);
    onChange(await adminApi.post<Department>(path, form));
    setDraft(null);
  }, 'Ícone publicado na loja');
  const reset = () => {
    if (window.confirm('Restaurar o ícone padrão de ' + department.name + '?')) {
      run(async () => onChange(await adminApi.del<Department>(path)), 'Ícone padrão restaurado');
    }
  };
  return <Card title={department.name} subtitle={draft ? 'Prévia · ainda não publicado' : department.shortcut_icon ? 'Personalizado' : 'Padrão PetVila'}>
    <div className="adm-shortcut-preview"><CategoryArt slug={department.slug} icon={draft?.url || department.shortcut_icon} /></div>
    {me.can.marketing_edit && <div className="adm-row" style={{ flexWrap: 'wrap', gap: '0.5rem' }}>
      <input hidden type="file" ref={input} accept="image/png,image/webp,image/jpeg" onChange={event => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (!file) return;
        if (file.size > 2 * 1024 * 1024 || !['image/png','image/webp','image/jpeg'].includes(file.type)) {
          toast('Escolha um PNG, WebP ou JPG de até 2 MB.', 'error');
          return;
        }
        setDraft({ file, url: URL.createObjectURL(file) });
      }} />
      {draft ? <>
        <Btn variant="primary" busy={busy} onClick={save}>Publicar ícone</Btn>
        <Btn disabled={busy} onClick={() => setDraft(null)}>Cancelar</Btn>
      </> : <>
        <Btn disabled={busy} onClick={() => input.current?.click()}>Trocar ícone</Btn>
        {department.shortcut_icon && <Btn busy={busy} onClick={reset}>Restaurar padrão</Btn>}
      </>}
    </div>}
  </Card>;
}

export default function ShortcutIcons() {
  const list = useAdminApi<Department[]>('/catalog/departments/');
  return <div>
    <PageHeader title="Ícones dos atalhos" subtitle="Aparecem na página inicial e no cabeçalho do departamento quando não há banner. Use PNG, WebP ou JPG de até 2 MB. Recomendamos PNG transparente de 512 × 512 px." />
    {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading /> :
      <div className="adm-shortcuts">{list.data.map(d => <IconCard key={d.slug} department={d}
        onChange={next => list.setData(rows => rows?.map(row => row.slug === next.slug ? next : row) ?? null)} />)}</div>}
  </div>;
}
