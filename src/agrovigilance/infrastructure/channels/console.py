"""Canal do desenvolvimento: imprime o destino e o texto no stdout (ADR-0005)."""

from agrovigilance.domain.alert_text import AlertMessage


class ConsoleChannel:
    name = "console"

    def send(self, phone: str, message: AlertMessage) -> None:
        print(f"==> {phone}\n{message.text()}\n", flush=True)
