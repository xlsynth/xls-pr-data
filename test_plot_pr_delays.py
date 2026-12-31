# SPDX-License-Identifier: Apache-2.0

import datetime
from unittest import mock

from matplotlib.axes import Axes
from matplotlib.figure import Figure
import pytz
from plot_pr_delays import effective_review_time, main

PT = pytz.timezone("America/Los_Angeles")

def test_review_request_adjustment_thurs_2am():
    # Given a review request at 2 AM on a Thursday (in Pacific Time)
    # For example, use Thursday, September 9, 2021 at 2:00 AM PT.
    review_request_time = PT.localize(datetime.datetime(2021, 9, 9, 2, 0, 0))

    # When computing the effective review time (i.e. when the latency counter starts)
    effective_time = effective_review_time(review_request_time)

    # Then we expect the effective review time to be 9 AM on the following Friday.
    # That is, Friday, September 10, 2021 at 9:00 AM PT.
    expected_time = PT.localize(datetime.datetime(2021, 9, 10, 9, 0, 0))

    # Convert the effective time to Pacific Time for comparison.
    effective_time_pt = effective_time.astimezone(PT)

    assert effective_time_pt == expected_time, (
        f"Expected effective review time to be {expected_time}, but got {effective_time_pt}"
    )

def test_review_request_no_adjustment_friday_9am():
    """A review request on Friday at 9am should remain unchanged."""
    friday_review_time = PT.localize(datetime.datetime(2021, 9, 10, 9, 0, 0))
    friday_effective_time = effective_review_time(friday_review_time)
    friday_expected_time = friday_review_time  # Expect no adjustment; remains 9:00 AM PT.
    friday_effective_time_pt = friday_effective_time.astimezone(PT)
    assert friday_effective_time_pt == friday_expected_time, (
        f"Expected effective review time to remain {friday_expected_time}, but got {friday_effective_time_pt}"
    )

def test_review_request_no_adjustment_friday_noon():
    """A review request on Friday at noon should remain unchanged."""
    friday_review_time = PT.localize(datetime.datetime(2021, 9, 10, 12, 0, 0))
    friday_effective_time = effective_review_time(friday_review_time)
    friday_expected_time = friday_review_time  # Expect no adjustment; remains noon pacific
    friday_effective_time_pt = friday_effective_time.astimezone(PT)
    assert friday_effective_time_pt == friday_expected_time, (
        f"Expected effective review time to remain {friday_expected_time}, but got {friday_effective_time_pt}"
    )

def test_review_request_after_noon_friday_kicked_to_monday():
    """A review request at 12:01pm on Friday (Pacific Time) should get bumped to Monday 9am."""
    review_request_time = PT.localize(datetime.datetime(2021, 9, 10, 12, 1, 0))

    # When computing the effective review time using effective_review_time
    effective_time = effective_review_time(review_request_time)

    # Then the effective review time should be Monday at 9:00 AM (Pacific Time)
    expected_time = PT.localize(datetime.datetime(2021, 9, 13, 9, 0, 0))
    effective_time_pt = effective_time.astimezone(PT)
    assert effective_time_pt == expected_time, (
        f"Expected effective review time to be {expected_time}, but got {effective_time_pt}"
    )

def test_review_request_after_noon_on_monday_kicked_to_tuesday():
    """A review request at 12:01pm on Monday should get bumped to Tuesday 9am."""
    review_request_time = PT.localize(datetime.datetime(2021, 9, 13, 12, 1, 0))
    effective_time = effective_review_time(review_request_time)
    expected_time = PT.localize(datetime.datetime(2021, 9, 14, 9, 0, 0))
    effective_time_pt = effective_time.astimezone(PT)
    assert effective_time_pt == expected_time, (
        f"Expected effective review time on Monday 12:01 to be {expected_time}, but got {effective_time_pt}"
    )


def test_render_monthly_delays_and_open_ages(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pr_data_meta.json").write_text('{"last_scrape":"2026-02-20T17:00:00Z"}')
    (tmp_path / "pr_data.csv").write_text(
        "pr_number,head_repo,created_at,review_requested_at,reviewing_internally_at,closed_at,is_draft\n"
        "1,xlsynth/xlsynth,,2025-12-31T17:00:00Z,,2025-12-31T17:00:00Z,false\n"
        "2,xlsynth/xlsynth,,2025-12-31T17:00:00Z,,2025-12-31T19:00:00Z,false\n"
        "3,xlsynth/xlsynth,,2026-01-30T17:00:00Z,,2026-02-01T00:30:00Z,false\n"
        "4,xlsynth/xlsynth,,2026-02-02T17:00:00Z,,2026-02-03T17:00:00Z,false\n"
        "5,xlsynth/xlsynth,,2026-02-18T17:00:00Z,,,false\n"
        "6,xlsynth/xlsynth,,2026-02-19T17:00:00Z,,,false\n"
        "7,xlsynth/xlsynth,,2026-02-19T17:00:00Z,,,true\n"
        "8,other/fork,,2026-02-19T17:00:00Z,,,false\n"
        "9,xlsynth/xlsynth,,invalid,,2026-02-19T17:00:00Z,false\n"
    )

    with mock.patch.object(Axes, "boxplot", autospec=True, side_effect=Axes.boxplot) as boxplot:
        main()

    axis = boxplot.call_args.args[0]
    assert [tick.get_text() for tick in axis.get_xticklabels()] == ["Dec", "Jan", "Feb", "Open"]
    assert {"2025", "2026"} <= {text.get_text() for text in axis.texts}
    december, january, february, still_open = axis.get_xticks()
    counts = {(text.get_position()[0], text.get_text()) for text in axis.texts}
    assert {(december, "2"), (january, "0"), (february, "2"), (still_open, "2")} <= counts
    samples = {
        call.kwargs["positions"][0]: sorted(call.args[1][0])
        for call in boxplot.call_args_list
    }
    assert samples == {december: [0, 2], february: [24, 31.5], still_open: [24, 48]}
    assert (tmp_path / "pr_delays.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_render_one_open_pr_without_draft_column(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pr_data_meta.json").write_text('{"last_scrape":"2026-02-20T17:00:00Z"}')
    (tmp_path / "pr_data.csv").write_text(
        "pr_number,head_repo,created_at,review_requested_at,reviewing_internally_at,closed_at\n"
        "1,xlsynth/xlsynth,2026-01-08T16:00:00Z,2026-01-08T17:00:00Z,,\n"
    )
    with mock.patch.object(Figure, "savefig", autospec=True, side_effect=Figure.savefig) as savefig:
        main()

    axis = savefig.call_args.args[0].axes[0]
    assert [tick.get_text() for tick in axis.get_xticklabels()] == ["Feb", "Open"]
    points = [line for line in axis.lines if line.get_marker() == "D"]
    assert len(points) == 1
    assert list(points[0].get_xdata()) == [axis.get_xticks()[-1]]
    assert list(points[0].get_ydata()) == [43 * 24]
