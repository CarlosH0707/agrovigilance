"""Escolhe o canal de envio pelo ambiente e valida a configuração ao subir (ADR-0038)."""

import os

from agrovigilance.infrastructure.channels.console import ConsoleChannel
from agrovigilance.infrastructure.channels.whatsapp import WhatsAppChannel

DEFAULT_API_URL = "https://graph.facebook.com/v23.0"


class ChannelConfigError(ValueError):
    pass


def channel_from_env() -> ConsoleChannel | WhatsAppChannel:
    name = os.environ.get("ALERT_CHANNEL") or "console"
    if name == "console":
        return ConsoleChannel()
    if name != "whatsapp":
        raise ChannelConfigError(f"ALERT_CHANNEL desconhecido: {name!r} (use console ou whatsapp)")
    missing = [k for k in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID") if not os.environ.get(k)]
    if missing:
        raise ChannelConfigError(f"ALERT_CHANNEL=whatsapp exige {' e '.join(missing)}")
    return WhatsAppChannel(
        api_url=os.environ.get("WHATSAPP_API_URL") or DEFAULT_API_URL,
        phone_number_id=os.environ["WHATSAPP_PHONE_NUMBER_ID"],
        token=os.environ["WHATSAPP_TOKEN"],
        template=os.environ.get("WHATSAPP_TEMPLATE") or "alerta_pulverizacao",
        language=os.environ.get("WHATSAPP_TEMPLATE_LANG") or "pt_BR",
    )
