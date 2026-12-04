import json
from uuid import uuid4

from agrovigilance.domain.event_message import FieldEventMessage, WeatherMessage
from agrovigilance.infrastructure.queues.events.publisher import EventsPublisher


class FakeSQS:
    def __init__(self):
        self.sent = []

    def send_message(self, QueueUrl, MessageBody):
        self.sent.append((QueueUrl, MessageBody))


def test_ca5_publisher_sends_the_json_of_the_message_to_the_queue():
    sqs = FakeSQS()
    publisher = EventsPublisher(sqs, "http://sqs/q")
    one, ids = uuid4(), [uuid4(), uuid4()]

    publisher.publish(FieldEventMessage(event_id=one, tenant_id="t1", field_id="f1"))
    publisher.publish(WeatherMessage(event_ids=ids, tenant_id="t1", field_id="f1"))

    assert [url for url, _ in sqs.sent] == ["http://sqs/q"] * 2
    assert [json.loads(body) for _, body in sqs.sent] == [
        {"source": "field_events", "event_id": str(one), "tenant_id": "t1", "field_id": "f1"},
        {
            "source": "open_meteo_events",
            "event_ids": [str(i) for i in ids],
            "tenant_id": "t1",
            "field_id": "f1",
        },
    ]
