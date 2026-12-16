# ruff: noqa: S105
"""channel_from_env (endurece-whatsapp CA2, CA3, MUT-7): configuração do WhatsApp pelo ambiente."""

import pytest

from agrovigilance.infrastructure.channels.console import ConsoleChannel
from agrovigilance.infrastructure.channels.factory import ChannelConfigError, channel_from_env

TOKEN = "EAAG-secret-value"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in (
        "ALERT_CHANNEL",
        "WHATSAPP_TOKEN",
        "WHATSAPP_PHONE_NUMBER_ID",
        "WHATSAPP_API_URL",
        "WHATSAPP_TEMPLATE",
        "WHATSAPP_TEMPLATE_LANG",
    ):
        monkeypatch.delenv(key, raising=False)


def configure(monkeypatch, **env):
    monkeypatch.setenv("ALERT_CHANNEL", "whatsapp")
    monkeypatch.setenv("WHATSAPP_TOKEN", TOKEN)
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "1055550001")
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_mut7_defaults_url_template_and_language(monkeypatch):
    configure(monkeypatch)
    channel = channel_from_env()
    assert channel.url == "https://graph.facebook.com/v23.0/1055550001/messages"
    assert channel.template == "alerta_pulverizacao"
    assert channel.language == "pt_BR"


def test_empty_channel_is_console_without_asking_for_whatsapp_settings():
    assert isinstance(channel_from_env(), ConsoleChannel)


def test_mut1_unknown_channel_fails_even_with_whatsapp_configured(monkeypatch):
    configure(monkeypatch, ALERT_CHANNEL="sms")
    with pytest.raises(ChannelConfigError, match="sms"):
        channel_from_env()


# --- CA2: esquema de WHATSAPP_API_URL ---


@pytest.mark.parametrize(
    "url",
    [
        "https://graph.facebook.com/v23.0",
        "https://example.test/v1",
        "http://127.0.0.1:8080/v23.0",
        "http://localhost:8080/v23.0",
        "http://localhost/v23.0",
    ],
)
def test_ca2_accepted_api_urls(monkeypatch, url):
    configure(monkeypatch, WHATSAPP_API_URL=url)
    assert channel_from_env().url == f"{url}/1055550001/messages"


@pytest.mark.parametrize(
    "url",
    [
        "http://graph.facebook.com/v23.0",
        "http://example.test/v1",
        "http://127.0.0.1.evil.test/v23.0",
        "http://localhost@evil.test/v23.0",
        "http://evil.test#@127.0.0.1/v23.0",
        "ftp://127.0.0.1/v23.0",
        "file:///etc/passwd",
        "graph.facebook.com/v23.0",
        "//graph.facebook.com/v23.0",
        "https:///v23.0",
        "http://[::1",
    ],
)
def test_ca2_rejected_api_urls_raise_a_clear_error_without_the_token(monkeypatch, url):
    configure(monkeypatch, WHATSAPP_API_URL=url)
    with pytest.raises(ChannelConfigError) as err:
        channel_from_env()
    assert "WHATSAPP_API_URL" in str(err.value)
    assert TOKEN not in str(err.value) and TOKEN not in repr(err.value)


# --- CA3: só espaços = ausente; o valor usado vem sem espaços nas pontas ---


@pytest.mark.parametrize("key", ["WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID"])
@pytest.mark.parametrize("blank", ["   ", "\t", " \n "])
def test_ca3_blank_required_setting_counts_as_missing(monkeypatch, key, blank):
    configure(monkeypatch, **{key: blank})
    with pytest.raises(ChannelConfigError, match=key):
        channel_from_env()


def test_ca3_values_are_used_without_surrounding_spaces(monkeypatch):
    configure(monkeypatch, WHATSAPP_TOKEN=f"  {TOKEN}\n", WHATSAPP_PHONE_NUMBER_ID=" 1055550001 ")
    channel = channel_from_env()
    assert channel.token == TOKEN
    assert channel.url == "https://graph.facebook.com/v23.0/1055550001/messages"
