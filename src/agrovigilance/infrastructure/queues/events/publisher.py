"""Publica na fila agrovigilance-events (ADR-0003)."""

from agrovigilance.domain.event_message import EventMessage

QUEUE_NAME = "agrovigilance-events"
DLQ_NAME = f"{QUEUE_NAME}-dlq"


class EventsPublisher:
    def __init__(self, sqs, queue_url: str):
        self.sqs = sqs
        self.queue_url = queue_url

    def publish(self, message: EventMessage) -> None:
        self.sqs.send_message(QueueUrl=self.queue_url, MessageBody=message.model_dump_json())
