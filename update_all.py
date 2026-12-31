#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Refresh PR data, both plots, the offline HTML report and the README table."""

import argparse
from pathlib import Path

import accumulate_piper_commits
import accumulate_pr_data
import generate_pr_links_table
import plot_pr_counts
import plot_pr_delays


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--piper-repo", type=Path, metavar="PATH",
        help="Also export Piper commits from a local google/xls checkout.",
    )
    args = parser.parse_args(argv)

    accumulate_pr_data.main([])
    plot_pr_delays.main(html="pr_delays.html")
    plot_pr_counts.main()
    generate_pr_links_table.main()
    if args.piper_repo is not None:
        accumulate_piper_commits.export_commits(args.piper_repo)


if __name__ == "__main__":
    main()
