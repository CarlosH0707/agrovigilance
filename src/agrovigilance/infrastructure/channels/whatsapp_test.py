# ruff: noqa: S105
"""WhatsAppChannel (CA1, CA4, CA6, CA9) contra um servidor HTTP falso local: nada chama a Meta."""

import logging
import urllib.request

import pytest

from agrovigilance.domain.alert_text import AlertMessage
from agrovigilance.infrastructure.channels.whatsapp import WhatsAppChannel
from tests.fixtures.meta_server import fake_meta

TOKEN = "EAAG-super-secret-token"
PHONE_ID = "1055550001"
# Texto fixo do template proposto na spec; serve para medir o corpo montado (limite de 1024).
TEMPLATE_BODY = (
    "Alerta de pulverização no talhão {{1}}, agendada para {{2}}. {{3}} Detalhes: {{4}}. "
    "Mensagem automática do AgroVigilance."
)


def message(**kw):
    base = {
        "field_name": "Grota",
        "when": "15/12 às 09:30",
        "recommendation": "Recomendo adiar.",
        "details": ("vento 14 km/h", "umidade 40%"),
    }
    return AlertMessage(**{**base, **kw})


def channel(meta, **kw):
    args = {
        "api_url": meta.url,
        "phone_number_id": PHONE_ID,
        "token": TOKEN,
        "template": "alerta_pulverizacao",
        "language": "pt_BR",
    }
    return WhatsAppChannel(**{**args, **kw})


def params(request):
    [component] = request.body["template"]["components"]
    assert component["type"] == "body"
    assert all(p["type"] == "text" for p in component["parameters"])
    return [p["text"] for p in component["parameters"]]


def send(msg, **kw):
    with fake_meta() as meta:
        channel(meta, **kw).send("+5527999990000", msg)
        [request] = meta.requests
    return request


# --- CA1: o POST ---


def test_ca1_posts_the_template_with_auth_and_the_four_parameters_in_order():
    with fake_meta() as meta:
        provider_id = channel(meta).send("+5527999990000", message())
        [request] = meta.requests

    assert request.path == f"/v23.0/{PHONE_ID}/messages"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    body = request.body
    assert body["messaging_product"] == "whatsapp"
    assert body["to"] == "5527999990000"  # E.164 sem o +
    assert body["type"] == "template"
    assert body["template"]["name"] == "alerta_pulverizacao"
    assert body["template"]["language"]["code"] == "pt_BR"
    assert params(request) == [
        "Grota",
        "15/12 às 09:30",
        "Recomendo adiar.",
        "vento 14 km/h; umidade 40%",
    ]
    assert provider_id == "wamid.1"  # messages[0].id


def test_ca1_template_name_and_language_come_from_the_constructor_not_hardcoded():
    request = send(message(), template="outro_template", language="en_US")
    assert request.body["template"]["name"] == "outro_template"
    assert request.body["template"]["language"]["code"] == "en_US"


def test_ca1_each_send_is_one_post_to_its_own_phone():
    with fake_meta() as meta:
        c = channel(meta)
        c.send("+5527999990001", message())
        c.send("+5527999990002", message())
    assert meta.phones() == ["5527999990001", "5527999990002"]


# --- CA4: parâmetros limpos e corpo dentro de 1024 ---


@pytest.mark.parametrize(
    "dirty",
    ["a\nb", "a\r\nb", "a\tb", "a     b", "a" + " " * 40 + "b", "\n\ta\n", "a\n\n\n\nb"],
)
def test_ca4_no_parameter_has_newline_tab_or_more_than_four_spaces(dirty):
    request = send(
        message(field_name=dirty, when=dirty, recommendation=dirty, details=(dirty, dirty))
    )

    for text in params(request):
        assert not any(c in text for c in "\n\r\t")
        assert " " * 5 not in text
        assert text.strip() != ""


def test_ca4_empty_parameters_become_a_dash():
    request = send(message(recommendation="", details=()))
    assert params(request)[2] == "-" and params(request)[3] == "-"


def test_ca4_blank_whitespace_only_detail_becomes_a_dash():
    request = send(message(details=("  \n\t ",)))
    assert params(request)[3] == "-"


def test_ca4_all_four_parameters_are_never_empty():
    request = send(message(field_name="", when="", recommendation="", details=()))
    assert all(p.strip() for p in params(request)) and len(params(request)) == 4


def test_ca4_body_over_1024_chars_cuts_details_ending_with_ellipsis():
    details = tuple(f"condição {i}: valor fora do limite tolerável" for i in range(100))
    request = send(message(details=details))

    ps = params(request)
    body = TEMPLATE_BODY
    for i, p in enumerate(ps, 1):
        body = body.replace(f"{{{{{i}}}}}", p)
    assert len(body) <= 1024
    assert ps[3].endswith("…")
    assert ps[3].startswith("condição 0")  # corta o fim, não o começo
    assert ps[:3] == ["Grota", "15/12 às 09:30", "Recomendo adiar."]  # só os detalhes são cortados


def test_ca4_short_body_is_not_truncated():
    request = send(message())
    assert not params(request)[3].endswith("…")


@pytest.mark.parametrize("size", [1, 200, 700, 900, 1500, 5000])
def test_ca4_body_fits_for_any_details_size(size):
    request = send(message(details=("x" * size,)))
    body = TEMPLATE_BODY
    for i, p in enumerate(params(request), 1):
        body = body.replace(f"{{{{{i}}}}}", p)
    assert len(body) <= 1024


# --- CA6: falhas viram erro, sem vazar o token ---


def test_ca6_http_error_raises_and_log_has_status_and_meta_error_code_but_never_the_token(caplog):
    def refuse(n, body):
        return 400, {"error": {"code": 131026, "message": "Message undeliverable"}}

    with fake_meta(refuse) as meta, caplog.at_level(logging.DEBUG), pytest.raises(Exception) as err:
        channel(meta).send("+5527999990000", message())

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "400" in logged and "131026" in logged
    assert TOKEN not in logged and TOKEN not in str(err.value) and TOKEN not in repr(err.value)


def test_ca6_server_error_5xx_raises():
    refuse = lambda n, b: (503, {"error": {"code": 2, "message": "down"}})
    with fake_meta(refuse) as meta, pytest.raises(Exception):  # noqa: B017
        channel(meta).send("+5527999990000", message())


@pytest.mark.parametrize(
    "payload", [{}, {"messages": []}, {"messages": [{}]}, {"messages": [{"id": ""}]}]
)
def test_ca6_2xx_without_a_message_id_is_a_failure(payload):
    with fake_meta(lambda n, b: (200, payload)) as meta, pytest.raises(Exception):  # noqa: B017
        channel(meta).send("+5527999990000", message())


def test_ca6_unreachable_server_raises_and_never_leaks_the_token():
    c = WhatsAppChannel(
        api_url="http://127.0.0.1:1/v23.0",  # porta fechada
        phone_number_id=PHONE_ID,
        token=TOKEN,
        template="t",
        language="pt_BR",
    )
    with pytest.raises(Exception) as err:
        c.send("+5527999990000", message())
    assert TOKEN not in str(err.value) and TOKEN not in repr(err.value)


# --- CA9: timeout de 10 s por chamada ---


def test_ca9_every_http_call_has_a_10_second_timeout(monkeypatch):
    seen = []
    real = urllib.request.urlopen

    def spy(*args, **kwargs):
        seen.append(kwargs.get("timeout", args[2] if len(args) > 2 else None))
        return real(*args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", spy)
    with fake_meta() as meta:
        channel(meta).send("+5527999990000", message())

    assert seen == [10]
