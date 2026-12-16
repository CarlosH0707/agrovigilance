"""Canal do WhatsApp: Cloud API da Meta, template `utility` (ADR-0038, ADR-0005).

`urllib`, como o cliente da Open-Meteo: sem dependência nova. Nenhuma exceção ou log leva o token.
"""

import http.client
import json
import logging
import re
import urllib.error
import urllib.request

from agrovigilance.domain.alert_text import AlertMessage

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10  # o lock do agendamento fica preso durante a chamada
MAX_BODY = 1024
# Texto fixo do template (sem as variáveis): serve só para medir o corpo montado.
TEMPLATE_BODY = (
    "Alerta de pulverização no talhão {{1}}, agendada para {{2}}. {{3}} Detalhes: {{4}}. "
    "Mensagem automática do AgroVigilance."
)
FIXED_CHARS = len(TEMPLATE_BODY) - 4 * len("{{1}}")


class WhatsAppError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirect vira HTTPError 3xx: o token nunca segue para outro host."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _clean(text: str) -> str:
    """A Meta recusa quebra de linha, tab e mais de 4 espaços seguidos em parâmetro; vazio também."""
    return re.sub(r"\s+", " ", text).strip() or "-"


def _parameters(message: AlertMessage) -> list[str]:
    details = "; ".join(d for d in (re.sub(r"\s+", " ", d).strip() for d in message.details) if d)
    first = [_clean(message.field_name), _clean(message.when), _clean(message.recommendation)]
    room = MAX_BODY - FIXED_CHARS - sum(len(p) for p in first)
    details = details or "-"
    if len(details) > room:
        # shortcut: só os detalhes são cortados; se os outros três já passam do limite, a Meta recusa.
        details = details[: max(room - 1, 0)].rstrip() + "…"
    return [*first, details]


class WhatsAppChannel:
    name = "whatsapp"

    def __init__(
        self, api_url: str, phone_number_id: str, token: str, template: str, language: str
    ):
        self.url = f"{api_url.rstrip('/')}/{phone_number_id}/messages"
        self.token = token
        self.template = template
        self.language = language

    def send(self, phone: str, message: AlertMessage) -> str:
        payload = {
            "messaging_product": "whatsapp",
            "to": phone.lstrip("+"),
            "type": "template",
            "template": {
                "name": self.template,
                "language": {"code": self.language},
                "components": [
                    {
                        "type": "body",
                        "parameters": [{"type": "text", "text": t} for t in _parameters(message)],
                    }
                ],
            },
        }
        request = urllib.request.Request(  # noqa: S310 - esquema checado na fábrica
            self.url,
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                body = json.load(response)
        except urllib.error.HTTPError as err:
            code = _meta_error_code(err)
            log.error("WhatsApp recusou o envio: status=%s código_meta=%s", err.code, code)
            raise WhatsAppError(f"HTTP {err.code}, código da Meta {code}") from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as err:
            log.error("WhatsApp sem resposta: %s", type(err).__name__)
            raise WhatsAppError(
                f"falha de rede ou resposta inválida: {type(err).__name__}"
            ) from None
        try:
            provider_id = body["messages"][0]["id"]
        except KeyError, IndexError, TypeError:
            provider_id = None
        if not isinstance(provider_id, str) or not provider_id:
            log.error("WhatsApp respondeu 2xx sem messages[0].id")
            raise WhatsAppError("resposta sem messages[0].id")
        return provider_id


def _meta_error_code(err: urllib.error.HTTPError) -> object:
    try:
        return json.load(err)["error"]["code"]
    except OSError, http.client.HTTPException, ValueError, KeyError, TypeError:
        return None
