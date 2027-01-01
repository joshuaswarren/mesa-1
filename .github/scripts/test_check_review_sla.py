"""Tests for .github/scripts/check_review_sla.py."""
from __future__ import annotations

import http.server
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import check_review_sla as sla


NOW = sla.parse_iso_utc("2027-01-01T20:00:00Z")


def _pr(
    number=101,
    *,
    created_at="2027-01-01T10:00:00Z",
    head_sha="abcdef1234567890abcdef1234567890abcdef12",
    draft=False,
    author="joshuaswarren",
    title="Test pull request",
    url=None,
):
    return {
        "number": number,
        "title": title,
        "html_url": url or f"https://github.com/owner/repo/pull/{number}",
        "created_at": created_at,
        "draft": draft,
        "user": {"login": author, "type": "User"},
        "head": {"sha": head_sha},
    }


class ValidationTests(unittest.TestCase):
    def test_validate_repo_accepts_valid_slug(self):
        self.assertEqual(sla.validate_repo("joshuaswarren/mesa-1"), ("joshuaswarren", "mesa-1"))

    def test_validate_repo_rejects_malformed_and_traversal(self):
        for bad in ("", "noslash", "a/b/c", "../repo", "owner/..", "owner/bad repo", "/repo", "owner/"):
            with self.subTest(repo=bad):
                with self.assertRaises(ValueError):
                    sla.validate_repo(bad)

    def test_validate_sla_hours_rejects_non_positive_and_non_finite(self):
        for bad in (0, -1, "0", "-5", "nan", "inf", "-inf", True, False, "abc", None):
            with self.subTest(sla_hours=bad):
                with self.assertRaises(ValueError):
                    sla.validate_sla_hours(bad)

    def test_validate_sla_hours_accepts_positive_float(self):
        self.assertEqual(sla.validate_sla_hours("24"), 24.0)
        self.assertEqual(sla.validate_sla_hours(0.5), 0.5)

    def test_evaluate_pr_rejects_invalid_pr_fields(self):
        with self.assertRaises(ValueError):
            sla.evaluate_pr({"number": 0, "created_at": "2027-01-01T00:00:00Z"}, now=NOW)
        with self.assertRaises(ValueError):
            sla.evaluate_pr({"number": 1, "created_at": "not-a-date"}, now=NOW)


class EvaluatePrTests(unittest.TestCase):
    def test_draft_pr_passes_even_when_old(self):
        res = sla.evaluate_pr(_pr(created_at="2026-12-20T00:00:00Z", draft=True), now=NOW)
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "draft")
        self.assertEqual(res.overdue_hours, 0.0)

    def test_pr_within_sla_passes(self):
        # Created 24h ago exactly -> within 24h SLA (not strictly breached).
        res = sla.evaluate_pr(_pr(created_at="2026-12-31T20:00:00Z"), sla_hours=24.0, now=NOW)
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "within_sla")
        self.assertAlmostEqual(res.elapsed_hours, 24.0)
        self.assertEqual(res.overdue_hours, 0.0)

    def test_pr_past_sla_without_reviews_breaches(self):
        # Created 36h ago -> 12h overdue on 24h SLA.
        res = sla.evaluate_pr(_pr(created_at="2026-12-31T08:00:00Z"), sla_hours=24.0, now=NOW)
        self.assertFalse(res.passed)
        self.assertEqual(res.status, "breached")
        self.assertAlmostEqual(res.elapsed_hours, 36.0)
        self.assertAlmostEqual(res.overdue_hours, 12.0)

    def test_formal_review_on_head_clears_sla(self):
        pr = _pr(created_at="2026-12-29T00:00:00Z")
        reviews = [
            {
                "state": "APPROVED",
                "submitted_at": "2026-12-29T05:00:00Z",
                "commit_id": pr["head"]["sha"],
                "user": {"login": "reviewer1", "type": "User"},
                "author_association": "COLLABORATOR",
            }
        ]
        res = sla.evaluate_pr(pr, reviews=reviews, sla_hours=24.0, now=NOW)
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "reviewed")
        self.assertEqual(res.reviewer, "reviewer1")

    def test_maintainer_verdict_comment_on_head_clears_sla(self):
        pr = _pr(created_at="2026-12-29T00:00:00Z", head_sha="1234567890abcdef1234567890abcdef12345678")
        comments = [
            {
                "created_at": "2026-12-29T02:00:00Z",
                "body": "GREEN on 1234567890ab — tests verified.",
                "user": {"login": "joshuaswarren", "type": "User"},
                "author_association": "OWNER",
            }
        ]
        res = sla.evaluate_pr(pr, comments=comments, sla_hours=24.0, now=NOW)
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "reviewed")
        self.assertEqual(res.review_kind, "verdict")

    def test_non_author_collaborator_commented_review_clears_sla(self):
        pr = _pr(created_at="2026-12-29T00:00:00Z", author="alice")
        reviews = [
            {
                "state": "COMMENTED",
                "submitted_at": "2026-12-29T04:00:00Z",
                "commit_id": pr["head"]["sha"],
                "user": {"login": "bob", "type": "User"},
                "author_association": "MEMBER",
                "body": "Looks good overall, one nit.",
            }
        ]
        res = sla.evaluate_pr(pr, reviews=reviews, sla_hours=24.0, now=NOW)
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "reviewed")

    def test_non_qualifying_activity_does_not_clear_breach(self):
        pr = _pr(created_at="2026-12-29T00:00:00Z", author="alice")
        reviews = [
            {
                "state": "APPROVED",
                "submitted_at": "2026-12-29T02:00:00Z",
                "commit_id": pr["head"]["sha"],
                "user": {"login": "kilo-code-bot", "type": "User"},
                "author_association": "COLLABORATOR",
            },
            {
                "state": "APPROVED",
                "submitted_at": "2026-12-29T03:00:00Z",
                "commit_id": pr["head"]["sha"],
                "user": {"login": "dependabot[bot]", "type": "Bot"},
                "author_association": "NONE",
            },
            {
                "state": "DISMISSED",
                "submitted_at": "2026-12-29T04:00:00Z",
                "commit_id": pr["head"]["sha"],
                "user": {"login": "bob", "type": "User"},
                "author_association": "OWNER",
            },
            {
                "state": "COMMENTED",
                "submitted_at": "2026-12-29T05:00:00Z",
                "commit_id": pr["head"]["sha"],
                "user": {"login": "alice", "type": "User"},
                "author_association": "OWNER",
                "body": "Pushing a quick note.",
            },
        ]
        comments = [
            {
                "created_at": "2026-12-29T06:00:00Z",
                "body": f"GREEN on {pr['head']['sha'][:10]}",
                "user": {"login": "outsider", "type": "User"},
                "author_association": "NONE",
            },
            {
                "created_at": "2026-12-29T07:00:00Z",
                "body": "Plain discussion without verdict",
                "user": {"login": "bob", "type": "User"},
                "author_association": "OWNER",
            },
        ]
        res = sla.evaluate_pr(pr, reviews=reviews, comments=comments, sla_hours=24.0, now=NOW)
        self.assertFalse(res.passed)
        self.assertEqual(res.status, "breached")

    def test_ready_for_review_event_starts_sla_clock(self):
        pr = _pr(created_at="2026-12-25T00:00:00Z")
        events = [{"event": "ready_for_review", "created_at": "2027-01-01T18:00:00Z"}]
        res = sla.evaluate_pr(pr, events=events, sla_hours=24.0, now=NOW)
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "within_sla")
        self.assertAlmostEqual(res.elapsed_hours, 2.0)

    def test_stale_review_on_older_commit_tracks_time_since_followup_push(self):
        pr = _pr(created_at="2026-12-25T00:00:00Z", head_sha="bbbbbbb234567890abcdef1234567890abcdef12")
        prior_review = [
            {
                "state": "CHANGES_REQUESTED",
                "submitted_at": "2026-12-26T00:00:00Z",
                "commit_id": "aaaaaaa234567890abcdef1234567890abcdef12",
                "user": {"login": "reviewer", "type": "User"},
                "author_association": "OWNER",
            }
        ]
        # Follow-up commit pushed 3h ago -> within 24h SLA.
        recent = sla.evaluate_pr(
            pr, reviews=prior_review, sla_hours=24.0, now=NOW, head_commit_at="2027-01-01T17:00:00Z"
        )
        self.assertTrue(recent.passed)
        self.assertAlmostEqual(recent.elapsed_hours, 3.0)

        # Follow-up commit pushed 30h ago -> breached by 6h.
        stale = sla.evaluate_pr(
            pr, reviews=prior_review, sla_hours=24.0, now=NOW, head_commit_at="2026-12-31T14:00:00Z"
        )
        self.assertFalse(stale.passed)
        self.assertEqual(stale.status, "breached")
        self.assertAlmostEqual(stale.overdue_hours, 6.0)


class ReportAndOrderingTests(unittest.TestCase):
    def test_report_lists_breached_prs_most_overdue_first(self):
        entries = [
            {"pr": _pr(10, created_at="2027-01-01T18:00:00Z", title="Fresh PR")},
            {"pr": _pr(11, created_at="2026-12-31T10:00:00Z", title="Moderately overdue")},
            {"pr": _pr(12, created_at="2026-12-29T20:00:00Z", title="Very overdue")},
        ]
        results = sla.evaluate_open_prs(entries, sla_hours=24.0, now=NOW)
        passed, report = sla.format_report(results, sla_hours=24.0)
        self.assertFalse(passed)
        self.assertIn("FAIL: 2 open PR(s) breached the 24h review SLA", report)
        self.assertIn("PR #12", report)
        self.assertIn("PR #11", report)
        self.assertNotIn("PR #10", report)
        self.assertLess(report.index("PR #12"), report.index("PR #11"))

    def test_report_passes_when_zero_open_prs(self):
        passed, report = sla.format_report([], sla_hours=24.0)
        self.assertTrue(passed)
        self.assertIn("PASS:", report)


class ApiPaginationAndCliTests(unittest.TestCase):
    def test_short_circuit_skips_extra_calls_for_fresh_and_draft_prs(self):
        calls = []

        def fake_get(url):
            calls.append(url)
            if "/pulls?state=open" in url:
                return 200, [
                    _pr(1, created_at="2027-01-01T19:00:00Z"),
                    _pr(2, created_at="2026-12-01T00:00:00Z", draft=True),
                ], None
            raise AssertionError(f"unexpected extra API call: {url}")

        entries = sla.fetch_open_pr_entries(fake_get, "owner", "repo", sla_hours=24.0, now=NOW)
        results = sla.evaluate_open_prs(entries, sla_hours=24.0, now=NOW)
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(r.passed for r in results))

    def test_multi_page_open_prs_and_fail_closed_api_error(self):
        page2 = "https://api.github.com/repos/owner/repo/pulls?state=open&page=2"
        full_page = [_pr(i, created_at="2027-01-01T19:00:00Z") for i in range(1, sla.PER_PAGE + 1)]
        overdue_pr = _pr(999, created_at="2026-12-30T00:00:00Z", title="Page 2 overdue")

        def fake_get(url):
            if url == page2:
                return 200, [overdue_pr], None
            if "/pulls?state=open" in url:
                return 200, full_page, page2
            if "/pulls/999/reviews" in url or "/issues/999/comments" in url or "/issues/999/events" in url:
                return 200, [], None
            raise AssertionError(f"unexpected url: {url}")

        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = sla.main(
                ["--repo", "owner/repo", "--sla-hours", "24", "--now", "2027-01-01T20:00:00Z"],
                get_json=fake_get,
            )
        self.assertEqual(rc, 1)
        self.assertIn("PR #999", out.getvalue())

        # Fail closed on HTTP error.
        def failing_get(url):
            return 403, {"message": "rate limit"}, None

        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc_err = sla.main(["--repo", "owner/repo"], get_json=failing_get)
        self.assertEqual(rc_err, 2)

        # Fail closed on short page with stray rel="next".
        def short_next_get(url):
            return 200, [overdue_pr], page2

        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc_short = sla.main(["--repo", "owner/repo"], get_json=short_next_get)
        self.assertEqual(rc_short, 2)

    def test_prior_review_fetches_head_commit_date_and_writes_summary(self):
        pr = _pr(88, created_at="2026-12-25T00:00:00Z", head_sha="bbbbbbb234567890abcdef1234567890abcdef12")
        calls = []

        def fake_get(url):
            calls.append(url)
            if "/pulls?state=open" in url:
                return 200, [pr], None
            if "/pulls/88/reviews" in url:
                return 200, [
                    {
                        "state": "CHANGES_REQUESTED",
                        "submitted_at": "2026-12-26T00:00:00Z",
                        "commit_id": "aaaaaaa234567890abcdef1234567890abcdef12",
                        "user": {"login": "reviewer", "type": "User"},
                        "author_association": "OWNER",
                    }
                ], None
            if "/issues/88/comments" in url or "/issues/88/events" in url:
                return 200, [], None
            if "/commits/bbbbbbb234567890abcdef1234567890abcdef12" in url:
                return 200, {"commit": {"committer": {"date": "2026-12-31T14:00:00Z"}}}, None
            raise AssertionError(f"unexpected url: {url}")

        with tempfile.TemporaryDirectory() as tmp:
            summary_path = Path(tmp) / "summary.md"
            out = io.StringIO()
            with redirect_stdout(out):
                rc = sla.main(
                    [
                        "--repo",
                        "owner/repo",
                        "--sla-hours",
                        "24",
                        "--now",
                        "2027-01-01T20:00:00Z",
                        "--summary-file",
                        str(summary_path),
                    ],
                    get_json=fake_get,
                )
            self.assertEqual(rc, 1)
            self.assertTrue(any("/commits/" in c for c in calls))
            summary = summary_path.read_text(encoding="utf-8")
            self.assertIn("**FAIL:** 1 of 1 open PR(s)", summary)
            self.assertIn("#88", summary)

    def test_fixture_simulation_breached_fails_and_within_sla_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            breached_path = Path(tmp) / "breached.json"
            breached_path.write_text(
                json.dumps(
                    {
                        "pulls": [
                            {"pr": _pr(41, created_at="2027-01-01T15:00:00Z", title="Fresh PR")},
                            {"pr": _pr(42, created_at="2026-12-30T08:00:00Z", title="Simulated breached PR")},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            p_fail = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "check_review_sla.py"),
                    "--fixture",
                    str(breached_path),
                    "--sla-hours",
                    "24",
                    "--now",
                    "2027-01-01T20:00:00Z",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(p_fail.returncode, 1, p_fail.stderr)
            self.assertIn("FAIL: 1 open PR(s) breached the 24h review SLA", p_fail.stdout)
            self.assertIn("PR #42", p_fail.stdout)
            self.assertIn("Simulated breached PR", p_fail.stdout)

            clean_path = Path(tmp) / "clean.json"
            clean_path.write_text(
                json.dumps({"pulls": [{"pr": _pr(43, created_at="2027-01-01T10:00:00Z", title="Fresh PR")}]}),
                encoding="utf-8",
            )
            p_pass = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "check_review_sla.py"),
                    "--fixture",
                    str(clean_path),
                    "--sla-hours",
                    "24",
                    "--now",
                    "2027-01-01T20:00:00Z",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(p_pass.returncode, 0, p_pass.stderr)
            self.assertIn("PASS:", p_pass.stdout)

    def test_live_http_mock_server_end_to_end(self):
        routes = {
            "/repos/owner/repo/pulls": [_pr(77, created_at="2026-12-30T20:00:00Z", title="Live HTTP breached PR")],
            "/repos/owner/repo/pulls/77/reviews": [],
            "/repos/owner/repo/issues/77/comments": [],
            "/repos/owner/repo/issues/77/events": [],
        }

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?", 1)[0]
                payload = routes.get(path)
                if payload is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            api_base = f"http://127.0.0.1:{server.server_port}"
            env = {
                **os.environ,
                "GITHUB_TOKEN": "test-token",
                "GITHUB_API_URL": api_base,
                "GITHUB_ACTIONS": "true",
            }
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "check_review_sla.py"),
                    "--repo",
                    "owner/repo",
                    "--sla-hours",
                    "24",
                    "--now",
                    "2027-01-01T20:00:00Z",
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIn("::error::", proc.stdout)
            self.assertIn("PR #77", proc.stdout)

            # Now simulate an approving review on PR #77 -> same CLI passes.
            routes["/repos/owner/repo/pulls/77/reviews"] = [
                {
                    "state": "APPROVED",
                    "submitted_at": "2026-12-31T00:00:00Z",
                    "commit_id": routes["/repos/owner/repo/pulls"][0]["head"]["sha"],
                    "user": {"login": "reviewer", "type": "User"},
                    "author_association": "OWNER",
                }
            ]
            proc_ok = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "check_review_sla.py"),
                    "--repo",
                    "owner/repo",
                    "--sla-hours",
                    "24",
                    "--now",
                    "2027-01-01T20:00:00Z",
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            self.assertIn("PASS:", proc_ok.stdout)
        finally:
            server.shutdown()
            server.server_close()


class CommitStatusTests(unittest.TestCase):
    def test_validate_status_context_rejects_empty_and_control_chars(self):
        self.assertEqual(sla.validate_status_context("review-sla"), "review-sla")
        for bad in ("", "   ", "review\nsla", "a" * 101, None):
            with self.subTest(context=bad):
                with self.assertRaises(ValueError):
                    sla.validate_status_context(bad)

    def test_build_commit_status_maps_each_sla_state(self):
        cases = [
            (
                sla.evaluate_pr(_pr(1, created_at="2026-12-20T00:00:00Z", draft=True), now=NOW),
                "success",
                "Draft PR",
            ),
            (
                sla.evaluate_pr(_pr(2, created_at="2027-01-01T10:00:00Z"), sla_hours=24.0, now=NOW),
                "success",
                "Within 24h review SLA",
            ),
            (
                sla.evaluate_pr(
                    _pr(3, created_at="2026-12-29T00:00:00Z"),
                    reviews=[
                        {
                            "state": "APPROVED",
                            "submitted_at": "2026-12-29T04:00:00Z",
                            "commit_id": "abcdef1234567890abcdef1234567890abcdef12",
                            "user": {"login": "reviewer", "type": "User"},
                            "author_association": "OWNER",
                        }
                    ],
                    sla_hours=24.0,
                    now=NOW,
                ),
                "success",
                "Reviewed on head SHA",
            ),
            (
                sla.evaluate_pr(_pr(4, created_at="2026-12-30T00:00:00Z"), sla_hours=24.0, now=NOW),
                "failure",
                "Past 24h review SLA",
            ),
        ]
        for result, expected_state, expected_snippet in cases:
            with self.subTest(status=result.status):
                payload = sla.build_commit_status(
                    result, target_url="https://github.com/owner/repo/actions/runs/1"
                )
                self.assertEqual(payload["context"], "review-sla")
                self.assertEqual(payload["state"], expected_state)
                self.assertIn(expected_snippet, payload["description"])
                self.assertLessEqual(len(payload["description"]), sla.MAX_STATUS_DESCRIPTION_LEN)
                self.assertEqual(payload["target_url"], "https://github.com/owner/repo/actions/runs/1")

        # Empty target_url is omitted from payload.
        no_url = sla.build_commit_status(cases[0][0])
        self.assertNotIn("target_url", no_url)

    def test_publish_commit_statuses_posts_per_pr_and_skips_unchanged(self):
        breached = sla.evaluate_pr(
            _pr(10, created_at="2026-12-30T00:00:00Z", head_sha="1111111234567890abcdef1234567890abcdef12"),
            sla_hours=24.0,
            now=NOW,
        )
        fresh = sla.evaluate_pr(
            _pr(11, created_at="2027-01-01T18:00:00Z", head_sha="2222222234567890abcdef1234567890abcdef12"),
            sla_hours=24.0,
            now=NOW,
        )
        stored: dict[str, list[dict[str, str]]] = {}
        posts: list[tuple[str, dict[str, str]]] = []

        def fake_get(url):
            sha = url.split("/commits/")[1].split("/status")[0]
            return 200, {"statuses": stored.get(sha, [])}, None

        def fake_post(url, payload):
            sha = url.rsplit("/", 1)[1]
            posts.append((sha, payload))
            stored[sha] = [payload]
            return 201, payload

        actions = sla.publish_commit_statuses(
            fake_get, fake_post, "owner", "repo", [breached, fresh]
        )
        self.assertEqual([a["action"] for a in actions], ["published", "published"])
        self.assertEqual(len(posts), 2)
        by_sha = dict(posts)
        self.assertEqual(by_sha[breached.head_sha]["context"], "review-sla")
        self.assertEqual(by_sha[breached.head_sha]["state"], "failure")
        self.assertEqual(by_sha[fresh.head_sha]["context"], "review-sla")
        self.assertEqual(by_sha[fresh.head_sha]["state"], "success")

        # Second run with identical states is idempotent (0 POSTs).
        posts.clear()
        actions2 = sla.publish_commit_statuses(
            fake_get, fake_post, "owner", "repo", [breached, fresh]
        )
        self.assertEqual([a["action"] for a in actions2], ["unchanged", "unchanged"])
        self.assertEqual(posts, [])

        # Once PR #10 is reviewed, only PR #10 flips to success.
        reviewed = sla.evaluate_pr(
            _pr(10, created_at="2026-12-30T00:00:00Z", head_sha=breached.head_sha),
            reviews=[
                {
                    "state": "APPROVED",
                    "submitted_at": "2027-01-01T19:00:00Z",
                    "commit_id": breached.head_sha,
                    "user": {"login": "reviewer", "type": "User"},
                    "author_association": "OWNER",
                }
            ],
            sla_hours=24.0,
            now=NOW,
        )
        actions3 = sla.publish_commit_statuses(
            fake_get, fake_post, "owner", "repo", [reviewed, fresh]
        )
        self.assertEqual([a["action"] for a in actions3], ["published", "unchanged"])
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][0], breached.head_sha)
        self.assertEqual(posts[0][1]["state"], "success")

    def test_publish_commit_statuses_fails_closed_on_missing_sha_or_http_error(self):
        missing_sha = sla.evaluate_pr(
            _pr(12, created_at="2027-01-01T18:00:00Z", head_sha=""),
            sla_hours=24.0,
            now=NOW,
        )
        with self.assertRaises(sla.ApiError):
            sla.publish_commit_statuses(
                lambda url: (200, {"statuses": []}, None),
                lambda url, payload: (201, payload),
                "owner",
                "repo",
                [missing_sha],
            )

        valid = sla.evaluate_pr(_pr(13, created_at="2027-01-01T18:00:00Z"), sla_hours=24.0, now=NOW)
        with self.assertRaises(sla.ApiError):
            sla.publish_commit_statuses(
                lambda url: (500, {}, None),
                lambda url, payload: (201, payload),
                "owner",
                "repo",
                [valid],
            )
        with self.assertRaises(sla.ApiError):
            sla.publish_commit_statuses(
                lambda url: (200, {"statuses": []}, None),
                lambda url, payload: (403, {"message": "forbidden"}),
                "owner",
                "repo",
                [valid],
            )

    def test_cli_rejects_publish_status_with_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            fix = Path(tmp) / "p.json"
            fix.write_text(json.dumps({"pulls": []}), encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                rc = sla.main(["--fixture", str(fix), "--publish-status"])
            self.assertEqual(rc, 2)
            self.assertIn("--publish-status", err.getvalue())

    def test_live_http_mock_server_publishes_per_pr_review_sla_statuses(self):
        breached_sha = "aaaaaaa234567890abcdef1234567890abcdef12"
        fresh_sha = "bbbbbbb234567890abcdef1234567890abcdef12"
        routes = {
            "/repos/owner/repo/pulls": [
                _pr(77, created_at="2026-12-30T20:00:00Z", head_sha=breached_sha, title="Overdue PR"),
                _pr(78, created_at="2027-01-01T18:00:00Z", head_sha=fresh_sha, title="Fresh PR"),
            ],
            "/repos/owner/repo/pulls/77/reviews": [],
            "/repos/owner/repo/issues/77/comments": [],
            "/repos/owner/repo/issues/77/events": [],
        }
        statuses_by_sha: dict[str, list[dict[str, str]]] = {}
        post_log: list[tuple[str, dict[str, str]]] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path.startswith("/repos/owner/repo/commits/") and path.endswith("/status"):
                    sha = path.split("/commits/")[1].split("/status")[0]
                    payload = {"statuses": statuses_by_sha.get(sha, [])}
                else:
                    payload = routes.get(path)
                if payload is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                path = self.path.split("?", 1)[0]
                if not path.startswith("/repos/owner/repo/statuses/"):
                    self.send_response(404)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                sha = path.rsplit("/", 1)[1]
                post_log.append((sha, data))
                statuses_by_sha[sha] = [data]
                body = json.dumps(data).encode("utf-8")
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            api_base = f"http://127.0.0.1:{server.server_port}"
            env = {
                **os.environ,
                "GITHUB_TOKEN": "test-token",
                "GITHUB_API_URL": api_base,
            }
            cmd = [
                sys.executable,
                str(SCRIPT_DIR / "check_review_sla.py"),
                "--repo",
                "owner/repo",
                "--sla-hours",
                "24",
                "--now",
                "2027-01-01T20:00:00Z",
                "--publish-status",
                "--target-url",
                "https://github.com/owner/repo/actions/runs/99",
            ]
            # First run: PR #77 fails status, PR #78 passes status, CLI exits 1 for repo gate.
            proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertEqual(len(post_log), 2)
            posted = dict(post_log)
            self.assertEqual(posted[breached_sha]["context"], "review-sla")
            self.assertEqual(posted[breached_sha]["state"], "failure")
            self.assertEqual(posted[fresh_sha]["context"], "review-sla")
            self.assertEqual(posted[fresh_sha]["state"], "success")
            self.assertEqual(
                posted[fresh_sha]["target_url"], "https://github.com/owner/repo/actions/runs/99"
            )

            # Second identical run: idempotent (no new POSTs).
            post_log.clear()
            proc_repeat = subprocess.run(cmd, capture_output=True, text=True, env=env)
            self.assertEqual(proc_repeat.returncode, 1, proc_repeat.stderr)
            self.assertEqual(post_log, [])

            # Review PR #77 -> CLI exits 0 and flips PR #77's review-sla status to success.
            routes["/repos/owner/repo/pulls/77/reviews"] = [
                {
                    "state": "APPROVED",
                    "submitted_at": "2027-01-01T19:00:00Z",
                    "commit_id": breached_sha,
                    "user": {"login": "reviewer", "type": "User"},
                    "author_association": "OWNER",
                }
            ]
            proc_ok = subprocess.run(cmd, capture_output=True, text=True, env=env)
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            self.assertEqual(len(post_log), 1)
            self.assertEqual(post_log[0][0], breached_sha)
            self.assertEqual(post_log[0][1]["context"], "review-sla")
            self.assertEqual(post_log[0][1]["state"], "success")
        finally:
            server.shutdown()
            server.server_close()


class WorkflowContractTests(unittest.TestCase):
    def test_review_sla_workflow_exists_and_wires_pr_gate(self):
        workflow = REPO_ROOT / ".github" / "workflows" / "review-sla.yml"
        self.assertTrue(workflow.is_file(), f"missing {workflow}")
        text = workflow.read_text(encoding="utf-8")
        self.assertIn("pull_request:", text)
        self.assertIn("check_review_sla.py", text)
        self.assertIn("test_check_review_sla.py", text)
        self.assertIn("pull-requests: read", text)
        self.assertIn("statuses: write", text)
        self.assertIn("--publish-status", text)
        self.assertIn("--status-context review-sla", text)
        self.assertIn("name: review-sla-gate", text)
        self.assertNotIn("name: review-sla\n", text)


if __name__ == "__main__":
    unittest.main()
