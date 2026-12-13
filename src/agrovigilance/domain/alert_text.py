"""Texto do alerta por template, sem LLM (ADR-0020): só o que está gravado no alerta."""

from dataclasses import dataclass
from datetime import datetime

from agrovigilance.domain import products
from agrovigilance.domain.alert_delivery import Alert
from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.spraying_window import Level


def _when(moment: datetime, alert: Alert) -> str:
    return moment.astimezone(alert.timezone).strftime("%d/%m às %H:%M")


@dataclass(frozen=True)
class AlertMessage:
    """O conteúdo do alerta; cada canal só o formata (o texto de hoje é `text()`)."""

    field_name: str
    when: str
    recommendation: str
    details: tuple[str, ...]

    def text(self) -> str:
        header = f"Talhão {self.field_name}: pulverização agendada para {self.when}."
        return "\n".join([header, self.recommendation, *self.details])


def render(alert: Alert) -> AlertMessage:
    match alert.level:
        case Level.OK:
            recommendation = "Condições boas para aplicar."
        case Level.ATTENTION:
            recommendation = "Atenção: há condições fora do ideal, mas ainda toleráveis."
        case Level.POSTPONE:
            recommendation = f"Recomendo adiar. Horário sugerido: {_when(alert.suggested_start, alert) if alert.suggested_start else '-'}."
        case Level.NO_WINDOW:
            recommendation = "Não há janela boa no horizonte da previsão. Decida com o agrônomo."
    lines: list[str] = []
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
    return AlertMessage(
        field_name=alert.field_name,
        when=_when(alert.scheduled_for, alert),
        recommendation=recommendation,
        details=tuple(lines),
    )
