#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
import logging
import argparse

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')

import requests
import csv
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from pr_turns import FILTER_REPO, load_turns, save_turns
from report_snapshot import META_FILE, write_csv_if_changed, write_snapshot_timestamp

def parse_bool_field(raw_value):
    if raw_value is None:
        return False
    text = str(raw_value).strip().lower()
    if text in ("1", "true", "t", "yes", "y"):
        return True
    if text in ("", "0", "false", "f", "no", "n", "none", "null"):
        return False
    raise ValueError(f"Unexpected boolean value: {raw_value!r}")


def parse_optional_bool_field(raw_value):
    if raw_value is None:
        return None
    text = str(raw_value).strip().lower()
    if text in ("1", "true", "t", "yes", "y"):
        return True
    if text in ("0", "false", "f", "no", "n"):
        return False
    if text in ("", "none", "null"):
        return None
    raise ValueError(f"Unexpected optional boolean value: {raw_value!r}")


def github_get(url, headers):
    max_retries = 3
    for attempt in range(max_retries + 1):
        response = requests.get(url, headers=headers)
        if response.status_code not in (403, 429):
            return response

        retry_after = response.headers.get("Retry-After", "")
        reset = response.headers.get("X-RateLimit-Reset", "")
        exhausted = response.headers.get("X-RateLimit-Remaining") == "0"
        if retry_after.isdecimal():
            delay = int(retry_after)
        elif exhausted and reset.isdecimal():
            delay = max(1, int(reset) - int(time.time()) + 1)
        elif response.status_code == 429 or exhausted or "rate limit" in response.text.lower():
            # GitHub recommends at least a minute for a secondary limit without a reset time.
            delay = 60 * 2**attempt
        else:
            return response

        if attempt == max_retries:
            logging.error("GitHub still rate-limited %s after %d retries.", url, max_retries)
            response.raise_for_status()
        logging.warning("GitHub rate-limited %s (HTTP %d). Retrying in %d seconds.",
                        url, response.status_code, delay)
        time.sleep(delay)


def fetch_prs(max_pages=None):
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        logging.error("Please set GITHUB_TOKEN environment variable.")
        sys.exit(1)

    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }
    url = "https://api.github.com/repos/google/xls/pulls?state=all&per_page=100"
    prs = fetch_paginated_json(url, headers, max_pages)
    logging.info(f"Fetched {len(prs)} PRs in total.")
    return prs


def fetch_timeline_events(pr_number):
    token = os.environ.get("GITHUB_TOKEN")
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.mockingbird-preview+json",
    }
    url = f"https://api.github.com/repos/google/xls/issues/{pr_number}/timeline?per_page=100"
    return fetch_paginated_json(url, headers)


def fetch_paginated_json(url, headers, max_pages=None):
    items = []
    origin = urlsplit(url)[:2]
    page = 1
    while True:
        response = github_get(url, headers)
        if response.status_code == 403:
            logging.error("GitHub denied %s (rate limit remaining=%s, reset=%s).",
                          url, response.headers.get("X-RateLimit-Remaining"),
                          response.headers.get("X-RateLimit-Reset"))
        response.raise_for_status()
        items.extend(response.json())
        next_url = response.links.get("next", {}).get("url")
        if not next_url or (max_pages is not None and page >= max_pages):
            break
        url = urljoin(url, next_url)
        if urlsplit(url)[:2] != origin:
            raise ValueError("GitHub pagination link changed origin")
        page += 1
    return items


def fetch_supplemental_turn_events(pr_number, *, reviews_only=False):
    token = os.environ.get("GITHUB_TOKEN")
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }
    base = "https://api.github.com/repos/google/xls"
    events = []

    reviews_url = f"{base}/pulls/{pr_number}/reviews?per_page=100"
    for review in fetch_paginated_json(reviews_url, headers):
        submitted_at = review.get("submitted_at")
        if not submitted_at:
            continue
        events.append(
            {
                "event": "review_submitted",
                "created_at": submitted_at,
                "user": review.get("user"),
                "state": review.get("state"),
            }
        )

    if reviews_only:
        return events

    review_comments_url = f"{base}/pulls/{pr_number}/comments?per_page=100"
    for comment in fetch_paginated_json(review_comments_url, headers):
        created_at = comment.get("created_at")
        if not created_at:
            continue
        events.append(
            {
                "event": "pull_request_review_comment",
                "created_at": created_at,
                "user": comment.get("user"),
            }
        )

    issue_comments_url = f"{base}/issues/{pr_number}/comments?per_page=100"
    for comment in fetch_paginated_json(issue_comments_url, headers):
        created_at = comment.get("created_at")
        if not created_at:
            continue
        events.append(
            {
                "event": "commented",
                "created_at": created_at,
                "user": comment.get("user"),
            }
        )

    commits_url = f"{base}/pulls/{pr_number}/commits?per_page=100"
    for commit in fetch_paginated_json(commits_url, headers):
        commit_info = commit.get("commit") or {}
        committer_info = commit_info.get("committer") or {}
        created_at = committer_info.get("date")
        if not created_at:
            continue
        actor = commit.get("author") or commit.get("committer")
        events.append(
            {
                "event": "committed",
                "created_at": created_at,
                "actor": actor,
                "user": actor,
            }
        )

    return events


def fetch_all_events(pr_number, *, is_draft=False, is_closed=False, include_turns=False):
    timeline_events = fetch_timeline_events(pr_number)
    # Closed PRs outside the latency report only need reviews to infer the start.
    supplemental_events = [] if is_draft else fetch_supplemental_turn_events(
        pr_number, reviews_only=is_closed and not include_turns
    )

    # Keep distinct replies and approvals even when they share a timestamp.
    def event_key(event):
        return (event.get("event"), event.get("created_at"), extract_actor_login(event), event.get("state"))

    existing_keys = {event_key(event) for event in timeline_events if event.get("created_at")}
    merged = list(timeline_events)
    for event in supplemental_events:
        key = event_key(event)
        if key in existing_keys:
            continue
        merged.append(event)
        existing_keys.add(key)

    return sorted(merged, key=lambda event: parse_utc_time(event.get("created_at")) or datetime.max)


def is_xlsynth_org_member(login: str, membership_cache: Dict[str, Optional[bool]]) -> Optional[bool]:
    if not login:
        return False
    if login in membership_cache:
        return membership_cache[login]

    token = os.environ.get("GITHUB_TOKEN")
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }
    url = f"https://api.github.com/orgs/xlsynth/members/{login}"
    response = github_get(url, headers)
    if response.status_code == 204:
        membership_cache[login] = True
        return True
    if response.status_code == 404:
        membership_cache[login] = False
        return False
    if response.status_code == 403:
        # xlsynth org may forbid classic PAT membership checks.
        membership_cache[login] = None
        return None
    logging.warning(
        "Could not determine xlsynth org membership for '%s' (status=%s).",
        login,
        response.status_code,
    )
    membership_cache[login] = None
    return None


def classify_google_side_actor(
    login: str,
    membership_cache: Dict[str, Optional[bool]],
    pr_author_login: str,
) -> bool:
    # Treat PR author as xlsynth side; this keeps author updates on xlsynth-origin
    # PRs from being misclassified when org membership APIs are unavailable.
    if pr_author_login and login == pr_author_login:
        return False
    # Policy: anybody not in xlsynth org is considered Google-side.
    membership = is_xlsynth_org_member(login, membership_cache)
    return membership is not True


def extract_actor_login(event: dict) -> Optional[str]:
    for key in ("actor", "user", "author", "committer"):
        login = (event.get(key) or {}).get("login")
        if login:
            return login
    return None


def parse_utc_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def event_is_feedback(event_name: str) -> bool:
    return event_name in {
        "review_submitted",
        "reviewed",
        "commented",
        "pull_request_review_comment",
    }


def event_is_approval_review(event: dict) -> bool:
    event_name = event.get("event", "")
    if event_name not in {"review_submitted", "reviewed"}:
        return False
    state = (event.get("state") or "").lower()
    return state == "approved"


def event_is_resolution(event_name: str) -> bool:
    return event_name in {
        "resolved",
        "review_thread_resolved",
    }


def event_is_author_response(event_name: str) -> bool:
    return event_name in {
        "commented",
        "review_submitted",
        "reviewed",
        "pull_request_review_comment",
        "review_requested",
        "ready_for_review",
    }


def event_updates_turn_owner(event_name: str) -> bool:
    return event_name in {
        "review_submitted",
        "reviewed",
        "commented",
        "pull_request_review_comment",
        "committed",
        "review_requested",
        "review_request_removed",
        "ready_for_review",
        "converted_to_draft",
        "head_ref_force_pushed",
    }


def iter_turn_states(
    events: Iterable[dict],
    pr_author_login: str,
    membership_cache: Dict[str, Optional[bool]],
) -> Iterable[Tuple[str, Optional[bool], Optional[str], Optional[str]]]:
    """Yield event time, turn and last actor/time for events in chronological order."""
    unresolved_feedback = 0
    last_actor = last_at = None
    # A resolution can reveal the turn assigned by the last action, even
    # though the resolution itself does not change the last actor.
    assigned_to_google = None

    for event in events:
        name = event.get("event", "")
        if parse_utc_time(event.get("created_at")) is None:
            continue
        if event_is_resolution(name):
            unresolved_feedback = max(0, unresolved_feedback - 1)
        elif event_updates_turn_owner(name):
            actor = extract_actor_login(event)
            if not actor:
                continue
            last_actor, last_at = actor, event["created_at"]
            reviewer = (event.get("requested_reviewer") or {}).get("login") if name == "review_requested" else None
            if event_is_approval_review(event):
                unresolved_feedback = 0
                assigned_to_google = True
            elif reviewer:
                # A request assigns work to the reviewer, including handoffs
                # within the same side. Keep the requester as the last actor.
                assigned_to_google = classify_google_side_actor(reviewer, membership_cache, pr_author_login)
            else:
                actor_is_google = classify_google_side_actor(actor, membership_cache, pr_author_login)
                assigned_to_google = not actor_is_google
                if actor_is_google and event_is_feedback(name):
                    unresolved_feedback += 1

            # Only a reviewer-visible reply clears prior feedback. Branch
            # updates alone leave the author responsible for responding.
            if actor == pr_author_login and event_is_author_response(name):
                unresolved_feedback = 0
        else:
            continue

        is_googles_turn = False if unresolved_feedback else assigned_to_google
        yield event["created_at"], is_googles_turn, last_actor, last_at


def get_turn_state(
    events: Iterable[dict],
    pr_author_login: str,
    membership_cache: Dict[str, Optional[bool]],
) -> Tuple[Optional[bool], Optional[str], Optional[str]]:
    state = (None, None, None)
    for _, turn, actor, at in iter_turn_states(events, pr_author_login, membership_cache):
        state = (turn, actor, at)
    return state


def needs_history(record):
    return (record["head_repo"] == FILTER_REPO and not record["is_draft"]
            and bool(record["review_requested_at"]))


def record_turns(record, events, author, membership_cache, histories):
    """Seed the first turn from earlier activity and save changes until first close."""
    start, stop = record["review_requested_at"], record["closed_at"]
    # Events with the same timestamp have no elapsed time between them. Keep
    # their final state, including any events before the recorded review start.
    # Opening a non-draft PR is an author handoff when no request or ready
    # event was recorded. Explicit activity at the same time takes precedence.
    at_open = start == record.get("created_at")
    changes = {start: "google" if at_open else "unknown"}
    sides = {True: "google", False: "xlsynth", None: "unknown"}
    if not stop:
        record.update(is_googles_turn=True if at_open else None,
                      last_relevant_actor=None, last_relevant_at=None)
    for at, turn, actor, actor_at in iter_turn_states(events, author, membership_cache):
        if stop and at >= stop:
            break
        changes[max(at, start)] = sides[turn]
        if not stop:
            record.update(is_googles_turn=turn, last_relevant_actor=actor, last_relevant_at=actor_at)

    history = []
    for at, side in changes.items():
        if not history or side != history[-1][1]:
            history.append((at, side))
    histories[int(record["pr_number"])] = history


def process_pr(pr, membership_cache=None, *, histories=None, first_closed_at=None):
    if membership_cache is None:
        membership_cache = {}

    pr_number = pr["number"]
    created_at = pr["created_at"]
    pr_updated_at = pr.get("updated_at")
    is_draft = bool(pr.get("draft", False))
    review_requested_at = None
    reviewing_internally_at = None
    closed_at = first_closed_at
    ready_for_review_at = None
    first_review_at = None

    head_repo = ((pr.get("head") or {}).get("repo") or {}).get("full_name", "")
    include_turns = histories is not None and head_repo == FILTER_REPO
    events = fetch_all_events(pr_number, is_draft=is_draft, is_closed=bool(pr.get("closed_at")),
                              include_turns=include_turns)
    for event in events:
        if closed_at and (event.get("created_at") or "") >= closed_at:
            break
        if event.get("event") == "closed":
            closed_at = event.get("created_at") or closed_at
            break  # Only use events from the first lifecycle
        if event.get("event") == "review_requested" and review_requested_at is None:
            review_requested_at = event.get("created_at")
        if event.get("event") == "ready_for_review" and ready_for_review_at is None:
            ready_for_review_at = event.get("created_at")
        if event.get("event") in ["review_submitted", "reviewed"] and first_review_at is None:
            first_review_at = event.get("created_at")
        if event.get("event") == "labeled":
            label = event.get("label", {}).get("name", "").lower()
            if label == "reviewing internally" and reviewing_internally_at is None:
                reviewing_internally_at = event.get("created_at")

    if not review_requested_at and not is_draft:
        # For XLSynth PRs a first review (often approval) is a response, so
        # using it as the handoff would discard the wait for that response.
        review_requested_at = ready_for_review_at or (
            created_at if head_repo == FILTER_REPO else first_review_at or created_at
        )

    pr_author_login = (pr.get("user") or {}).get("login", "")

    # Determine the final 'closed_at' value and aggressively sanitize it.
    raw_closed_at = closed_at or pr.get("closed_at")
    final_closed_at = sanitize_field(raw_closed_at) if raw_closed_at else raw_closed_at

    # Assert that the 'closed_at' value contains no carriage returns or newlines.
    if final_closed_at:
        assert "\r" not in final_closed_at and "\n" not in final_closed_at, \
            f"closed_at field contains forbidden characters: {final_closed_at}"

    record = {
        "pr_number": pr_number,
        "head_repo": head_repo,
        "created_at": created_at,
        "pr_updated_at": pr_updated_at,
        "is_draft": is_draft,
        "review_requested_at": review_requested_at,
        "reviewing_internally_at": reviewing_internally_at,
        "closed_at": final_closed_at,
        "last_relevant_actor": None,
        "last_relevant_at": None,
        "is_googles_turn": None,
    }
    if histories is not None and needs_history(record):
        record_turns(record, events, pr_author_login, membership_cache, histories)
    elif not is_draft and not final_closed_at:
        turn, actor, at = get_turn_state(events, pr_author_login, membership_cache)
        record.update(is_googles_turn=turn, last_relevant_actor=actor, last_relevant_at=at)
    return record


def get_pr_landing_latency(record):
    """Compute latency in hours from review requested to closed (or current time if open) for a given PR record. Returns a float or None."""
    if record.get("is_draft"):
        return None
    if not record.get("review_requested_at"):
        return None
    dt_format = '%Y-%m-%dT%H:%M:%SZ'
    try:
        review_time = datetime.strptime(record["review_requested_at"], dt_format)
        # If PR is closed, use the closed_at timestamp; otherwise, use the current UTC time.
        closed_str = record.get("closed_at")
        if closed_str:
            closed_time = datetime.strptime(closed_str, dt_format)
        else:
            closed_time = datetime.now(timezone.utc).replace(tzinfo=None)
        return (closed_time - review_time).total_seconds() / 3600
    except Exception as e:
        logging.warning(f"Failed to compute latency for PR #{record.get('pr_number')}: {e}")
    return None


def sanitize_field(field):
    # Remove all carriage return and newline characters, and trim surrounding whitespace.
    return field.replace('\r', '').replace('\n', '').strip() if field else field


def sanitize_record(record):
    # Sanitize all string fields in the record.
    return {key: sanitize_field(val) if isinstance(val, str) else val
            for key, val in record.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Accumulate GitHub PR data.")
    parser.add_argument("--max-pages", type=int, help="Preview this many PR pages without writing any files.")
    args = parser.parse_args(argv)
    if args.max_pages is not None and args.max_pages < 1:
        parser.error("--max-pages must be positive")

    csv_file = Path("pr_data.csv")
    all_records = {}
    try:
        with open(csv_file, "r", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                # Sanitize the 'closed_at' field (or ideally all fields) as soon as we read them.
                row["closed_at"] = sanitize_field(row.get("closed_at"))
                row["is_draft"] = parse_bool_field(row.get("is_draft"))
                row["is_googles_turn"] = parse_optional_bool_field(row.get("is_googles_turn"))
                all_records[str(row["pr_number"])] = row
        logging.info(f"Loaded {len(all_records)} existing PR records from CSV.")
    except FileNotFoundError:
        logging.info("CSV file not found. A new one will be created.")

    histories = load_turns()
    prs = fetch_prs(args.max_pages)
    membership_cache: Dict[str, Optional[bool]] = {}
    updated_records = {}
    total = len(prs)
    for idx, pr in enumerate(prs, start=1):
        remaining = total - idx
        pr_number = str(pr["number"])
        existing = all_records.get(pr_number)
        updated_at = sanitize_field(pr.get("updated_at"))
        # Legacy closed rows sometimes predate both draft flags and review
        # starts. Refresh those rows once, retaining the first closure cutoff.
        missing_start = (
            existing and existing["head_repo"] == FILTER_REPO and not existing["is_draft"]
            and parse_utc_time(existing.get("review_requested_at")) is None
        )
        if existing and not missing_start and (
            existing["closed_at"] or (updated_at and existing.get("pr_updated_at") == updated_at)
        ):
            # Restore missing histories without changing cached first-lifecycle timestamps.
            cached = histories.get(int(pr_number))
            if needs_history(existing) and (not cached or cached[0][0] != existing["review_requested_at"]):
                events = fetch_all_events(pr["number"])
                author = (pr.get("user") or {}).get("login", "")
                record_turns(existing, events, author, membership_cache, histories)
            updated_records[pr_number] = existing
            continue

        logging.info("Processing PR #%s. %s PR(s) remaining.", pr_number, remaining)
        record = process_pr(pr, membership_cache=membership_cache, histories=histories,
                            first_closed_at=existing["closed_at"] if missing_start else None)
        updated_records[pr_number] = record
        latency = get_pr_landing_latency(record)
        if latency is not None:
            logging.info(f"PR #{pr_number} latency from review requested to closed: {latency:.2f} hours")

    if args.max_pages is not None:
        logging.info("Previewed %d PRs. No files written.", len(updated_records))
        return

    fields = [
        "pr_number", "head_repo", "created_at", "pr_updated_at", "is_draft",
        "review_requested_at", "reviewing_internally_at", "closed_at",
        "last_relevant_actor", "last_relevant_at", "is_googles_turn",
    ]
    records = (sanitize_record(rec) for rec in updated_records.values())
    rows = ([rec.get(field) for field in fields] for rec in records)
    active = {int(n): histories[int(n)] for n, row in updated_records.items() if needs_history(row)}
    data_changed = write_csv_if_changed(csv_file, fields, rows)
    turns_changed = save_turns(active)
    if data_changed or turns_changed or not META_FILE.exists():
        write_snapshot_timestamp()
    logging.info("Collected %d PRs and %d turn histories.", len(updated_records), len(active))


if __name__ == "__main__":
    main()
