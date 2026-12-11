from agrovigilance.infrastructure.channels.console import ConsoleChannel


def test_ca1_console_prints_destination_and_text_to_stdout(capsys):
    ConsoleChannel().send("+5527999990000", "Alerta do talhão Grota\nadiar")

    out = capsys.readouterr().out
    assert "+5527999990000" in out
    assert "Alerta do talhão Grota\nadiar" in out


def test_ca1_each_send_is_printed(capsys):
    channel = ConsoleChannel()
    channel.send("+5527999990000", "um")
    channel.send("+5527888880000", "dois")

    out = capsys.readouterr().out
    assert out.count("+55279999") == 1 and out.count("+55278888") == 1
    assert out.index("um") < out.index("dois")
