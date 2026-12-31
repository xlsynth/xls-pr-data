# SPDX-License-Identifier: Apache-2.0

import csv
from unittest import mock

import accumulate_pr_data as collector
from accumulate_pr_data import get_turn_state, iter_turn_states
from pr_turns import load_turns, save_turns


def at(minute):
    return f"2026-01-01T17:{minute:02d}:00Z"


def event(minute, name, login, **fields):
    return {
        "created_at": at(minute),
        "event": name,
        "actor": {"login": login},
        **fields,
    }


def test_replay_tracks_handoffs_and_blocking_feedback():
    events = [
        event(1, "review_requested", "google", requested_reviewer={"login": "reviewer"}),
        event(2, "commented", "reviewer"),
        event(3, "committed", "author"),
        event(4, "review_requested", "google", requested_reviewer={"login": "reviewer"}),
        event(5, "review_thread_resolved", "reviewer"),
        event(6, "reviewed", "reviewer", state="CHANGES_REQUESTED"),
        event(7, "pull_request_review_comment", "author"),
        event(8, "review_submitted", "reviewer", state="APPROVED"),
    ]
    members = {"google": False, "reviewer": False}
    states = list(iter_turn_states(iter(events), "author", members))
    assert [s[0] for s in states] == [e["created_at"] for e in events]
    assert [s[1] for s in states] == [True, False, False, False, True, False, True, True]
    assert states[4][2:] == ("google", events[3]["created_at"])
    assert states[-1][1:] == get_turn_state(events, "author", members)


def test_replay_ignores_untimed_events_and_preserves_tie_order():
    events = [
        {"event": "reviewed", "actor": {"login": "reviewer"}},
        event(1, "commented", "reviewer"),
        event(1, "commented", "author"),
        event(2, "labeled", "reviewer"),
    ]
    states = list(iter_turn_states(events, "author", {"reviewer": False}))
    assert [s[1] for s in states] == [False, True]
    assert states[-1][2:] == ("author", events[2]["created_at"])
    assert get_turn_state([], "author", {}) == (None, None, None)


def test_turn_history_seeds_from_earlier_events_and_collapses_ties():
    record = {"pr_number": 1, "review_requested_at": at(3), "closed_at": None}
    events = [
        event(1, "committed", "author"),
        event(2, "commented", "reviewer"),
        event(4, "commented", "author"),
        event(4, "commented", "reviewer"),
        event(5, "commented", "author"),
        event(6, "committed", "author"),
    ]
    histories = {}
    collector.record_turns(record, events, "author", {"reviewer": False}, histories)
    assert histories == {1: [(at(3), "xlsynth"), (at(5), "google")]}
    assert record["is_googles_turn"] is True
    assert record["last_relevant_at"] == at(6)


def test_closed_pr_collects_full_history_until_first_closure():
    pr = {"number": 1, "created_at": at(0), "closed_at": at(6),
          "head": {"repo": {"full_name": "xlsynth/xlsynth"}}, "user": {"login": "author"}}
    timeline = [event(1, "review_requested", "author"), event(3, "closed", "author"),
                event(4, "reopened", "author"), event(5, "commented", "author")]
    comments = [event(2, "pull_request_review_comment", "reviewer")]
    histories = {}
    with mock.patch.object(collector, "fetch_timeline_events", return_value=timeline), \
         mock.patch.object(collector, "fetch_supplemental_turn_events", return_value=comments) as fetch:
        record = collector.process_pr(pr, {"reviewer": False}, histories=histories)
    fetch.assert_called_once_with(1, reviews_only=False)
    assert record["closed_at"] == at(3)
    assert record["is_googles_turn"] is None
    assert histories == {1: [(at(1), "google"), (at(2), "xlsynth")]}


def test_collector_reuses_and_repairs_history_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["accumulate_pr_data.py"])
    base = {"created_at": at(0), "updated_at": at(7), "user": {"login": "author"},
            "head": {"repo": {"full_name": "xlsynth/xlsynth"}}}
    prs = [dict(base, number=1, closed_at=at(6)), dict(base, number=2)]
    monkeypatch.setattr(collector, "fetch_prs", lambda _: prs)
    fetch = mock.Mock(return_value=[event(1, "review_requested", "author")])
    monkeypatch.setattr(collector, "fetch_all_events", fetch)
    collector.main()
    assert load_turns() == {1: [(at(1), "google")], 2: [(at(1), "google")]}

    fetch.reset_mock()
    collector.main()
    fetch.assert_not_called()

    # Missing closed history is restored using the original cached start.
    save_turns({2: [(at(1), "google")]})
    fetch.return_value = [event(3, "committed", "author")]
    collector.main()
    assert fetch.call_count == 1 and fetch.call_args.args[0] == 1
    assert load_turns()[1] == [(at(1), "unknown"), (at(3), "google")]

    prs[1].update(updated_at=at(8), draft=True)
    collector.main()
    assert set(load_turns()) == {1}
    with (tmp_path / "pr_data.csv").open() as f:
        closed, draft = csv.DictReader(f)
    assert closed["review_requested_at"] == at(1)
    assert draft["is_draft"] == "True" and draft["is_googles_turn"] == ""
