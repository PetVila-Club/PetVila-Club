import { useCallback, useEffect, useState } from 'react';
import { api, ApiError, type ApiFn } from '../api/client';

/** `fetcher` escolhe a sessão: loja (padrão) ou painel (`adminSession.api`). */
export function useApi<T>(path: string | null, fetcher: ApiFn = api) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(Boolean(path));

  const reload = useCallback(async () => {
    if (!path) return;
    setLoading(true);
    try {
      setData(await fetcher<T>(path));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, 'Erro inesperado.'));
    } finally {
      setLoading(false);
    }
  }, [path, fetcher]);

  useEffect(() => {
    reload();
  }, [reload]);

  return { data, error, loading, reload, setData };
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  return 'Algo deu errado. Tente novamente.';
}
