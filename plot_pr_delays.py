#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0

from datetime import time

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import NullLocator
import pandas as pd
import pytz

from plot_pr_counts import FILTER_REPO, load_metadata_timestamp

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


def draw_distribution(ax, position, hours, edge, fill):
    """Leave empty months blank and show a single observation as a diamond."""
    if len(hours) == 1:
        ax.plot(position, hours[0], marker="D", color=edge, markersize=5.5)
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
    ax.text(open_position, 1.045, "Age", transform=transform, ha="center", va="bottom",
            color=OPEN_EDGE, fontsize=12, weight="bold")
    for label, y in [("Month", -0.046), ("PRs", -0.117)]:
        ax.text(-0.01, y, label, transform=ax.transAxes, ha="right", va="top",
                color=MUTED, weight="bold", fontsize=10.8)


def plot_monthly_latency(df, as_of):
    """Group completed waits by UTC close month and show open ages separately."""
    closed = df[df["closed_at"].notna()]
    open_hours = df.loc[df["closed_at"].isna(), "latency"].tolist()
    by_month = closed.groupby(closed["closed_at"].dt.strftime("%Y-%m"))["latency"].agg(list)
    report_month = as_of.strftime("%Y-%m")
    first = min(by_month.index, default=report_month)
    last = max([report_month, *by_month.index])
    months = pd.period_range(first, last, freq="M")
    open_position = len(months) + 0.6

    fig = plt.figure(figsize=(max(15, 1.8 + 0.5 * len(months)), 8.4), dpi=140)
    ax = fig.add_axes([0.067, 0.205, 0.913, 0.505])
    configure_axes(ax, months, open_position, df["latency"].max())
    ticks = ax.get_xticklabels()
    for position, month in enumerate(months):
        hours = by_month.get(str(month), [])
        if not hours:
            ticks[position].set_color("#7E929E")
        draw_distribution(ax, position, hours, CLOSED_EDGE, CLOSED_FILL)
    draw_distribution(ax, open_position, open_hours, OPEN_EDGE, OPEN_FILL)

    fig.text(0.023, 0.925, "PR latency by month of closure", fontsize=24, color=INK, weight="bold")
    fig.text(0.023, 0.864,
             "Time from the adjusted first review request to first closure, with or without a merge. "
             "All review rounds and author revisions count.",
             fontsize=14, color=INK)
    fig.text(0.023, 0.813,
             f"{FILTER_REPO}    •    {len(closed)} closed PRs by UTC month    •    "
             f"{len(open_hours)} open PRs measured through the report time    •    Drafts excluded",
             fontsize=12, color=MUTED)
    fig.text(0.979, 0.813, f"As of {as_of:%d %b %Y, %H:%M} UTC", ha="right", color=MUTED, fontsize=12)
    fig.legend(
        handles=[
            Patch(facecolor=CLOSED_FILL, edgecolor=CLOSED_EDGE, label="Middle 50%"),
            Line2D([], [], color=INK, linewidth=2.7, label="Median"),
            Line2D([], [], marker="o", markerfacecolor="white", color=CLOSED_EDGE,
                   linestyle="none", markersize=5, label="Outlier"),
            Line2D([], [], marker="D", color=CLOSED_EDGE, linestyle="none", markersize=5, label="One PR"),
            Patch(facecolor=OPEN_FILL, edgecolor=OPEN_EDGE, label="Still open"),
        ],
        loc="center right", bbox_to_anchor=(0.986, 0.937), frameon=False, ncol=5,
        fontsize=11, labelcolor=INK, handlelength=1.3, handletextpad=0.55, columnspacing=1.45,
    )
    fig.add_artist(Line2D([0.023, 0.98], [0.094, 0.094], linewidth=0.9, color=GRID,
                          transform=fig.transFigure))
    fig.text(0.023, 0.055,
             "Starts before 9 am or after noon Pacific move to 9 am the next weekday. "
             "Once the clock starts, nights and weekends count.",
             fontsize=12, color=INK)
    fig.text(0.023, 0.018,
             "If the request is missing, we try “ready for review”, then the first review, then PR creation.",
             fontsize=12, color=MUTED)
    fig.text(0.979, 0.018, "The vertical scale compresses long waits.",
             ha="right", fontsize=12, color=MUTED)
    fig.savefig("pr_delays.png")
    plt.close(fig)


def main():
    # Read CSV data
    df = pd.read_csv('pr_data.csv')
    as_of = pd.to_datetime(load_metadata_timestamp(), utc=True)

    # Filter for PRs from xlsynth/xlsynth
    df = df[df['head_repo'] == FILTER_REPO]

    # Exclude draft PRs from latency reporting/plotting.
    if 'is_draft' not in df.columns:
        df['is_draft'] = False
    else:
        def _parse_is_draft(value):
            if pd.isna(value):
                return False
            text = str(value).strip().lower()
            if text in ("1", "true", "t", "yes", "y"):
                return True
            if text in ("", "0", "false", "f", "no", "n", "none", "null"):
                return False
            raise ValueError(f"Unexpected is_draft value: {value!r}")

        df['is_draft'] = df['is_draft'].apply(_parse_is_draft)
    df = df.loc[~df['is_draft']].copy()

    # Parse dates
    for col in ['review_requested_at', 'closed_at']:
        df[col] = pd.to_datetime(df[col], format='ISO8601', errors='coerce', utc=True)

    # Keep missing close dates intact so open PRs stay out of the monthly boxes.
    end_times = df['closed_at'].fillna(as_of)
    df['latency'] = [calculate_latency(start, end)
                     for start, end in zip(df['review_requested_at'], end_times)]

    # Identify open PRs (those with missing 'closed_at')
    open_prs = df[df['closed_at'].isna()]
    open_pr_count = len(open_prs)
    pt = pytz.timezone('America/Los_Angeles')
    if open_pr_count > 0:
        print("\nOpen PRs and their current latency:")
        print("-" * 80)
        for idx, row in open_prs.iterrows():
            latency = row['latency']
            latency_str = f"{latency:.2f} hours" if pd.notna(latency) else "N/A"

            # Calculate raw latency for comparison
            if not pd.isna(row['review_requested_at']):
                raw_latency = (as_of - row['review_requested_at']).total_seconds() / 3600
                adjusted_time = adjust_review_time(row['review_requested_at'])
                time_diff = (adjusted_time - row['review_requested_at']).total_seconds() / 3600

                if time_diff > 1:  # Only show if adjustment made more than 1 hour difference
                    original_pt = row['review_requested_at'].astimezone(pt)
                    adjusted_pt = adjusted_time.astimezone(pt)

                    print(f"PR #{row['pr_number']}:")
                    print(f"  Review requested: {original_pt.strftime('%A, %Y-%m-%d %H:%M:%S %Z')}")
                    print(f"  Business hours start: {adjusted_pt.strftime('%A, %Y-%m-%d %H:%M:%S %Z')}")
                    print(f"  Unadjusted latency: {raw_latency:.2f} hours")
                    print(f"  Business-hours adjusted latency: {latency:.2f} hours")
                    print(f"  Time adjustment: {time_diff:.2f} hours")
                    print("-" * 80)
                else:
                    print(f"PR #{row['pr_number']}: {latency_str}")
            else:
                print(f"PR #{row['pr_number']}: {latency_str}")
    else:
        print("No open PRs found.")

    # Filter out None latencies
    df = df[df['latency'].notna()]

    # Print closed PRs with significant business hours adjustments
    print("\nClosed PRs with significant business hours adjustments:")
    print("-" * 80)
    for idx, row in df[df['closed_at'].notna()].iterrows():
        if not pd.isna(row['review_requested_at']):
            adjusted_time = adjust_review_time(row['review_requested_at'])
            time_diff = (adjusted_time - row['review_requested_at']).total_seconds() / 3600

            if time_diff > 1:  # Only show if adjustment made more than 1 hour difference
                raw_latency = (row['closed_at'] - row['review_requested_at']).total_seconds() / 3600
                original_pt = row['review_requested_at'].astimezone(pt)
                adjusted_pt = adjusted_time.astimezone(pt)

                print(f"PR #{row['pr_number']}:")
                print(f"  Review requested: {original_pt.strftime('%A, %Y-%m-%d %H:%M:%S %Z')}")
                print(f"  Business hours start: {adjusted_pt.strftime('%A, %Y-%m-%d %H:%M:%S %Z')}")
                print(f"  Unadjusted latency: {raw_latency:.2f} hours")
                print(f"  Business-hours adjusted latency: {row['latency']:.2f} hours")
                print(f"  Time adjustment: {time_diff:.2f} hours")
                print("-" * 80)

    plot_monthly_latency(df, as_of)
    print("Plot saved as pr_delays.png")

if __name__ == '__main__':
    main()
