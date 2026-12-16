/**
 * Deixa uma promessa terminar depois da resposta (o servidor Node fica de pé).
 * Erro nunca derruba o processo: só vai para o log.
 */
export function runInBackground(work: Promise<unknown>, label: string): void {
  work.catch((err) => {
    console.error(`[${label}] erro em segundo plano`, err instanceof Error ? err.message : err);
  });
}
