# SPDX-License-Identifier: Apache-2.0
"""Regression tests for collecting and replaying a complete report snapshot."""

import csv
from pathlib import Path
from unittest.mock import Mock

import pytest

import accumulate_pr_data as collector
from pr_turns import TURNS_FILE, load_turns
from report_snapshot import META_FILE


def at(hour):
    return f"2026-01-05T{hour:02d}:00:00Z"


def pr(number, **overrides):
    return {
        "number": number, "created_at": at(1), "updated_at": at(10),
        "head": {"repo": {"full_name": "xlsynth/xlsynth"}},
        "user": {"login": "author"}, **overrides,
    }


def event(name, hour, who="author", **fields):
    return {"event": name, "created_at": at(hour), "actor": {"login": who}, **fields}


def test_limited_run_is_read_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fetch = Mock(return_value=[pr(1), pr(2)])
    monkeypatch.setattr(collector, "fetch_prs", fetch)
    monkeypatch.setattr(collector, "fetch_all_events", lambda *args, **kwargs: [])
    collector.main(["--max-pages", "1"])
    assert not list(tmp_path.iterdir())

    collector.main([])
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    assert set(before) == {tmp_path / name for name in ("pr_data.csv", "pr_turns.csv", "pr_data_meta.json")}
    fetch.return_value = [pr(1, updated_at=at(11), draft=True)]
    collector.main(["--max-pages", "1"])
    fetch.assert_called_with(1)
    assert before == {p: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(SystemExit):
        collector.main(["--max-pages", "0"])


def test_snapshot_only_advances_with_data_or_turns(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fetch = Mock(return_value=[pr(1)])
    monkeypatch.setattr(collector, "fetch_prs", fetch)
    monkeypatch.setattr(collector, "fetch_all_events", lambda *args, **kwargs: [])
    collector.main([])
    cutoff = '{"last_scrape":"2026-01-05T12:00:00Z"}\n'
    META_FILE.write_text(cutoff)
    collector.main([])
    assert META_FILE.read_text() == cutoff

    TURNS_FILE.unlink()
    collector.main([])
    assert META_FILE.read_text() != cutoff
    assert load_turns() == {1: [(at(1), "google")]}

    META_FILE.write_text(cutoff)
    fetch.return_value = [pr(1, updated_at=at(11))]
    collector.main([])
    assert META_FILE.read_text() != cutoff


def test_opening_handoff_includes_wait_for_first_response(monkeypatch):
    events = [event("review_submitted", 6, "reviewer", state="COMMENTED")]
    monkeypatch.setattr(collector, "fetch_all_events", lambda *args, **kwargs: events)
    histories = {}
    row = collector.process_pr(pr(1), {"reviewer": False}, histories=histories)
    assert row["review_requested_at"] == at(1)
    assert histories[1] == [(at(1), "google"), (at(6), "xlsynth")]
    assert row["is_googles_turn"] is False


def test_repair_missing_closed_starts_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("pr_data.csv").write_text(
        "pr_number,head_repo,created_at,review_requested_at,closed_at,is_draft\n"
        + "".join(f"{n},xlsynth/xlsynth,{at(1)},{start},{at(8)},False\n"
                  for n, start in enumerate(["", "invalid", "", ""], 1))
    )
    # The latest closure may be later than the one in the historical cache.
    prs = [pr(n, closed_at=at(10), draft=(n == 4)) for n in range(1, 5)]
    monkeypatch.setattr(collector, "fetch_prs", lambda _: prs)
    events = {
        1: [event("review_submitted", 7, "reviewer", state="APPROVED"), event("review_requested", 9)],
        2: [event("ready_for_review", 3), event("review_submitted", 7, "reviewer", state="APPROVED")],
        3: [event("ready_for_review", 3), event("review_requested", 4)],
        4: [],
    }
    fetch = Mock(side_effect=lambda n, **kwargs: events[n])
    monkeypatch.setattr(collector, "fetch_all_events", fetch)
    collector.main([])
    with Path("pr_data.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert [r["review_requested_at"] for r in rows] == [at(1), at(3), at(4), ""]
    assert {r["closed_at"] for r in rows} == {at(8)}
    assert rows[-1]["is_draft"] == "True"
    assert load_turns() == {1: [(at(1), "google")], 2: [(at(3), "google")], 3: [(at(4), "google")]}
    fetch.reset_mock()
    collector.main([])
    fetch.assert_not_called()
