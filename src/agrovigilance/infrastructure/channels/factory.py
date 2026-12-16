"""Escolhe o canal de envio pelo ambiente e valida a configuração ao subir (ADR-0038)."""

import os
from urllib.parse import urlsplit

from agrovigilance.infrastructure.channels.console import ConsoleChannel
from agrovigilance.infrastructure.channels.whatsapp import WhatsAppChannel

DEFAULT_API_URL = "https://graph.facebook.com/v23.0"
LOOPBACK = ("127.0.0.1", "localhost")


class ChannelConfigError(ValueError):
    pass


def _checked_api_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:  # ex.: "http://[::1"
        host = parts = None
    if parts and (parts.scheme == "https" and host or parts.scheme == "http" and host in LOOPBACK):
        return url
    raise ChannelConfigError(
        "WHATSAPP_API_URL deve começar com https:// (ou http:// só para 127.0.0.1/localhost)"
    )


def channel_from_env() -> ConsoleChannel | WhatsAppChannel:
    name = os.environ.get("ALERT_CHANNEL") or "console"
    if name == "console":
        return ConsoleChannel()
    if name != "whatsapp":
        raise ChannelConfigError(f"ALERT_CHANNEL desconhecido: {name!r} (use console ou whatsapp)")
    token = os.environ.get("WHATSAPP_TOKEN", "").strip()
    phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    missing = [
        k for k, v in (("WHATSAPP_TOKEN", token), ("WHATSAPP_PHONE_NUMBER_ID", phone_id)) if not v
    ]
    if missing:
        raise ChannelConfigError(f"ALERT_CHANNEL=whatsapp exige {' e '.join(missing)}")
    return WhatsAppChannel(
        api_url=_checked_api_url(os.environ.get("WHATSAPP_API_URL") or DEFAULT_API_URL),
        phone_number_id=phone_id,
        token=token,
        template=os.environ.get("WHATSAPP_TEMPLATE") or "alerta_pulverizacao",
        language=os.environ.get("WHATSAPP_TEMPLATE_LANG") or "pt_BR",
    )
