"""Quem sai e quando (ADR-0037): horário de silêncio e a regra do alerta mais recente.

Regra pura. Tudo é comparado dentro do mesmo agendamento (talhão + `scheduled_for`).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, tzinfo
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.products import ProductClass
from agrovigilance.domain.spraying_window import Level, Violation

QUIET_START = time(21)
QUIET_END = time(6)


class SkipReason(StrEnum):
    SUPERSEDED = "superseded"  # há um mais novo do agendamento, ou ele foi remarcado ou concluído
    UNCHANGED = "unchanged"  # mesmo nível do último enviado
    EXPIRED = "expired"  # o agendamento já passou


@dataclass(frozen=True)
class Alert:
    """Alerta gravado, com o que o texto precisa (nada é recalculado no envio)."""

    id: Any  # UUID no banco
    tenant_id: str
    field_id: str
    field_name: str
    timezone: ZoneInfo  # fuso da fazenda
    scheduled_for: datetime
    level: Level
    created_at: datetime
    suggested_start: datetime | None = None
    product: str | None = None
    product_class: ProductClass | None = None
    equipment: Equipment | None = None
    violations: tuple[Violation, ...] = ()


@dataclass(frozen=True)
class Group:
    """Os pendentes de um agendamento e o nível do último alerta enviado dele."""

    pending: tuple[Alert, ...]
    last_sent_level: Level | None
    schedule_open: bool = True  # é o agendamento em aberto do talhão (CA16)


@dataclass(frozen=True)
class Selection:
    send: Alert | None
    skip: tuple[tuple[Alert, SkipReason], ...]


def is_quiet(now: datetime, tz: tzinfo) -> bool:
    """Hora local do fuso da fazenda em [21:00, 06:00)."""
    local = now.astimezone(tz).time()
    return local >= QUIET_START or local < QUIET_END


def select(
    pending: Sequence[Alert],
    last_sent_level: Level | None,
    now: datetime,
    schedule_open: bool = True,
) -> Selection:
    if not pending:
        return Selection(None, ())
    if not schedule_open:  # remarcado ou concluído: o alerta fala de um horário que não vale mais
        return Selection(None, tuple((a, SkipReason.SUPERSEDED) for a in pending))
    expired = tuple((a, SkipReason.EXPIRED) for a in pending if a.scheduled_for <= now)
    if expired:
        return Selection(None, expired)
    newest = max(pending, key=lambda a: (a.created_at, str(a.id)))
    skip = [(a, SkipReason.SUPERSEDED) for a in pending if a is not newest]
    if newest.level == last_sent_level:
        return Selection(None, (*skip, (newest, SkipReason.UNCHANGED)))
    return Selection(newest, tuple(skip))
