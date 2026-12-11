"""Canal do desenvolvimento: imprime o destino e o texto no stdout (ADR-0005)."""


class ConsoleChannel:
    def send(self, phone: str, text: str) -> None:
        print(f"==> {phone}\n{text}\n", flush=True)
