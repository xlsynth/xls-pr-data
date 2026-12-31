# SPDX-License-Identifier: Apache-2.0
"""Read and write the ownership changes used by the monthly latency report."""

import csv
from pathlib import Path

from report_snapshot import write_csv_if_changed


FILTER_REPO = "xlsynth/xlsynth"
TURNS_FILE = Path("pr_turns.csv")


def load_turns():
    """Index each PR's chronological (UTC start, side) pairs by PR number."""
    histories = {}
    if TURNS_FILE.exists():
        with TURNS_FILE.open(newline="") as f:
            for row in csv.DictReader(f):
                number = int(row["pr_number"])
                start, side = row["started_at"], row["side"]
                turns = histories.setdefault(number, [])
                if side not in ("google", "xlsynth", "unknown") or (turns and start <= turns[-1][0]):
                    raise ValueError(f"Invalid turn history in {TURNS_FILE} for PR #{number}")
                turns.append((start, side))
    return histories


def save_turns(histories) -> bool:
    rows = (
        (number, start, side)
        for number in sorted(histories, reverse=True)
        for start, side in histories[number]
    )
    return write_csv_if_changed(TURNS_FILE, ["pr_number", "started_at", "side"], rows)
