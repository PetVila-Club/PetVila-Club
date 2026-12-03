import { useEffect } from 'react';

/** Mantém o andamento atualizado enquanto a tela estiver visível. */
export function useLiveRefresh(reload: () => Promise<void>) {
  useEffect(() => {
    const refresh = () => { if (document.visibilityState === 'visible') void reload(); };
    const timer = window.setInterval(refresh, 30000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [reload]);
}
