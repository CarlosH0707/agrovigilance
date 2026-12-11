"""Caso de uso do worker: avalia o agendamento em aberto e registra o alerta, se passar no
anti-spam (ADR-0028). Só registra; o envio é do canal.

Reentrega é inofensiva: a mesma avaliação dá o mesmo nível do último alerta e nada é gravado.
"""

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from agrovigilance.domain.alert_policy import LastAlert, should_alert
from agrovigilance.domain.field import Field
from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.products import ProductClass
from agrovigilance.domain.spraying_profile import (
    ADJUSTMENTS,
    ApplicationContext,
    UnknownCrop,
    producer_temperature,
    resolve_profile,
)
from agrovigilance.domain.spraying_window import Assessment, SprayingSnapshot, assess

log = logging.getLogger(__name__)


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
        *,
        product: str | None,
        product_class: ProductClass | None,
        equipment: Equipment | None,
    ) -> bool:
        """Lê o último alerta do agendamento e grava o novo se `decide` aprovar, atomicamente.

        Produto, classe e equipamento são o que valia no snapshot da decisão (o texto usa o gravado).
        """
        ...


def _evaluate(
    tenant_id: str,
    field_id: str,
    snapshots: Snapshots,
    fields: Fields,
    now: datetime,
) -> tuple[Assessment, SprayingSnapshot] | None:
    snapshot = snapshots.get(tenant_id, field_id)
    if snapshot is None or snapshot.scheduled_for is None:
        return None
    field = fields.get(tenant_id, field_id)
    if field is None:
        return None

    context = ApplicationContext(
        crop=field.crop,
        region=field.region,
        producer=tenant_id,
        equipment=snapshot.equipment,
        product_class=snapshot.product_class,
        product=snapshot.product,
    )
    try:
        producer = producer_temperature(field.crop, tenant_id, field.temperature_tolerable_max_c)
        adjustments = ADJUSTMENTS if producer is None else (*ADJUSTMENTS, producer)
        profile = resolve_profile(context, adjustments=adjustments)
    except UnknownCrop:  # sem perfil: nada a dizer, sem DLQ
        log.warning("talhão %s/%s sem perfil para a cultura %r", tenant_id, field_id, field.crop)
        return None
    assessment = assess(snapshot.scheduled_for, snapshot.forecast, profile, now, field.timezone)
    return None if assessment is None else (assessment, snapshot)


def evaluate(
    tenant_id: str,
    field_id: str,
    snapshots: Snapshots,
    fields: Fields,
    now: datetime,
) -> Assessment | None:
    """Avalia o agendamento em aberto no instante `now`, sem anti-spam e sem gravar nada."""
    evaluated = _evaluate(tenant_id, field_id, snapshots, fields, now)
    return None if evaluated is None else evaluated[0]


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
    evaluated = _evaluate(tenant_id, field_id, snapshots, fields, moment)
    if evaluated is None:
        return None
    assessment, snapshot = evaluated
    recorded = alerts.record_if(
        tenant_id,
        field_id,
        assessment,
        moment,
        lambda last: should_alert(assessment, last, moment),
        product=snapshot.product,
        product_class=snapshot.product_class,
        equipment=snapshot.equipment,
    )
    return assessment if recorded else None
