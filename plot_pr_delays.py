#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0

"""Plot cumulative time on Google's turn, with full-cycle medians for comparison."""

import argparse
from collections import defaultdict
from datetime import time
from io import BytesIO
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import NullLocator
import pandas as pd
import pytz

from pr_turns import FILTER_REPO, TURNS_FILE, load_turns
from report_snapshot import load_metadata_timestamp

# Global constants for allowed thresholds
BUSINESS_START = time(9, 0)          # Business start when review can begin
BUSINESS_END = time(17, 0)           # Business end
ALLOWED_MAX = time(12, 0)            # Latest allowed effective review time (inclusive)

INK = "#122D42"
MUTED = "#485F71"
GRID = "#DCE5EA"
CLOSED_EDGE, CLOSED_FILL = "#297A82", "#A0DCD8"
OPEN_EDGE, OPEN_FILL = "#B75026", "#FFBF91"


def is_business_hours(timestamp):
    """Check if a timestamp falls within business hours (9 AM - 5 PM PT, Monday-Friday)."""
    pt = pytz.timezone('America/Los_Angeles')
    dt = timestamp.astimezone(pt)
    business_start = BUSINESS_START
    business_end = BUSINESS_END

    if dt.weekday() >= 5:
        return False
    return business_start <= dt.time() <= business_end

def adjust_review_time(timestamp):
    """Return the effective review time in PT based on our policy."""
    pt = pytz.timezone('America/Los_Angeles')
    return effective_review_time(timestamp).astimezone(pt)

def bump_to_next_business_day(dt):
    """Return the next business day at 9 AM given a datetime in PT."""
    pt = pytz.timezone('America/Los_Angeles')
    next_day = dt + pd.Timedelta(days=1)
    while next_day.weekday() >= 5:  # Saturday=5, Sunday=6
        next_day += pd.Timedelta(days=1)
    return next_day.replace(hour=BUSINESS_START.hour, minute=BUSINESS_START.minute, second=0, microsecond=0)

def effective_review_time(timestamp):
    """Return the effective review request time in UTC based on policy (PT):

    For any day:
      - If before BUSINESS_START (9:00 AM) or after ALLOWED_MAX (12:00 PM),
        effective time = next business day at BUSINESS_START.
      - Otherwise, no adjustment.
    Returns time in UTC.
    """
    pt = pytz.timezone('America/Los_Angeles')
    dt_pt = timestamp.astimezone(pt)

    if dt_pt.time() < BUSINESS_START or dt_pt.time() > ALLOWED_MAX:
        effective_dt = bump_to_next_business_day(dt_pt)
    else:
        effective_dt = dt_pt

    return effective_dt.astimezone(pytz.utc)

def calculate_latency(review_time, close_time):
    """Calculate latency in hours between review request and close time using effective review time."""
    if pd.isna(review_time) or pd.isna(close_time):
        return None
    effective_time = effective_review_time(review_time)
    latency = (close_time - effective_time).total_seconds() / 3600
    return max(0, latency)  # Ensure non-negative latency


def draw_distribution(ax, position, sample, edge, fill):
    """Show matched Google-turn and full-cycle durations for the same PRs."""
    hours = [r["google_hours"] for r in sample]
    if len(hours) == 1:
        ax.plot(position, hours[0], marker="_", color=edge, markersize=14, markeredgewidth=2.7)
    elif hours:
        ax.boxplot(
            [hours], positions=[position], widths=0.58, manage_ticks=False,
            patch_artist=True,
            boxprops=dict(facecolor=fill, edgecolor=edge, linewidth=1.35),
            medianprops=dict(color=INK, linewidth=2.7, solid_capstyle="butt"),
            whiskerprops=dict(color=edge, linewidth=1.2),
            capprops=dict(color=edge, linewidth=1.2),
            flierprops=dict(marker="o", markerfacecolor="white", markeredgecolor=edge,
                            markeredgewidth=1.25, markersize=5),
        )
    if sample:
        ax.plot(position + 0.22, median(r["full_hours"] for r in sample),
                marker="D", markerfacecolor="white", markeredgecolor=INK,
                markeredgewidth=1.4, markersize=6, zorder=5)
    ax.text(position, -0.117, str(len(hours)), transform=ax.get_xaxis_transform(),
            ha="center", va="top", fontsize=10.6, color=edge)


def configure_axes(ax, months, open_position, longest_wait):
    """Label each UTC month, with a gap before the open PRs."""
    ax.set_xlim(-0.6, open_position + 0.66)
    ax.axvspan(open_position - 0.7, open_position + 0.66, color="#FFF5EB", zorder=-2)
    # Quartiles are computed in hours. An asinh axis keeps zero visible alongside long waits.
    ax.set_yscale("asinh", linear_width=6)
    ax.set_yticks(
        [0, 6, 24, 72, 168, 720, 2160, 8760],
        ["0 h", "6 h", "1 day", "3 days", "7 days", "30 days", "90 days", "1 year"],
        fontsize=11, color=MUTED,
    )
    ax.set_ylim(-0.9, max(9800, longest_wait * 1.15))
    ax.yaxis.set_minor_locator(NullLocator())
    ax.tick_params(axis="y", length=0, pad=8)
    ax.tick_params(axis="x", length=0, pad=14)
    ax.grid(axis="y", color=GRID, linewidth=0.85)
    ax.set_axisbelow(True)
    ax.spines[:].set_visible(False)
    ax.set_xticks(
        [*range(len(months)), open_position],
        [*months.strftime("%b"), "Open"], fontsize=10.9, color=INK,
    )
    ax.get_xticklabels()[-1].set(color=OPEN_EDGE, weight="bold")

    # Center each year heading over its visible months, including partial years.
    transform = ax.get_xaxis_transform()
    for year, year_months in months.groupby(months.year).items():
        start = months.get_loc(year_months[0])
        end = months.get_loc(year_months[-1])
        if start:
            ax.plot([start - 0.5] * 2, [-0.165, 1.066], color="#BBCDD5", linewidth=1,
                    transform=transform, clip_on=False)
        ax.text((start + end) / 2, 1.045, str(year), transform=transform,
                ha="center", va="bottom", color=INK, fontsize=13.5, weight="bold")
    ax.text(open_position, 1.045, "To date", transform=transform, ha="center", va="bottom",
            color=OPEN_EDGE, fontsize=12, weight="bold")
    for label, y in [("Month", -0.046), ("PRs", -0.117)]:
        ax.text(-0.01, y, label, transform=ax.transAxes, ha="right", va="top",
                color=MUTED, weight="bold", fontsize=10.8)


def median_label(sample, key):
    if not sample:
        return "—"
    hours = median(r[key] for r in sample)
    return f"{hours:.1f} h" if hours < 72 else f"{hours / 24:.1f} days"


def plot_monthly_latency(rows, as_of, output, year=None):
    """Plot monthly Google-turn distributions plus a separate open cohort."""
    closed = [r for r in rows if r["month"] != "Open"]
    open_prs = [r for r in rows if r["month"] == "Open"]
    by_month = defaultdict(list)
    for row in closed:
        by_month[row["month"]].append(row)
    report_month = as_of.strftime("%Y-%m")
    if year:
        first = f"{year}-01"
        last = min(f"{year}-12", report_month)
    else:
        first = min(by_month, default=report_month)
        last = max([report_month, *by_month])
    months = pd.period_range(first, last, freq="M")
    open_position = len(months) + 0.6

    fig = plt.figure(figsize=(max(15, 1.8 + 0.5 * len(months)), 8.6), dpi=140)
    ax = fig.add_axes([0.067, 0.205, 0.913, 0.49])
    configure_axes(ax, months, open_position, max((r["full_hours"] for r in rows), default=0))
    ticks = ax.get_xticklabels()
    for position, month in enumerate(months):
        sample = by_month[str(month)]
        if not sample:
            ticks[position].set_color("#7E929E")
        draw_distribution(ax, position, sample, CLOSED_EDGE, CLOSED_FILL)
    draw_distribution(ax, open_position, open_prs, OPEN_EDGE, OPEN_FILL)

    fig.text(0.023, 0.925, "Estimated time waiting on Google", fontsize=23, color=INK, weight="bold")
    fig.text(0.023, 0.865,
             "For each PR, we add up Google’s turns from the adjusted start to first closure. "
             "The full cycle includes both sides.",
             fontsize=13.5, color=INK)
    fig.text(0.023, 0.807,
             f"{len(closed)} closed PRs    •    {median_label(closed, 'google_hours')} median on Google’s turn"
             f"    •    {median_label(closed, 'full_hours')} median full cycle",
             fontsize=13, weight="bold", color=CLOSED_EDGE)
    fig.text(0.979, 0.807, f"{len(open_prs)} open PRs as of {as_of:%d %b %Y, %H:%M} UTC",
             ha="right", color=OPEN_EDGE, fontsize=12)
    fig.legend(
        handles=[
            Patch(facecolor=CLOSED_FILL, edgecolor=CLOSED_EDGE, label="Middle 50%"),
            Line2D([], [], color=INK, linewidth=2.7, label="Median"),
            Line2D([], [], marker="D", markerfacecolor="white", color=INK,
                   linestyle="none", markersize=6, label="Full cycle median"),
            Line2D([], [], marker="o", markerfacecolor="white", color=CLOSED_EDGE,
                   linestyle="none", markersize=5, label="Outlier"),
            Patch(facecolor=OPEN_FILL, edgecolor=OPEN_EDGE, label="Still open"),
        ],
        loc="center right", bbox_to_anchor=(0.986, 0.937), frameon=False, ncol=5,
        fontsize=11, labelcolor=INK, handlelength=1.3, handletextpad=0.55, columnspacing=1.25,
    )
    fig.add_artist(Line2D([0.023, 0.98], [0.108, 0.108], linewidth=0.9, color=GRID,
                          transform=fig.transFigure))
    fig.text(0.023, 0.072,
             "The clock starts at the first review request. We fall back to the ready-for-review time, then to the PR’s opening time.",
             fontsize=12, color=INK)
    fig.text(0.023, 0.042,
             "Starts before 9 am or after noon Pacific move to 9 am the next weekday. Nights and weekends count once the clock starts.",
             fontsize=12, color=INK)
    fig.text(0.023, 0.012, f"{FILTER_REPO} → google/xls    •    Non-draft PRs by UTC month of first closure, "
             "with or without a merge.", fontsize=11.5, color=MUTED)
    fig.text(0.979, 0.012, "The vertical scale compresses long waits.",
             ha="right", fontsize=11.5, color=MUTED)
    fig.savefig(output)
    plt.close(fig)


def turn_segments(history, start, end):
    """Clip turns to the measurement window, adjusting only the first start."""
    segments = []
    for i, (at, side) in enumerate(history):
        until = pd.Timestamp(history[i + 1][0]) if i + 1 < len(history) else end
        seconds = (min(end, until) - max(start, pd.Timestamp(at))).total_seconds()
        if seconds > 0:
            segments.append((side, seconds))
    return segments


def load_samples(as_of):
    df = pd.read_csv("pr_data.csv")
    df = df[df["head_repo"] == FILTER_REPO]
    if "is_draft" in df:
        draft = df["is_draft"].fillna(False).astype(str).str.lower().str.strip()
        yes = {"1", "true", "t", "yes", "y"}
        if not draft.isin(yes | {"", "0", "false", "f", "no", "n", "none", "null"}).all():
            raise ValueError("Unexpected is_draft value in pr_data.csv")
        df = df[~draft.isin(yes)]
    histories = load_turns()
    rows = []
    for pr in df.itertuples():
        requested = pd.to_datetime(pr.review_requested_at, utc=True, errors="coerce")
        if pd.isna(requested):
            raise ValueError(f"Missing or invalid review start for PR #{pr.pr_number}. "
                             "Run accumulate_pr_data.py to refresh the report.")
        history = histories.get(pr.pr_number)
        if not history or pd.Timestamp(history[0][0]) != requested:
            raise ValueError(f"Missing or stale {TURNS_FILE} history for PR #{pr.pr_number}. "
                             "Run accumulate_pr_data.py to refresh the report.")
        is_open = pd.isna(pr.closed_at)
        end = as_of if is_open else pd.to_datetime(pr.closed_at, utc=True)
        start = effective_review_time(requested)
        segments = turn_segments(history, start, end)
        rows.append(dict(
            number=pr.pr_number, month="Open" if is_open else end.strftime("%Y-%m"),
            start=start.isoformat(), end=end.isoformat(), segments=segments,
            google_hours=sum(seconds for side, seconds in segments if side == "google") / 3600,
            full_hours=max(0, (end - start).total_seconds()) / 3600,
        ))
    return rows


def main(html=None, as_of=None):
    as_of = pd.to_datetime(as_of or load_metadata_timestamp(), utc=True)
    rows = load_samples(as_of)
    plot_monthly_latency(rows, as_of, "pr_delays.png")
    print(f"Plotted {len(rows)} PRs in pr_delays.png")
    if html:
        from turn_report import write_turn_report

        reports = {"All years": Path("pr_delays.png").read_bytes()}
        for year in sorted({r["month"][:4] for r in rows if r["month"] != "Open"}):
            subset = [r for r in rows if r["month"].startswith(year) or r["month"] == "Open"]
            png = BytesIO()
            plot_monthly_latency(subset, as_of, png, year=year)
            reports[year] = png.getvalue()
        write_turn_report(html, reports, rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", metavar="FILE", help="Also write an offline report with year and PR selectors.")
    parser.add_argument("--as-of", help="UTC report timestamp for reproducing a snapshot.")
    main(**vars(parser.parse_args()))
