"""CLI do projeto (ADR-0033). Uso: uv run --env-file .env python scripts/agv.py <grupo> <comando> [opções]

Comandos: raw republish, worker drain, webhook send, snapshot show [--assess], dlq peek, alerts send, alerts cost [--since AAAA-MM-DD].
"""

import argparse
import http.client
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

import boto3
import psycopg

from agrovigilance.application.check_spraying_alert import evaluate
from agrovigilance.application.republish_received import find_received, republish
from agrovigilance.domain.alert_delivery import SkipReason
from agrovigilance.domain.event_message import Source
from agrovigilance.entrypoints.notifier import build_channel, run_pass
from agrovigilance.entrypoints.worker import process_once
from agrovigilance.infrastructure.database.connection import conninfo_from_env
from agrovigilance.infrastructure.database.core.alert_deliveries.repository import (
    AlertDeliveryRepository,
)
from agrovigilance.infrastructure.database.core.fields.repository import FieldRepository
from agrovigilance.infrastructure.database.raw.field_events.repository import FieldEventRepository
from agrovigilance.infrastructure.database.raw.open_meteo_events.repository import (
    OpenMeteoEventRepository,
)
from agrovigilance.infrastructure.database.read.field_snapshot.repository import (
    FieldSnapshotRepository,
)
from agrovigilance.infrastructure.queues.events.consumer import EventsConsumer
from agrovigilance.infrastructure.queues.events.publisher import (
    DLQ_NAME,
    QUEUE_NAME,
    EventsPublisher,
)

MAX_MINUTES = 5_256_000  # 10 anos; acima disso o timedelta ou o Postgres estouram


def minutes(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MAX_MINUTES:
        raise argparse.ArgumentTypeError(f"precisa ser um inteiro de 1 a {MAX_MINUTES}")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agv")
    groups = parser.add_subparsers(dest="group", required=True)

    raw = groups.add_parser("raw").add_subparsers(dest="action", required=True)
    republish_cmd = raw.add_parser("republish")
    republish_cmd.add_argument("--older-than", type=minutes, default=15, metavar="MIN")
    republish_cmd.add_argument("--dry-run", action="store_true")

    groups.add_parser("worker").add_subparsers(dest="action", required=True).add_parser("drain")

    send = (
        groups.add_parser("webhook").add_subparsers(dest="action", required=True).add_parser("send")
    )
    send.add_argument("--tenant", required=True)
    send.add_argument("--field", required=True)
    send.add_argument(
        "--type",
        choices=["pulverizacao_agendada", "pulverizacao_concluida"],
        default="pulverizacao_agendada",
    )
    send.add_argument("--scheduled-for")
    send.add_argument("--product")
    send.add_argument("--product-class")
    send.add_argument("--equipment")
    send.add_argument("--source-event-id")
    send.add_argument("--url", default="http://localhost:8000")

    show = (
        groups.add_parser("snapshot")
        .add_subparsers(dest="action", required=True)
        .add_parser("show")
    )
    show.add_argument("--tenant", required=True)
    show.add_argument("--field", required=True)
    show.add_argument("--assess", action="store_true")

    alerts = groups.add_parser("alerts").add_subparsers(dest="action", required=True)
    alerts.add_parser("send")
    cost = alerts.add_parser("cost")
    cost.add_argument(
        "--since",
        type=date.fromisoformat,
        metavar="AAAA-MM-DD",
        help="data inicial, à meia-noite UTC (não no fuso do produtor)",
    )
    groups.add_parser("dlq").add_subparsers(dest="action", required=True).add_parser("peek")
    return parser


def _republish(older_than: int, dry_run: bool) -> int:
    with psycopg.connect(conninfo_from_env(), autocommit=True) as conn:
        sources = {
            Source.FIELD_EVENTS: FieldEventRepository(conn),
            Source.OPEN_METEO_EVENTS: OpenMeteoEventRepository(conn),
        }
        found = find_received(sources, timedelta(minutes=older_than))
    if dry_run:
        for source, event in found:
            print(
                f"{source.value} {event.id} tenant={event.tenant_id} field={event.field_id}"
                f" ingested_at={event.ingested_at.isoformat()}"
            )
        print(f"presos: {len(found)} (dry-run, nada publicado)")
        return 0
    sqs = boto3.client("sqs")
    publisher = EventsPublisher(sqs, sqs.get_queue_url(QueueName=QUEUE_NAME)["QueueUrl"])
    for source, count in republish(found, publisher).items():
        print(f"{source.value}: {count}")
    return 0


def _drain() -> int:
    sqs = boto3.client("sqs")
    consumer = EventsConsumer(
        sqs, sqs.get_queue_url(QueueName=QUEUE_NAME)["QueueUrl"], wait_seconds=2
    )
    conninfo, total = conninfo_from_env(), 0
    while n := process_once(consumer, conninfo):
        total += n
    print(f"processadas {total}")
    return 0


def _send(args: argparse.Namespace) -> int:
    fields = {
        "scheduled_for": args.scheduled_for,
        "product": args.product,
        "product_class": args.product_class,
        "equipment": args.equipment,
        "source_event_id": args.source_event_id,
    }
    body = {
        "tenant_id": args.tenant,
        "field_id": args.field,
        "type": args.type,
        "occurred_at": datetime.now(UTC).isoformat(),
        **{key: value for key, value in fields.items() if value is not None},
    }
    try:
        request = urllib.request.Request(  # noqa: S310 # URL vem do operador
            f"{args.url.rstrip('/')}/webhooks/field",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            print(f"http={response.status} {response.read().decode()}")
        return 0
    except urllib.error.HTTPError as e:
        print(f"http={e.code} {e.read().decode()}")
        return 1
    except (OSError, http.client.HTTPException, ValueError) as e:  # URL malformada: ValueError
        print(f"erro de conexão com {args.url}: {e}")
        return 1


def _show(args: argparse.Namespace) -> int:
    with psycopg.connect(conninfo_from_env(), autocommit=True) as conn:
        snapshots, fields = FieldSnapshotRepository(conn), FieldRepository(conn)
        snapshot = snapshots.get(args.tenant, args.field)
        if snapshot is None:
            print(f"sem snapshot para tenant={args.tenant} field={args.field}")
            return 1
        scheduled = snapshot.scheduled_for
        if scheduled is None:
            print("agendamento: nenhum em aberto")
        else:
            print(
                f"agendamento: hora={scheduled.isoformat()} produto={snapshot.product or '-'}"
                f" classe={snapshot.product_class or '-'} equipamento={snapshot.equipment or '-'}"
            )
        hours = [h.target_hour for h in snapshot.forecast]
        if hours:
            print(
                f"previsão: {len(hours)} horas, de {hours[0].isoformat()} a {hours[-1].isoformat()}"
            )
        else:
            print("previsão: 0 horas")
        if not args.assess:
            return 0
        assessment = evaluate(args.tenant, args.field, snapshots, fields, datetime.now(UTC))
    if assessment is None:
        print("sem avaliação")
        return 0
    print(f"nível: {assessment.level.value}")
    if assessment.suggested_start is not None:
        print(f"sugestão: {assessment.suggested_start.isoformat()}")
    for v in assessment.violations:
        print(
            f"violação: hora={v.target_hour.isoformat()} condição={v.condition} valor={v.value}"
            f" limite={v.bound.kind.value} ideal={v.bound.ideal} tolerável={'-' if v.bound.tolerable is None else v.bound.tolerable}"
            f" gravidade={v.severity.value}"
        )
    return 0


def _alerts_send() -> int:
    r = run_pass(conninfo_from_env(), build_channel())
    print(f"enviados: {r.sent}")
    print(f"segurados: silencio={r.quiet} sem_contato={r.no_contact} falha={r.failed}")
    print(
        "pulados: "
        + " ".join(f"{reason.value}={r.skipped.get(reason, 0)}" for reason in SkipReason)
    )
    return 0


def _alerts_cost(since: date | None) -> int:
    try:
        price = Decimal(os.environ.get("WHATSAPP_PRICE_BRL", "0.035"))
    except InvalidOperation:
        price = None
    if price is None or not price.is_finite() or price < 0:
        print(
            "WHATSAPP_PRICE_BRL inválido: use um número não negativo, ex.: 0.035", file=sys.stderr
        )
        return 2
    start = None if since is None else datetime.combine(since, time(), tzinfo=UTC)
    with psycopg.connect(conninfo_from_env()) as conn:
        count = AlertDeliveryRepository(conn).count("whatsapp", start)
    print(f"entregas WhatsApp: {count}")
    print(f"custo estimado: R$ {count * price:.3f} ({count} x R$ {price})")
    return 0


def _peek() -> int:
    sqs = boto3.client("sqs")
    url = sqs.get_queue_url(QueueName=DLQ_NAME)["QueueUrl"]
    attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"])
    print(f"na DLQ: {attrs['Attributes']['ApproximateNumberOfMessages']}")
    got = sqs.receive_message(
        QueueUrl=url,
        VisibilityTimeout=0,  # a mensagem fica visível na hora: olhar não prende nada
        WaitTimeSeconds=1,  # short polling pode devolver só parte das mensagens
        MaxNumberOfMessages=10,
        AttributeNames=["ApproximateReceiveCount"],
    )
    for message in got.get("Messages", []):
        count = message["Attributes"]["ApproximateReceiveCount"]
        print(f"recebimentos={count} {message['Body']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    match args.group:
        case "raw":
            return _republish(args.older_than, args.dry_run)
        case "worker":
            return _drain()
        case "webhook":
            return _send(args)
        case "snapshot":
            return _show(args)
        case "alerts":
            return _alerts_send() if args.action == "send" else _alerts_cost(args.since)
        case "dlq":
            return _peek()
        case _:
            raise AssertionError(f"grupo desconhecido: {args.group}")  # subparsers são required


if __name__ == "__main__":
    sys.exit(main())
