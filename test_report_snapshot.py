# SPDX-License-Identifier: Apache-2.0

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

import plot_pr_counts
from report_snapshot import META_FILE, load_metadata_timestamp, write_snapshot_timestamp


def test_snapshot_round_trip(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with patch("report_snapshot.datetime") as clock:
        clock.now.return_value = datetime(2026, 2, 20, 17, 0, 1, 123456, tzinfo=timezone.utc)
        write_snapshot_timestamp()
    assert META_FILE.read_text() == '{"last_scrape": "2026-02-20T17:00:01Z"}\n'
    assert load_metadata_timestamp() == datetime(2026, 2, 20, 17, 0, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("contents", [
    None, "{", "{}", '{"last_scrape":null}', '{"last_scrape":"2026-02-20T17:00:00"}',
])
def test_no_wall_clock_fallback(tmp_path, monkeypatch, contents):
    monkeypatch.chdir(tmp_path)
    if contents is not None:
        META_FILE.write_text(contents)
    with pytest.raises(ValueError, match="last_scrape in pr_data_meta.json"):
        load_metadata_timestamp()


def test_count_plot_uses_snapshot_in_utc(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    META_FILE.write_text('{"last_scrape":"2026-02-20T09:00:00-08:00"}')
    (tmp_path / "pr_data.csv").write_text(
        "head_repo,created_at\nxlsynth/xlsynth,2026-01-01T12:00:00Z\n"
    )
    with patch.object(plot_pr_counts, "make_plot") as render:
        plot_pr_counts.main()
    timestamp = render.call_args.args[1]
    assert timestamp.isoformat() == "2026-02-20T17:00:00+00:00"
