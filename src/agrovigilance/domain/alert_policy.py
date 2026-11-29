"""Anti-spam: decide se uma avaliação da janela vira alerta (ADR-0028).

Regra pura. Tudo é comparado dentro do mesmo agendamento (talhão + `scheduled_for`).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from agrovigilance.domain.spraying_window import Assessment, Level

# Antes da véspera a previsão muda demais para valer um aviso.
FIRST_ALERT_LEAD = timedelta(hours=24)
# Segura o vai e volta quando a previsão oscila na borda de um limite.
MIN_INTERVAL = timedelta(hours=4)
_GRAVITY = {Level.OK: 0, Level.ATTENTION: 1, Level.POSTPONE: 2, Level.NO_WINDOW: 3}


@dataclass(frozen=True)
class LastAlert:
    level: Level
    created_at: datetime


def should_alert(assessment: Assessment, last: LastAlert | None, now: datetime) -> bool:
    if last is None:
        return assessment.scheduled_for - now <= FIRST_ALERT_LEAD
    if assessment.level == last.level:  # sugestão de horário diferente não conta
        return False
    if _GRAVITY[assessment.level] > _GRAVITY[last.level]:  # piorou: avisa na hora
        return True
    return now - last.created_at >= MIN_INTERVAL
