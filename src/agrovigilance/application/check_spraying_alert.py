"""Caso de uso do worker: avalia o agendamento em aberto e registra o alerta, se passar no
anti-spam (ADR-0028). Só registra; o envio é do canal.

Reentrega é inofensiva: a mesma avaliação dá o mesmo nível do último alerta e nada é gravado.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from agrovigilance.domain.alert_policy import LastAlert, should_alert
from agrovigilance.domain.field import Field
from agrovigilance.domain.spraying_profile import (
    ADJUSTMENTS,
    BASE_PROFILES,
    ApplicationContext,
    producer_temperature,
    resolve_profile,
)
from agrovigilance.domain.spraying_window import Assessment, SprayingSnapshot, assess


class Snapshots(Protocol):
    def get(self, tenant_id: str, field_id: str) -> SprayingSnapshot | None: ...


class Fields(Protocol):
    def get(self, tenant_id: str, field_id: str) -> Field | None: ...


class Alerts(Protocol):
    def record_if(
        self,
        tenant_id: str,
        field_id: str,
        assessment: Assessment,
        now: datetime,
        decide: Callable[[LastAlert | None], bool],
    ) -> bool:
        """Lê o último alerta do agendamento e grava o novo se `decide` aprovar, atomicamente."""
        ...


def evaluate(
    tenant_id: str,
    field_id: str,
    snapshots: Snapshots,
    fields: Fields,
    now: datetime,
) -> Assessment | None:
    """Avalia o agendamento em aberto no instante `now`, sem anti-spam e sem gravar nada."""
    snapshot = snapshots.get(tenant_id, field_id)
    if snapshot is None or snapshot.scheduled_for is None:
        return None
    field = fields.get(tenant_id, field_id)
    if field is None or field.crop not in BASE_PROFILES:  # sem perfil: nada a dizer, sem DLQ
        return None

    context = ApplicationContext(
        crop=field.crop,
        region=field.region,
        producer=tenant_id,
        equipment=snapshot.equipment,
        product_class=snapshot.product_class,
        product=snapshot.product,
    )
    producer = producer_temperature(field.crop, tenant_id, field.temperature_tolerable_max_c)
    adjustments = ADJUSTMENTS if producer is None else (*ADJUSTMENTS, producer)
    profile = resolve_profile(context, adjustments=adjustments)
    return assess(snapshot.scheduled_for, snapshot.forecast, profile, now, field.timezone)


def check(
    tenant_id: str,
    field_id: str,
    snapshots: Snapshots,
    fields: Fields,
    alerts: Alerts,
    now: Callable[[], datetime],
) -> Assessment | None:
    """Devolve a avaliação gravada como alerta, ou None se não houve alerta."""
    moment = now()
    assessment = evaluate(tenant_id, field_id, snapshots, fields, moment)
    if assessment is None:
        return None
    recorded = alerts.record_if(
        tenant_id, field_id, assessment, moment, lambda last: should_alert(assessment, last, moment)
    )
    return assessment if recorded else None
