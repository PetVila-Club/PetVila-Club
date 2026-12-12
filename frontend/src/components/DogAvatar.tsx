import { useRef, useState } from 'react';
import { api } from '../api/client';
import type { Dog } from '../api/types';
import { errorMessage } from '../lib/useApi';

/** Foto redonda do cão (ou a inicial do nome quando não há foto). */
export function DogAvatar({ name, photo, size = 64 }: { name: string; photo: string | null; size?: number }) {
  return (
    <span className="dog-avatar" style={{ width: size, height: size, fontSize: size * 0.42 }} aria-hidden={!photo}>
      {photo ? <img src={photo} alt={`Foto de ${name}`} /> : (name.trim()[0] || '?').toUpperCase()}
      <style>{`
        .dog-avatar { flex: none; display: inline-grid; place-items: center; border-radius: 50%; overflow: hidden;
          background: var(--chamego); color: var(--terra); font-family: var(--font-display, inherit); font-weight: 700;
          border: 3px solid #fff; box-shadow: 0 0 0 2px var(--terra); }
        .dog-avatar img { width: 100%; height: 100%; object-fit: cover; }
      `}</style>
    </span>
  );
}

/** Foto do cão com os botões para enviar, trocar ou tirar a foto. */
export function DogPhotoEditor({ dog, onChange }: { dog: Dog; onChange: (dog: Dog) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const send = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    setError('');
    const form = new FormData();
    form.append('photo', file);
    try {
      onChange(await api<Dog>(`/me/dogs/${dog.id}/photo/`, { method: 'POST', body: form }));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
      if (input.current) input.current.value = '';
    }
  };
  const remove = async () => {
    setBusy(true);
    try {
      onChange(await api<Dog>(`/me/dogs/${dog.id}/photo/`, { method: 'DELETE' }));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="dog-photo">
      <DogAvatar name={dog.name} photo={dog.photo} size={72} />
      <div className="dog-photo__actions">
        <input ref={input} type="file" accept="image/*" hidden onChange={(e) => send(e.target.files?.[0])} />
        <button type="button" className="btn--link small" disabled={busy} onClick={() => input.current?.click()}>
          {busy ? 'Enviando…' : dog.photo ? 'Trocar foto' : 'Pôr foto'}
        </button>
        {dog.photo && !busy && <button type="button" className="btn--link small muted" onClick={remove}>Tirar</button>}
        {error && <span className="small" style={{ color: 'var(--danger, #b3261e)' }}>{error}</span>}
      </div>
      <style>{`
        .dog-photo { display: flex; align-items: center; gap: 0.9rem; }
        .dog-photo__actions { display: flex; flex-direction: column; align-items: flex-start; gap: 0.15rem; }
      `}</style>
    </div>
  );
}
