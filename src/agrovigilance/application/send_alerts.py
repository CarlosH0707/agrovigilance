"""Caso de uso do notifier: uma passada sobre os alertas pendentes (ADR-0037).

Entrega pelo menos uma vez, por contato (ADR-0038): cada sucesso é gravado na hora e a próxima passada
manda só a quem não tem entrega; `sent_at` só quando não falta ninguém.
"""

import logging
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from agrovigilance.domain.alert_delivery import Group, SkipReason, is_quiet, select
from agrovigilance.domain.alert_text import AlertMessage, render

log = logging.getLogger(__name__)


class Channel(Protocol):
    name: str  # gravado em core.alert_deliveries.channel

    def send(self, phone: str, message: AlertMessage) -> str | None:
        """Devolve o id da mensagem no provedor (None no console); levanta se não entregou."""
        ...


class Deliveries(Protocol):
    def delivered(self, alert_id: Any) -> set[str]: ...

    def record(
        self, alert_id: Any, phone: str, channel: str, provider_id: str | None, now: datetime
    ) -> None: ...


class PendingAlerts(Protocol):
    def claim(self) -> AbstractContextManager[list[Group]]:
        """Trava cada agendamento pendente (outro notifier o pula) até sair do `with`.

        Envio e marcação ficam dentro; cada marcação é confirmada na hora, então uma falha no
        agendamento N não desfaz o que os anteriores já marcaram.
        """
        ...

    def mark_sent(self, alert_id: Any, now: datetime) -> None: ...

    def mark_skipped(self, alert_id: Any, reason: SkipReason, now: datetime) -> None: ...


class Contacts(Protocol):
    def phones(self, tenant_id: str) -> list[str]: ...


@dataclass
class PassResult:
    sent: int = 0
    quiet: int = 0
    no_contact: int = 0
    failed: int = 0
    skipped: dict[SkipReason, int] = field(default_factory=dict)


def send_pending(
    pending: PendingAlerts,
    contacts: Contacts,
    deliveries: Deliveries,
    channel: Channel,
    now: datetime,
) -> PassResult:
    result = PassResult()
    with pending.claim() as groups:
        for group in groups:
            if is_quiet(now, group.pending[0].timezone):
                result.quiet += len(group.pending)  # continuam pendentes
                continue
            selection = select(group.pending, group.last_sent_level, now, group.schedule_open)
            for alert, reason in selection.skip:
                pending.mark_skipped(alert.id, reason, now)
                result.skipped[reason] = result.skipped.get(reason, 0) + 1
            alert = selection.send
            if alert is None:
                continue
            phones = contacts.phones(alert.tenant_id)
            if not phones:
                log.warning(
                    "alerta sem contato: tenant=%s talhão=%s", alert.tenant_id, alert.field_id
                )
                result.no_contact += 1
                continue
            try:
                message = render(alert)
            except Exception:
                log.exception(
                    "falha ao montar o alerta %s; tenta de novo na próxima passada", alert.id
                )
                result.failed += 1
                continue
            delivered = deliveries.delivered(alert.id)
            failed = False
            for phone in phones:
                if phone in delivered:
                    continue
                try:
                    provider_id = channel.send(phone, message)
                except Exception:
                    log.exception(
                        "falha ao enviar o alerta %s a um contato; tenta de novo na próxima passada",
                        alert.id,
                    )
                    failed = True
                    continue
                deliveries.record(alert.id, phone, channel.name, provider_id, now)
            if failed:
                result.failed += 1
                continue
            pending.mark_sent(alert.id, now)
            result.sent += 1
    return result
