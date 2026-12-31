# SPDX-License-Identifier: Apache-2.0
"""Keep both reports tied to the collection time of the checked-in CSVs."""

import csv
import json
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path


META_FILE = Path("pr_data_meta.json")


def write_csv_if_changed(path: Path, fields, rows) -> bool:
    """Compare the serialized rows so an unchanged collection keeps its cutoff."""
    output = StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(fields)
    writer.writerows(rows)
    content = output.getvalue().encode("utf-8")
    if path.exists() and path.read_bytes() == content:
        return False
    path.write_bytes(content)
    return True


def write_snapshot_timestamp() -> None:
    """Record a new snapshot after the collector has written both CSVs."""
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    META_FILE.write_text(json.dumps({"last_scrape": timestamp}) + "\n")


def load_metadata_timestamp() -> datetime:
    """Read the shared UTC cutoff without advancing open waits on a rerender."""
    try:
        timestamp = json.loads(META_FILE.read_text())["last_scrape"]
        cutoff = datetime.fromisoformat(timestamp)
        if cutoff.tzinfo is None:
            raise ValueError("Missing time zone")
    except (FileNotFoundError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"Missing or invalid last_scrape in {META_FILE}. "
            "Restore the metadata from the same snapshot as the CSVs."
        ) from exc
    return cutoff.astimezone(timezone.utc)
