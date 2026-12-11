"""Texto do alerta por template, sem LLM (ADR-0020): só o que está gravado no alerta."""

from datetime import datetime

from agrovigilance.domain import products
from agrovigilance.domain.alert_delivery import Alert
from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.spraying_window import Level


def _when(moment: datetime, alert: Alert) -> str:
    return moment.astimezone(alert.timezone).strftime("%d/%m às %H:%M")


def render(alert: Alert) -> str:
    lines = [
        f"Talhão {alert.field_name}: pulverização agendada para {_when(alert.scheduled_for, alert)}."
    ]
    match alert.level:
        case Level.OK:
            lines.append("Condições boas para aplicar.")
        case Level.ATTENTION:
            lines.append("Atenção: há condições fora do ideal, mas ainda toleráveis.")
        case Level.POSTPONE:
            lines.append(
                f"Recomendo adiar. Horário sugerido: {_when(alert.suggested_start, alert) if alert.suggested_start else '-'}."
            )
        case Level.NO_WINDOW:
            lines.append("Não há janela boa no horizonte da previsão. Decida com o agrônomo.")
    for v in alert.violations:
        limit = f"{v.bound.ideal:g}" + (
            "" if v.bound.tolerable is None else f" (tolerável {v.bound.tolerable:g})"
        )
        lines.append(
            f"- {v.condition} em {_when(v.target_hour, alert)}: valor {v.value:g}, "
            f"limite {v.bound.kind.value} {limit}. Motivo: {v.bound.reason}. Fonte: {v.bound.source}."
        )
    if alert.equipment is None:
        lines.append("Qual equipamento vai ser usado: trator, drone ou costal?")
    known = alert.product is not None and products.find(alert.product) is not None
    if alert.product is not None and not known:
        lines.append(f"Produto sem bula cadastrada: {alert.product}.")
    if alert.equipment is Equipment.DRONE and known:
        lines.append(
            "Atenção: a bula não traz recomendação de drone em café; confirme com o agrônomo."
        )
    return "\n".join(lines)
