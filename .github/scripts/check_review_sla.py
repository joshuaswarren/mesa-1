#!/usr/bin/env python3
"""Fail CI when any open pull request has breached its review SLA.

Checks every open non-draft pull request in a repository against a configurable
review SLA window (default 24 hours). A pull request passes when it is a draft,
still within the SLA window, or has a qualifying human review on its current
head commit. Any API, pagination, or input anomaly fails closed (exit 2).

Exit codes:
  0  All open pull requests are within the review SLA.
  1  One or more open pull requests breached the review SLA.
  2  Configuration, fixture, or GitHub API error.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

API_ROOT = "https://api.github.com"
PER_PAGE = 100
DEFAULT_SLA_HOURS = 24.0
DEFAULT_STATUS_CONTEXT = "review-sla"
MAX_STATUS_DESCRIPTION_LEN = 140
HTTP_TIMEOUT_S = 30

_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_REVIEWER_ROLES = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
_FORMAL_REVIEW_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED"})
# Matches maintainer verdict comments like "GREEN on <sha>", "CHANGES on <sha>",
# or "VERDICT: GREEN (<sha>)".
_VERDICT_RE = re.compile(r"\W*(?:VERDICT:\s*)?(?:GREEN|CHANGES)\b[^\n]*?\b([0-9a-f]{7,40})\b")


class ApiError(RuntimeError):
    """Raised on any HTTP, JSON, or pagination anomaly (fail closed)."""


@dataclass(frozen=True)
class ReviewRecord:
    at: float
    kind: str
    reviewer: str
    commit_sha: str | None


@dataclass(frozen=True)
class SlaResult:
    number: int
    title: str
    url: str
    head_sha: str
    status: str  # "draft" | "reviewed" | "within_sla" | "breached"
    passed: bool
    sla_hours: float
    elapsed_hours: float
    overdue_hours: float
    wait_since: str
    reviewer: str | None = None
    review_kind: str | None = None


def validate_repo(repo: str) -> tuple[str, str]:
    if not isinstance(repo, str):
        raise ValueError(f"repository must be owner/repo, got {repo!r}")
    cleaned = repo.strip()
    parts = cleaned.split("/")
    if len(parts) != 2:
        raise ValueError(f"repository must be owner/repo, got {repo!r}")
    owner, name = parts
    if (
        not _SEGMENT_RE.fullmatch(owner)
        or not _SEGMENT_RE.fullmatch(name)
        or ".." in owner
        or ".." in name
    ):
        raise ValueError(f"invalid repository slug: {repo!r}")
    return owner, name


def validate_sla_hours(raw: Any) -> float:
    if isinstance(raw, bool) or raw is None:
        raise ValueError(f"sla_hours must be a positive number, got {raw!r}")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid sla_hours: {raw!r}") from exc
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError(f"sla_hours must be positive and finite, got {raw!r}")
    return val


def validate_status_context(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"status context must be a non-empty string, got {raw!r}")
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 100 or any(ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"invalid status context: {raw!r}")
    return cleaned


def parse_iso_utc(raw: Any) -> float:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"invalid ISO-8601 timestamp: {raw!r}")
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _parse_iso_optional(raw: Any) -> float | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return parse_iso_utc(raw)
    except ValueError:
        return None


def _format_iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_sla(hours: float) -> str:
    return f"{int(hours)}h" if hours.is_integer() else f"{hours:.1f}h"


def _user_info(item: dict[str, Any]) -> tuple[str, str]:
    user = item.get("user") if isinstance(item.get("user"), dict) else item.get("author")
    if not isinstance(user, dict):
        return "", ""
    return str(user.get("login") or "").strip(), str(user.get("type") or "").strip()


def _is_bot(login: str, user_type: str) -> bool:
    low = login.casefold()
    return user_type.casefold() == "bot" or low.endswith("[bot]") or low.endswith("-bot")


def _association(item: dict[str, Any]) -> str:
    return str(item.get("author_association") or item.get("authorAssociation") or "").strip().upper()


def _sha_matches(head_sha: str, candidate: str | None) -> bool:
    if not head_sha or not candidate:
        return False
    h = head_sha.strip().casefold()
    c = candidate.strip().casefold()
    return len(h) >= 7 and len(c) >= 7 and (h.startswith(c) or c.startswith(h))


def _extract_head_sha(pr: dict[str, Any]) -> str:
    head = pr.get("head")
    if isinstance(head, dict) and isinstance(head.get("sha"), str):
        return head["sha"].strip()
    oid = pr.get("headRefOid")
    return oid.strip() if isinstance(oid, str) else ""


def _collect_qualifying_reviews(
    pr_author: str,
    reviews: Any,
    comments: Any,
) -> list[ReviewRecord]:
    found: list[ReviewRecord] = []
    author_low = pr_author.casefold()

    for item in reviews or ():
        if not isinstance(item, dict):
            continue
        state = str(item.get("state") or "").strip().upper()
        if state in ("", "PENDING", "DISMISSED"):
            continue
        ts = _parse_iso_optional(item.get("submitted_at") or item.get("submittedAt"))
        if ts is None:
            continue
        login, user_type = _user_info(item)
        if _is_bot(login, user_type):
            continue
        assoc = _association(item)
        body = str(item.get("body") or "")
        commit_id = item.get("commit_id")
        commit_sha = commit_id.strip() if isinstance(commit_id, str) and commit_id.strip() else None

        verdict = _VERDICT_RE.match(body) if assoc in _REVIEWER_ROLES else None
        if verdict is not None:
            found.append(ReviewRecord(ts, "verdict", login or "reviewer", verdict.group(1)))
            continue
        if state in _FORMAL_REVIEW_STATES:
            found.append(ReviewRecord(ts, state, login or "reviewer", commit_sha))
            continue
        if state == "COMMENTED" and login.casefold() != author_low and assoc in _REVIEWER_ROLES:
            found.append(ReviewRecord(ts, "COMMENTED", login or "reviewer", commit_sha))

    for item in comments or ():
        if not isinstance(item, dict) or _association(item) not in _REVIEWER_ROLES:
            continue
        login, user_type = _user_info(item)
        if _is_bot(login, user_type):
            continue
        ts = _parse_iso_optional(item.get("created_at") or item.get("createdAt"))
        if ts is None:
            continue
        verdict = _VERDICT_RE.match(str(item.get("body") or ""))
        if verdict is not None:
            found.append(ReviewRecord(ts, "verdict", login or "reviewer", verdict.group(1)))

    found.sort(key=lambda rec: rec.at)
    return found


def _ready_timestamp(created_at: float, events: Any) -> float:
    ready_at = created_at
    for ev in events or ():
        if not isinstance(ev, dict) or ev.get("event") != "ready_for_review":
            continue
        ts = _parse_iso_optional(ev.get("created_at") or ev.get("createdAt"))
        if ts is not None and ts > ready_at:
            ready_at = ts
    return ready_at


def _covers_head(rec: ReviewRecord, head_sha: str, head_ts: float | None) -> bool:
    if _sha_matches(head_sha, rec.commit_sha):
        return True
    if rec.commit_sha is None and rec.kind in _FORMAL_REVIEW_STATES:
        return head_ts is None or rec.at >= head_ts
    return False


def evaluate_pr(
    pr: dict[str, Any],
    reviews: Any = (),
    comments: Any = (),
    events: Any = (),
    *,
    sla_hours: float = DEFAULT_SLA_HOURS,
    now: float | None = None,
    head_commit_at: str | None = None,
) -> SlaResult:
    """Pure review-SLA evaluation for one open pull request."""
    sla = validate_sla_hours(sla_hours)
    if not isinstance(pr, dict):
        raise ValueError("pr must be a JSON object")
    number = pr.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        raise ValueError(f"invalid PR number: {number!r}")

    created_at = parse_iso_utc(pr.get("created_at") or pr.get("createdAt"))
    now_ts = time.time() if now is None else float(now)
    title = str(pr.get("title") or f"PR #{number}").strip()
    url = str(pr.get("html_url") or pr.get("url") or "").strip()
    head_sha = _extract_head_sha(pr)

    if pr.get("draft") is True or pr.get("isDraft") is True:
        return SlaResult(
            number=number,
            title=title,
            url=url,
            head_sha=head_sha,
            status="draft",
            passed=True,
            sla_hours=sla,
            elapsed_hours=0.0,
            overdue_hours=0.0,
            wait_since=_format_iso(created_at),
        )

    ready_at = _ready_timestamp(created_at, events)
    head_ts = _parse_iso_optional(head_commit_at)
    pr_author, _ = _user_info(pr)
    qualifying = _collect_qualifying_reviews(pr_author, reviews, comments)
    head_reviews = [rec for rec in qualifying if _covers_head(rec, head_sha, head_ts)]

    if head_reviews:
        first = head_reviews[0]
        return SlaResult(
            number=number,
            title=title,
            url=url,
            head_sha=head_sha,
            status="reviewed",
            passed=True,
            sla_hours=sla,
            elapsed_hours=max(0.0, (first.at - ready_at) / 3600.0),
            overdue_hours=0.0,
            wait_since=_format_iso(ready_at),
            reviewer=first.reviewer,
            review_kind=first.kind,
        )

    if qualifying:
        last_prior = qualifying[-1].at
        candidates = [ready_at, last_prior]
        if head_ts is not None:
            candidates.append(min(head_ts, now_ts))
        wait_since = max(candidates)
    else:
        wait_since = ready_at

    elapsed_hours = max(0.0, (now_ts - wait_since) / 3600.0)
    if elapsed_hours > sla:
        return SlaResult(
            number=number,
            title=title,
            url=url,
            head_sha=head_sha,
            status="breached",
            passed=False,
            sla_hours=sla,
            elapsed_hours=elapsed_hours,
            overdue_hours=elapsed_hours - sla,
            wait_since=_format_iso(wait_since),
        )

    return SlaResult(
        number=number,
        title=title,
        url=url,
        head_sha=head_sha,
        status="within_sla",
        passed=True,
        sla_hours=sla,
        elapsed_hours=elapsed_hours,
        overdue_hours=0.0,
        wait_since=_format_iso(wait_since),
    )


def evaluate_open_prs(
    entries: list[dict[str, Any]],
    *,
    sla_hours: float = DEFAULT_SLA_HOURS,
    now: float | None = None,
) -> list[SlaResult]:
    results = []
    for entry in entries:
        if isinstance(entry, dict) and "pr" in entry:
            pr = entry["pr"]
            reviews = entry.get("reviews", ())
            comments = entry.get("comments", ())
            events = entry.get("events", ())
            head_commit_at = entry.get("head_commit_at")
        else:
            pr, reviews, comments, events, head_commit_at = entry, (), (), (), None
        results.append(
            evaluate_pr(
                pr,
                reviews=reviews,
                comments=comments,
                events=events,
                sla_hours=sla_hours,
                now=now,
                head_commit_at=head_commit_at,
            )
        )
    results.sort(key=lambda r: (r.passed, -r.overdue_hours, r.number))
    return results


def format_report(results: list[SlaResult], *, sla_hours: float) -> tuple[bool, str]:
    sla_label = _format_sla(sla_hours)
    breached = [r for r in results if not r.passed]
    if not breached:
        if not results:
            return True, f"PASS: 0 open PRs; {sla_label} review SLA met."
        return True, f"PASS: all {len(results)} open PR(s) are within the {sla_label} review SLA."

    lines = [
        f"FAIL: {len(breached)} open PR(s) breached the {sla_label} review SLA "
        f"(checked {len(results)} open PR(s)):"
    ]
    for r in breached:
        sha = r.head_sha[:7] if r.head_sha else "unknown"
        overdue_days = r.overdue_hours / 24.0
        parts = [
            f"- PR #{r.number} overdue by {r.overdue_hours:.1f}h ({overdue_days:.2f}d)",
            f"waiting {r.elapsed_hours:.1f}h since {r.wait_since}",
            f"head {sha}",
            r.title,
        ]
        if r.url:
            parts.append(r.url)
        lines.append(" | ".join(parts))
    return False, "\n".join(lines)


def format_step_summary(results: list[SlaResult], *, sla_hours: float, repo: str) -> str:
    sla_label = _format_sla(sla_hours)
    breached = [r for r in results if not r.passed]
    header = f"## Review SLA Check ({repo}, {sla_label} window)\n\n"
    if not results:
        return header + "0 open pull requests; review SLA met.\n"
    status_line = (
        f"**FAIL:** {len(breached)} of {len(results)} open PR(s) breached the {sla_label} review SLA.\n\n"
        if breached
        else f"**PASS:** all {len(results)} open PR(s) are within the {sla_label} review SLA.\n\n"
    )
    rows = [
        "| PR | Status | Waiting | Overdue | Wait Since (UTC) |",
        "| --- | --- | ---: | ---: | --- |",
    ]
    for r in results:
        pr_ref = f"[#{r.number}]({r.url})" if r.url else f"#{r.number}"
        overdue = f"{r.overdue_hours:.1f}h" if r.overdue_hours > 0 else "-"
        rows.append(
            f"| {pr_ref} | `{r.status}` | {r.elapsed_hours:.1f}h | {overdue} | `{r.wait_since}` |"
        )
    return header + status_line + "\n".join(rows) + "\n"


def build_commit_status(
    result: SlaResult,
    *,
    context: str = DEFAULT_STATUS_CONTEXT,
    target_url: str = "",
) -> dict[str, str]:
    """Pure mapping from one PR's SLA result to a GitHub commit status payload."""
    ctx = validate_status_context(context)
    sla_label = _format_sla(result.sla_hours)
    state = "success" if result.passed else "failure"
    if result.status == "draft":
        description = f"Draft PR (exempt from {sla_label} review SLA)"
    elif result.status == "reviewed":
        description = f"Reviewed on head SHA ({sla_label} review SLA met)"
    elif result.status == "within_sla":
        description = f"Within {sla_label} review SLA (waiting since {result.wait_since})"
    elif result.status == "breached":
        description = f"Past {sla_label} review SLA (waiting since {result.wait_since})"
    else:
        raise ValueError(f"unexpected SLA status: {result.status!r}")
    payload = {
        "state": state,
        "context": ctx,
        "description": description[:MAX_STATUS_DESCRIPTION_LEN],
    }
    url = target_url.strip()
    if url:
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError(f"invalid target_url: {target_url!r}")
        payload["target_url"] = url
    return payload


def _next_link(header_value: str | None) -> str | None:
    if not header_value:
        return None
    for part in header_value.split(","):
        segment = part.strip()
        if segment.endswith('rel="next"'):
            url = segment[: -len('rel="next"')].strip().rstrip(";").strip()
            if url.startswith("<") and url.endswith(">"):
                return url[1:-1]
    return None


def http_get_json(url: str, token: str) -> tuple[int, Any, str | None]:
    req = urllib.request.Request(url)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            try:
                body = json.loads(resp.read())
            except json.JSONDecodeError as exc:
                raise ApiError(f"{url}: invalid JSON response: {exc}") from exc
            return resp.status, body, _next_link(resp.headers.get("Link"))
    except urllib.error.HTTPError as err:
        return err.code, {}, None
    except urllib.error.URLError as err:
        raise ApiError(f"{url}: network error: {err}") from err


def http_post_json(url: str, token: str, payload: dict[str, Any]) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            try:
                body = json.loads(resp.read())
            except json.JSONDecodeError as exc:
                raise ApiError(f"{url}: invalid JSON response: {exc}") from exc
            return resp.status, body
    except urllib.error.HTTPError as err:
        return err.code, {}
    except urllib.error.URLError as err:
        raise ApiError(f"{url}: network error: {err}") from err


def _existing_commit_status(
    get_json,
    owner: str,
    repo: str,
    sha: str,
    context: str,
    *,
    api_root: str,
) -> tuple[str, str] | None:
    url = f"{api_root.rstrip('/')}/repos/{owner}/{repo}/commits/{sha}/status"
    status, body, _ = get_json(url)
    if status != 200 or not isinstance(body, dict):
        raise ApiError(f"{url}: HTTP {status}, expected a combined status object")
    for entry in body.get("statuses") or ():
        if isinstance(entry, dict) and entry.get("context") == context:
            return str(entry.get("state") or ""), str(entry.get("description") or "")
    return None


def publish_commit_statuses(
    get_json,
    post_json,
    owner: str,
    repo: str,
    results: list[SlaResult],
    *,
    context: str = DEFAULT_STATUS_CONTEXT,
    target_url: str = "",
    api_root: str = API_ROOT,
) -> list[dict[str, Any]]:
    ctx = validate_status_context(context)
    actions: list[dict[str, Any]] = []
    for result in results:
        if not result.head_sha:
            raise ApiError(f"PR #{result.number} has no head SHA; cannot publish {ctx!r} status")
        payload = build_commit_status(result, context=ctx, target_url=target_url)
        existing = _existing_commit_status(
            get_json, owner, repo, result.head_sha, ctx, api_root=api_root
        )
        if existing == (payload["state"], payload["description"]):
            actions.append(
                {
                    "number": result.number,
                    "sha": result.head_sha,
                    "state": payload["state"],
                    "action": "unchanged",
                }
            )
            continue
        url = f"{api_root.rstrip('/')}/repos/{owner}/{repo}/statuses/{result.head_sha}"
        status, body = post_json(url, payload)
        if status not in (200, 201) or not isinstance(body, dict):
            raise ApiError(
                f"{url}: HTTP {status}, failed to publish {ctx!r} status for PR #{result.number}"
            )
        actions.append(
            {
                "number": result.number,
                "sha": result.head_sha,
                "state": payload["state"],
                "action": "published",
            }
        )
    return actions


def fetch_all(get_json, path: str, *, api_root: str = API_ROOT) -> list[Any]:
    sep = "&" if "?" in path else "?"
    url = f"{api_root.rstrip('/')}/{path}{sep}per_page={PER_PAGE}"
    items: list[Any] = []
    while True:
        status, body, nxt = get_json(url)
        if status != 200 or not isinstance(body, list):
            raise ApiError(f"{url}: HTTP {status}, expected a JSON array")
        items.extend(body)
        if len(body) < PER_PAGE:
            if nxt:
                raise ApiError(f"{path}: short page with a next link")
            return items
        if not nxt:
            return items
        url = nxt


def _fetch_commit_date(get_json, owner: str, repo: str, sha: str, *, api_root: str) -> str | None:
    if not sha:
        return None
    url = f"{api_root.rstrip('/')}/repos/{owner}/{repo}/commits/{sha}"
    status, body, _ = get_json(url)
    if status != 200 or not isinstance(body, dict):
        raise ApiError(f"{url}: HTTP {status}, expected a commit object")
    commit = body.get("commit")
    if not isinstance(commit, dict):
        return None
    for role in ("committer", "author"):
        info = commit.get(role)
        if isinstance(info, dict) and isinstance(info.get("date"), str):
            return info["date"]
    return None


def fetch_open_pr_entries(
    get_json,
    owner: str,
    repo: str,
    *,
    sla_hours: float,
    now: float,
    api_root: str = API_ROOT,
) -> list[dict[str, Any]]:
    pulls = fetch_all(get_json, f"repos/{owner}/{repo}/pulls?state=open", api_root=api_root)
    entries: list[dict[str, Any]] = []
    sla_seconds = sla_hours * 3600.0
    for pr in pulls:
        if not isinstance(pr, dict):
            raise ApiError("open PR list contained a non-object entry")
        if pr.get("draft") is True or pr.get("isDraft") is True:
            entries.append({"pr": pr})
            continue
        created_at = parse_iso_utc(pr.get("created_at") or pr.get("createdAt"))
        if now - created_at <= sla_seconds:
            entries.append({"pr": pr})
            continue

        number = pr.get("number")
        if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
            raise ApiError(f"invalid PR number in API payload: {number!r}")
        reviews = fetch_all(get_json, f"repos/{owner}/{repo}/pulls/{number}/reviews", api_root=api_root)
        comments = fetch_all(get_json, f"repos/{owner}/{repo}/issues/{number}/comments", api_root=api_root)
        events = fetch_all(get_json, f"repos/{owner}/{repo}/issues/{number}/events", api_root=api_root)
        head_sha = _extract_head_sha(pr)
        pr_author, _ = _user_info(pr)
        qualifying = _collect_qualifying_reviews(pr_author, reviews, comments)
        has_head_review = any(_covers_head(rec, head_sha, None) for rec in qualifying)
        head_commit_at = None
        if qualifying and not has_head_review and head_sha:
            head_commit_at = _fetch_commit_date(get_json, owner, repo, head_sha, api_root=api_root)
        entries.append(
            {
                "pr": pr,
                "reviews": reviews,
                "comments": comments,
                "events": events,
                "head_commit_at": head_commit_at,
            }
        )
    return entries


def load_fixture_entries(path: str) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("pulls"), list):
        return data["pulls"]
    if isinstance(data, list):
        return data
    raise ValueError("fixture JSON must be an array or an object with a 'pulls' array")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fail CI if any open PR breached its review SLA.")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""), help="owner/repo")
    parser.add_argument(
        "--sla-hours",
        default=os.environ.get("REVIEW_SLA_HOURS", str(DEFAULT_SLA_HOURS)),
        help="Review SLA window in hours (default: 24)",
    )
    parser.add_argument("--now", default="", help="Override current UTC time (ISO-8601)")
    parser.add_argument("--fixture", default="", help="Read open PR data from a local JSON fixture")
    parser.add_argument(
        "--summary-file",
        default=os.environ.get("GITHUB_STEP_SUMMARY", ""),
        help="Optional Markdown summary destination",
    )
    parser.add_argument(
        "--publish-status",
        action="store_true",
        help="Publish a per-PR GitHub commit status check on each open PR head SHA",
    )
    parser.add_argument(
        "--status-context",
        default=DEFAULT_STATUS_CONTEXT,
        help="GitHub commit status context name (default: review-sla)",
    )
    parser.add_argument(
        "--target-url",
        default="",
        help="Optional details URL attached to published commit statuses",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, get_json=None, post_json=None) -> int:
    try:
        args = _parse_args(argv)
        sla_hours = validate_sla_hours(args.sla_hours)
        status_context = validate_status_context(args.status_context)
        now = parse_iso_utc(args.now) if args.now else time.time()
        api_root = os.environ.get("GITHUB_API_URL", API_ROOT)

        if args.fixture:
            if args.publish_status:
                raise ValueError("--publish-status cannot be used with --fixture")
            label = args.repo or Path(args.fixture).name
            entries = load_fixture_entries(args.fixture)
            owner = repo = ""
        else:
            owner, repo = validate_repo(args.repo)
            label = f"{owner}/{repo}"
            token = ""
            if get_json is None or (args.publish_status and post_json is None):
                token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
                if not token:
                    raise ValueError("GITHUB_TOKEN (or GH_TOKEN) is required for live checks")
            if get_json is None:
                get_json = lambda url: http_get_json(url, token)
            if args.publish_status and post_json is None:
                post_json = lambda url, payload: http_post_json(url, token, payload)
            entries = fetch_open_pr_entries(
                get_json, owner, repo, sla_hours=sla_hours, now=now, api_root=api_root
            )

        results = evaluate_open_prs(entries, sla_hours=sla_hours, now=now)
        if args.publish_status:
            publish_commit_statuses(
                get_json,
                post_json,
                owner,
                repo,
                results,
                context=status_context,
                target_url=args.target_url,
                api_root=api_root,
            )
        passed, report = format_report(results, sla_hours=sla_hours)
        print(report)

        if not passed and os.environ.get("GITHUB_ACTIONS") == "true":
            for r in results:
                if not r.passed:
                    print(
                        f"::error::PR #{r.number} breached the {_format_sla(sla_hours)} review SLA "
                        f"(overdue by {r.overdue_hours:.1f}h; waiting {r.elapsed_hours:.1f}h since {r.wait_since}): "
                        f"{r.title}"
                    )

        if args.summary_file:
            with open(args.summary_file, "a", encoding="utf-8") as handle:
                handle.write(format_step_summary(results, sla_hours=sla_hours, repo=label))

        return 0 if passed else 1
    except (ValueError, ApiError, OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: review SLA check failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
