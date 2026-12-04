"""CLI do projeto (ADR-0033). Uso: uv run --env-file .env python scripts/agv.py raw republish [--older-than MIN] [--dry-run]"""

import argparse
import sys
from datetime import timedelta

import boto3
import psycopg

from agrovigilance.application.republish_received import find_received, republish
from agrovigilance.infrastructure.database.connection import conninfo_from_env
from agrovigilance.infrastructure.database.raw.field_events.repository import FieldEventRepository
from agrovigilance.infrastructure.database.raw.open_meteo_events.repository import (
    OpenMeteoEventRepository,
)
from agrovigilance.infrastructure.queues.events.publisher import QUEUE_NAME, EventsPublisher

MAX_MINUTES = 5_256_000  # 10 anos; acima disso o timedelta ou o Postgres estouram


def minutes(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MAX_MINUTES:
        raise argparse.ArgumentTypeError(f"precisa ser um inteiro de 1 a {MAX_MINUTES}")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agv")
    group = parser.add_subparsers(dest="group", required=True).add_parser("raw")
    republish_cmd = group.add_subparsers(dest="action", required=True).add_parser("republish")
    republish_cmd.add_argument("--older-than", type=minutes, default=15, metavar="MIN")
    republish_cmd.add_argument("--dry-run", action="store_true")
    return parser


def _republish(older_than: int, dry_run: bool) -> int:
    with psycopg.connect(conninfo_from_env(), autocommit=True) as conn:
        sources = {
            "field_events": FieldEventRepository(conn),
            "open_meteo_events": OpenMeteoEventRepository(conn),
        }
        found = find_received(sources, timedelta(minutes=older_than))
    if dry_run:
        for source, event in found:
            print(
                f"{source} {event.id} tenant={event.tenant_id} field={event.field_id}"
                f" ingested_at={event.ingested_at.isoformat()}"
            )
        print(f"presos: {len(found)} (dry-run, nada publicado)")
        return 0
    sqs = boto3.client("sqs")
    publisher = EventsPublisher(sqs, sqs.get_queue_url(QueueName=QUEUE_NAME)["QueueUrl"])
    for source, count in republish(found, publisher).items():
        print(f"{source}: {count}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return _republish(args.older_than, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
