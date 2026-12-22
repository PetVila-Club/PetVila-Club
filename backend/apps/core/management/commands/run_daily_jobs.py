"""Rotina diária: concilia cobranças abertas e estornos com o Asaas, expira pedidos não pagos, aplica cancelamentos agendados e gera sugestões de curadoria."""

import time

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Executa as rotinas operacionais diárias (use --loop para rodar como serviço)."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Repete a cada --interval segundos")
        parser.add_argument("--interval", type=int, default=3600)

    def handle(self, *args, **options):
        while True:
            self.run_once()
            if not options["loop"]:
                break
            time.sleep(options["interval"])

    def run_once(self):
        from apps.curation.services import generate_pending_kits
        from apps.orders.services import expire_unpaid_orders
        from apps.subscriptions.box_change import apply_due_changes
        from apps.subscriptions.services import apply_scheduled_cancellations, renew_commitments

        from apps.payments.services import reconcile_open_payments, reconcile_refunds

        reconciled = reconcile_open_payments()
        refunds = reconcile_refunds()
        from apps.subscriptions.pix_auto import sync_open_authorizations

        pix_auto = sync_open_authorizations()
        from apps.subscriptions.admission import release_expired

        slots = release_expired()  # depois da conciliação: pagamento que entrou já confirmou a vaga
        expired = expire_unpaid_orders()
        canceled = apply_scheduled_cancellations()
        renewed = renew_commitments()
        changes = apply_due_changes()
        kits = generate_pending_kits()
        from apps.notifications.services import send_pending

        mails = send_pending()
        labels = self.melhorenvio()
        from apps.fiscal.services import sync_processing

        nfe = sync_processing()
        from apps.community.services import retry_stuck

        videos = retry_stuck()
        from apps.backoffice.box_advantage import record_snapshots

        try:
            advantage = record_snapshots()
        except Exception:  # noqa: BLE001 — o retrato da vantagem é só histórico; não para a rotina
            advantage = 0
        try:
            from apps.visits.services import purge_old

            purge_old()
        except Exception as exc:  # noqa: BLE001 — a medição do site nunca para a rotina
            self.stderr.write(f"visitas antigas não removidas: {exc}")
        self.stdout.write(
            f"cobranças conciliadas={reconciled['checked']} pagas={reconciled['paid']} falhas={reconciled['failed']} "
            f"estornos do Asaas registrados={refunds['refunds']} (de {refunds['checked']} pagas conferidas) "
            f"Pix Automático conferidos={pix_auto['checked']} alterados={pix_auto['changed']} "
            f"pedidos expirados={expired} cancelamentos aplicados={canceled} fidelidades renovadas={renewed} "
            f"trocas de box aplicadas={changes['applied']} pendentes no provedor={changes['pending']} "
            f"sugestões geradas={kits['created']} falhas={len(kits['failed'])} "
            f"e-mails reenviados={mails['sent']} com falha={mails['failed']} "
            f"etiquetas consultadas={labels['checked']} com falha={labels['failed']} "
            f"NF-e consultadas={nfe['checked']} com falha={nfe['failed']} "
            f"vídeos da comunidade reprocessados={videos} "
            f"retratos da vantagem dos boxes={advantage} "
            f"vagas do Club liberadas={slots['released']} mantidas sem resposta do Asaas={slots['kept']}"
        )

    def melhorenvio(self) -> dict:
        """Renova o token do Melhor Envio antes de vencer e consulta etiquetas em aberto (webhook perdido)."""
        from apps.logistics import labels
        from apps.logistics import melhorenvio as me

        try:
            me.refresh_if_needed()
        except me.MelhorEnvioError as exc:
            from apps.core.models import OperationalAlert
            from apps.core.services import raise_alert

            raise_alert(OperationalAlert.Kind.INTEGRATION, "Token do Melhor Envio não renovou",
                        detail=f"{exc.message} Conecte a conta de novo em Configurações › Integrações.",
                        dedupe_key="me-refresh-failed")
        return labels.sync_open_labels()
