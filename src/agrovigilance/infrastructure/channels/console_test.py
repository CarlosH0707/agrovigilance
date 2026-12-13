from agrovigilance.domain.alert_text import AlertMessage
from agrovigilance.infrastructure.channels.console import ConsoleChannel


def message(field_name, recommendation):
    return AlertMessage(field_name, "15/12 às 09:30", recommendation, ())


def test_ca1_console_prints_destination_and_text_to_stdout(capsys):
    msg = message("Grota", "adiar")
    ConsoleChannel().send("+5527999990000", msg)

    out = capsys.readouterr().out
    assert "+5527999990000" in out
    assert msg.text() in out


def test_ca1_each_send_is_printed(capsys):
    channel = ConsoleChannel()
    channel.send("+5527999990000", message("um", "x"))
    channel.send("+5527888880000", message("dois", "x"))

    out = capsys.readouterr().out
    assert out.count("+55279999") == 1 and out.count("+55278888") == 1
    assert out.index("um") < out.index("dois")


# --- whatsapp-channel: o canal recebe AlertMessage (CA2: a saída não muda) ---


def _message():
    from agrovigilance.domain.alert_text import AlertMessage

    return AlertMessage(
        field_name="Grota",
        when="15/12 às 09:30",
        recommendation="Recomendo adiar.",
        details=("vento alto", "chuva"),
    )


def test_ca2_console_output_is_byte_identical_to_main(capsys):
    message = _message()

    ConsoleChannel().send("+5527999990000", message)

    assert capsys.readouterr().out == f"==> +5527999990000\n{message.text()}\n\n"


def test_ca7_console_send_returns_no_provider_id():
    assert ConsoleChannel().send("+5527999990000", _message()) is None
