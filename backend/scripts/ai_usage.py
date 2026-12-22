"""Read-only, administrator-only AI usage summary. Prices are supplied by the operator."""

import argparse
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID

from copilot_api.core.config import Settings
from copilot_api.infrastructure.gigachat.usage import journal_dir


def summarize(root: Path, rates: dict[str, Decimal], owner=None, start=None, end=None):
    rows = {}
    if root.exists() and not root.is_dir():
        raise ValueError("Invalid usage directory")
    for path in sorted(root.iterdir()) if root.exists() else []:
        if path.suffix != ".json":
            continue
        event = json.loads(path.read_text(encoding="utf8"))
        if str(UUID(event["request_id"])) != path.stem:
            raise ValueError("Invalid request ID")
        day = date.fromisoformat(event["started_at"][:10])
        if (start and day < start) or (end and day > end):
            continue
        if owner and str(owner) != event["owner_id"]:
            continue
        labels = {
            k: event[k] for k in ("organization_id", "owner_id", "purpose", "category", "model")
        }
        row = rows.setdefault(
            tuple(labels.values()),
            dict(
                **labels,
                attempts=0,
                retries=0,
                duration_ms=0,
                results={},
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                missing_total=0,
                estimated_rub=None,
            ),
        )
        row["attempts"] += 1
        row["retries"] += int(event["attempt"] > 1)
        row["duration_ms"] += event.get("duration_ms", 0)
        result = event["result"]
        row["results"][result] = row["results"].get(result, 0) + 1
        if event["category"] == "oauth":
            continue
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            row[key] += event.get(key, 0)
        if "total_tokens" not in event:
            row["missing_total"] += 1
        elif event["model"] in rates:
            row["estimated_rub"] = str(Decimal(row["total_tokens"]) * rates[event["model"]] / 1000)
    return list(rows.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--owner", type=UUID)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--rate", action="append", default=[], metavar="MODEL=RUB_PER_1000")
    args = parser.parse_args()
    root = args.directory or journal_dir(Settings())
    if not root or (args.start and args.end and args.end < args.start):
        parser.error("Check directory and inclusive UTC dates.")
    rates = {}
    try:
        for item in args.rate:
            model, amount = item.split("=", 1)
            rate = Decimal(amount)
            if not model or model in rates or not rate.is_finite() or rate < 0:
                raise ValueError
            rates[model] = rate
    except (ValueError, InvalidOperation):
        parser.error("Use one nonnegative RUB price per 1000 tokens per model.")
    try:
        rows = summarize(root, rates, args.owner, args.start, args.end)
    except (OSError, ValueError, TypeError, KeyError):
        parser.error("AI ledger is unreadable or damaged. No partial totals returned.")
    print(
        json.dumps(
            {
                "currency": "RUB",
                "rates_per_1000": {k: str(v) for k, v in rates.items()},
                "rows": rows,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
