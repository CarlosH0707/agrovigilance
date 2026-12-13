"""Notifier: envia os alertas de core.alerts (ADR-0037, ADR-0028).

Acorda pelo NOTIFY que o worker manda no commit do alerta e varre a tabela a cada SWEEP_SECONDS
(cobre aviso perdido, falha de envio e horário de silêncio). Precisa de conexão de sessão (LISTEN).

Uso: uv run --env-file .env python -m agrovigilance.entrypoints.notifier
"""

import logging
import signal
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

import psycopg

from agrovigilance.application.send_alerts import Channel, PassResult, send_pending
from agrovigilance.infrastructure.channels.console import ConsoleChannel
from agrovigilance.infrastructure.channels.factory import ChannelConfigError, channel_from_env
from agrovigilance.infrastructure.channels.whatsapp import WhatsAppChannel
from agrovigilance.infrastructure.database.connection import conninfo_from_env
from agrovigilance.infrastructure.database.core.alert_deliveries.repository import (
    AlertDeliveryRepository,
)
from agrovigilance.infrastructure.database.core.alerts.repository import AlertRepository
from agrovigilance.infrastructure.database.core.producer_contacts.repository import (
    ProducerContactRepository,
)

log = logging.getLogger(__name__)

CHANNEL = "core_alerts"
SWEEP_SECONDS = 300
POLL_SECONDS = 1.0  # fatia da espera: é o que limita o tempo para notar o SIGTERM


def build_channel() -> ConsoleChannel | WhatsAppChannel:
    """O canal do ambiente; configuração inválida encerra o processo com mensagem clara (CA3)."""
    try:
        return channel_from_env()
    except ChannelConfigError as err:
        sys.exit(f"configuração inválida: {err}")


def run_pass(conninfo: str, channel: Channel) -> PassResult:
    """Uma passada de envio, em conexão própria (também usada por `agv alerts send`)."""
    with psycopg.connect(conninfo, autocommit=True) as conn:
        result = send_pending(
            AlertRepository(conn),
            ProducerContactRepository(conn),
            AlertDeliveryRepository(conn),
            channel,
            datetime.now(UTC),
        )
    log.info(
        "passada: enviados=%d segurados=%d pulados=%d",
        result.sent,
        result.quiet + result.no_contact + result.failed,
        sum(result.skipped.values()),
    )
    return result


def serve(
    connect: Callable[[], psycopg.Connection],
    sweep: Callable[[], object],
    stop: threading.Event,
    sweep_seconds: float = SWEEP_SECONDS,
    retry_seconds: float = 5,
) -> None:
    """LISTEN, uma passada, e depois uma passada a cada aviso ou `sweep_seconds` sem aviso."""
    while not stop.is_set():
        try:
            with connect() as conn:
                conn.execute(f"LISTEN {CHANNEL}")
                sweep()
                deadline = time.monotonic() + sweep_seconds
                while not stop.is_set():
                    remaining = deadline - time.monotonic()
                    # O payload é ignorado: a passada varre tudo. Um aviso basta para acordar.
                    woke = remaining > 0 and any(
                        True
                        for _ in conn.notifies(timeout=min(remaining, POLL_SECONDS), stop_after=1)
                    )
                    if woke or remaining <= 0:
                        sweep()
                        deadline = time.monotonic() + sweep_seconds
        except Exception:
            # Banco fora ou passada com bug: loga, espera e reconecta (faz uma passada ao voltar).
            log.exception("notifier falhou; reconectando")
            stop.wait(retry_seconds)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())  # a espera é fatiada em POLL_SECONDS
    channel = build_channel()  # antes de qualquer passada
    conninfo = conninfo_from_env()
    log.info("notifier ouvindo %s", CHANNEL)
    serve(
        lambda: psycopg.connect(conninfo, autocommit=True),
        lambda: run_pass(conninfo, channel),
        stop,
    )
    log.info("notifier encerrado")


if __name__ == "__main__":
    main()
