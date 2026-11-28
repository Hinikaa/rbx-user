#!/usr/bin/env python3
"""Unit tests for rbx_user using mocked urllib responses."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from email.message import Message
import io
import json
import os
import unittest
from unittest.mock import patch
import urllib.error

import rbx_user


class FakeHTTPResponse:
    """Minimal context-manager mock for urllib.request.urlopen responses."""

    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def make_http_error(url: str, code: int, headers: dict | None = None) -> urllib.error.HTTPError:
    msg = Message()
    for k, v in (headers or {}).items():
        msg[k] = v
    return urllib.error.HTTPError(url, code, f"HTTP {code}", msg, io.BytesIO(b""))


def sample_user_payload(
    user_id: int = 1,
    name: str = "Roblox",
    display_name: str = "Roblox",
    created: str = "2006-02-27T21:06:40.3Z",
    is_banned: bool = False,
    verified: bool = True,
    description: str = "Welcome to the Roblox profile!",
) -> dict:
    return {
        "id": user_id,
        "name": name,
        "displayName": display_name,
        "description": description,
        "created": created,
        "isBanned": is_banned,
        "hasVerifiedBadge": verified,
    }


def build_router(
    username_map: dict[str, dict] | None = None,
    profiles: dict[int, dict] | None = None,
    counts: dict[tuple[int, str], int | Exception] | None = None,
    avatars: dict[int, str | Exception] | None = None,
):
    """Build a stateful urlopen router for mocked Roblox API endpoints."""
    username_map = {k.lower(): v for k, v in (username_map or {}).items()}
    profiles = profiles or {}
    counts = counts or {}
    avatars = avatars or {}
    calls: list[tuple[str, str, dict | None]] = []

    def fake_urlopen(req, timeout=10):
        url = req.full_url
        method = req.get_method()
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        calls.append((method, url, body))

        if url == "https://users.roblox.com/v1/usernames/users" and method == "POST":
            hits = []
            for uname in body.get("usernames", []):
                entry = username_map.get(uname.lower())
                if entry:
                    hits.append(
                        {
                            "requestedUsername": uname,
                            "id": entry["id"],
                            "name": entry["name"],
                            "displayName": entry.get("displayName", entry["name"]),
                        }
                    )
            return FakeHTTPResponse({"data": hits})

        if url.startswith("https://users.roblox.com/v1/users/"):
            uid = int(url.rsplit("/", 1)[-1])
            if uid not in profiles:
                raise make_http_error(url, 404)
            return FakeHTTPResponse(profiles[uid])

        if url.startswith("https://friends.roblox.com/v1/users/"):
            parts = url.split("/")
            uid = int(parts[5])
            kind = parts[6]  # friends, followers, followings
            val = counts.get((uid, kind), 0)
            if isinstance(val, Exception):
                raise val
            return FakeHTTPResponse({"count": val})

        if url.startswith("https://thumbnails.roblox.com/v1/users/avatar-headshot"):
            uid_str = url.split("userIds=", 1)[1].split("&", 1)[0]
            uid = int(uid_str)
            val = avatars.get(uid, f"https://tr.rbxcdn.com/headshot/{uid}.png")
            if isinstance(val, Exception):
                raise val
            return FakeHTTPResponse({"data": [{"targetId": uid, "imageUrl": val}]})

        raise AssertionError(f"Unexpected URL in mock: {method} {url}")

    return fake_urlopen, calls


class TestAccountAgeMath(unittest.TestCase):
    def test_exact_years_months_days(self):
        now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
        age = rbx_user.calculate_account_age("2006-02-27T21:06:40.3Z", now=now)
        self.assertEqual(age, {"years": 20, "months": 9, "days": 1, "text": "20y 9m 1d"})

    def test_leap_day_and_month_end_clamping(self):
        # Feb 29 -> Feb 28 next non-leap year is 11m 30d (not yet 1y)
        age_before = rbx_user.calculate_account_age(
            "2024-02-29T00:00:00Z",
            now=datetime(2025, 2, 28, 12, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(age_before, {"years": 0, "months": 11, "days": 30, "text": "0y 11m 30d"})

        # Feb 29 -> Mar 1 next year is 1y 0m 1d
        age_after = rbx_user.calculate_account_age(
            "2024-02-29T00:00:00Z",
            now=datetime(2025, 3, 1, 12, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(age_after, {"years": 1, "months": 0, "days": 1, "text": "1y 0m 1d"})

        # Jan 31 -> Mar 1 (leap year Feb has 29 days) -> 1m 1d
        age_jan31 = rbx_user.calculate_account_age(
            "2020-01-31T08:00:00+00:00",
            now=datetime(2020, 3, 1, 0, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(age_jan31, {"years": 0, "months": 1, "days": 1, "text": "0y 1m 1d"})

    def test_future_and_invalid_timestamps(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(
            rbx_user.calculate_account_age("2030-01-01T00:00:00Z", now=now),
            {"years": 0, "months": 0, "days": 0, "text": "0y 0m 0d"},
        )
        self.assertIsNone(rbx_user.calculate_account_age(None, now=now))
        self.assertIsNone(rbx_user.calculate_account_age("not-a-date", now=now))


class TestResolutionAndBatch(unittest.TestCase):
    def test_numeric_id_skips_username_endpoint(self):
        router, calls = build_router()
        with patch("urllib.request.urlopen", side_effect=router):
            self.assertEqual(rbx_user.resolve_id("156"), 156)
        self.assertEqual(calls, [])

    def test_username_resolution_and_missing_user(self):
        router, calls = build_router(
            username_map={"Roblox": {"id": 1, "name": "Roblox"}},
        )
        with patch("urllib.request.urlopen", side_effect=router):
            self.assertEqual(rbx_user.resolve_id("roblox"), 1)
            with self.assertRaises(LookupError):
                rbx_user.resolve_id("nobody_here_12345")
        self.assertEqual(len(calls), 2)

    def test_batch_resolution_preserves_order_and_deduplicates(self):
        router, calls = build_router(
            username_map={
                "Roblox": {"id": 1, "name": "Roblox"},
                "builderman": {"id": 156, "name": "builderman"},
            }
        )
        with patch("urllib.request.urlopen", side_effect=router):
            res = rbx_user.resolve_users(["Roblox", "42", "roblox", "missing", "builderman"])

        self.assertEqual(
            res,
            [
                ("Roblox", 1, None),
                ("42", 42, None),
                ("roblox", 1, None),
                ("missing", None, "no user found with username 'missing'"),
                ("builderman", 156, None),
            ],
        )
        # Only one batched POST call with deduplicated usernames
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2]["usernames"], ["Roblox", "missing", "builderman"])

    def test_batch_resolution_chunks_over_limit(self):
        names = [f"user_{i}" for i in range(105)]
        umap = {n: {"id": i + 1, "name": n} for i, n in enumerate(names)}
        router, calls = build_router(username_map=umap)
        with patch("urllib.request.urlopen", side_effect=router):
            res = rbx_user.resolve_users(names)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(calls[0][2]["usernames"]), 100)
        self.assertEqual(len(calls[1][2]["usernames"]), 5)
        self.assertEqual(res[104], ("user_104", 105, None))


class TestRetryBackoffAndErrors(unittest.TestCase):
    def test_429_exponential_backoff_recovers(self):
        url = "https://users.roblox.com/v1/users/1"
        attempts = {"n": 0}

        def flaky_urlopen(req, timeout=10):
            attempts["n"] += 1
            if attempts["n"] <= 2:
                raise make_http_error(req.full_url, 429)
            return FakeHTTPResponse(sample_user_payload(1))

        with patch("urllib.request.urlopen", side_effect=flaky_urlopen), patch(
            "rbx_user.time.sleep"
        ) as mock_sleep:
            data = rbx_user._get(url, retries=3, backoff=1.0)

        self.assertEqual(data["id"], 1)
        self.assertEqual(attempts["n"], 3)
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [1.0, 2.0])

    def test_429_respects_retry_after_header(self):
        attempts = {"n": 0}

        def flaky_urlopen(req, timeout=10):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise make_http_error(req.full_url, 429, headers={"Retry-After": "4"})
            return FakeHTTPResponse({"data": [{"id": 1}]})

        with patch("urllib.request.urlopen", side_effect=flaky_urlopen), patch(
            "rbx_user.time.sleep"
        ) as mock_sleep:
            res = rbx_user._post("https://users.roblox.com/v1/usernames/users", {"usernames": ["Roblox"]})

        self.assertEqual(res["data"][0]["id"], 1)
        mock_sleep.assert_called_once_with(4.0)

    def test_429_exhausted_raises_http_error(self):
        def always_429(req, timeout=10):
            raise make_http_error(req.full_url, 429)

        with patch("urllib.request.urlopen", side_effect=always_429), patch(
            "rbx_user.time.sleep"
        ) as mock_sleep:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                rbx_user._get("https://users.roblox.com/v1/users/1", retries=2, backoff=0.5)

        try:
            self.assertEqual(ctx.exception.code, 429)
            self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [0.5, 1.0])
        finally:
            ctx.exception.close()

    def test_counts_and_avatar_fail_silently_to_none(self):
        router, _ = build_router(
            profiles={1: sample_user_payload(1, is_banned=True)},
            counts={
                (1, "friends"): RuntimeError("boom"),
                (1, "followers"): make_http_error("https://friends.roblox.com", 500),
                (1, "followings"): 7,
            },
            avatars={1: urllib.error.URLError("timeout")},
        )
        with patch("urllib.request.urlopen", side_effect=router):
            profile = rbx_user.fetch_profile(
                1, now=datetime(2026, 11, 28, tzinfo=timezone.utc)
            )
        self.assertIsNone(profile["friends"])
        self.assertIsNone(profile["followers"])
        self.assertEqual(profile["following"], 7)
        self.assertIsNone(profile["avatarUrl"])
        self.assertTrue(profile["isBanned"])
        self.assertEqual(profile["accountAge"]["text"], "20y 9m 1d")


class TestCLIAndFormatting(unittest.TestCase):
    def test_single_json_output_preserves_object_shape(self):
        router, _ = build_router(
            username_map={"Roblox": {"id": 1, "name": "Roblox"}},
            profiles={1: sample_user_payload(1)},
            counts={(1, "friends"): 0, (1, "followers"): 16940287, (1, "followings"): 0},
        )
        out, err = io.StringIO(), io.StringIO()
        with patch("urllib.request.urlopen", side_effect=router):
            with redirect_stdout(out), redirect_stderr(err):
                code = rbx_user.main(["Roblox", "--json"])

        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        parsed = json.loads(out.getvalue())
        self.assertIsInstance(parsed, dict)
        self.assertEqual(parsed["id"], 1)
        self.assertEqual(parsed["followers"], 16940287)
        self.assertIn("accountAge", parsed)

    def test_batch_json_output_and_partial_error(self):
        router, _ = build_router(
            username_map={"Roblox": {"id": 1, "name": "Roblox"}},
            profiles={
                1: sample_user_payload(1),
                156: sample_user_payload(156, name="builderman", display_name="builderman"),
            },
            counts={(1, "followers"): 10, (156, "followers"): 20},
        )
        out, err = io.StringIO(), io.StringIO()
        with patch("urllib.request.urlopen", side_effect=router):
            with redirect_stdout(out), redirect_stderr(err):
                code = rbx_user.main(["Roblox", "ghost_user", "156", "--json"])

        self.assertEqual(code, 1)
        self.assertIn("ghost_user", err.getvalue())
        parsed = json.loads(out.getvalue())
        self.assertIsInstance(parsed, list)
        self.assertEqual([p["id"] for p in parsed], [1, 156])

    def test_color_flags_and_no_color_env(self):
        router, _ = build_router(
            profiles={1: sample_user_payload(1, is_banned=True)},
            counts={(1, "friends"): 2, (1, "followers"): 1000, (1, "followings"): 3},
        )
        # FORCE_COLOR emits ANSI escapes
        out_color = io.StringIO()
        with patch("urllib.request.urlopen", side_effect=router), patch.dict(
            os.environ, {"FORCE_COLOR": "1"}, clear=False
        ):
            os.environ.pop("NO_COLOR", None)
            with redirect_stdout(out_color):
                code = rbx_user.main(["1"])
        self.assertEqual(code, 0)
        self.assertIn("\x1b[", out_color.getvalue())
        self.assertIn("[banned/terminated]", out_color.getvalue())
        self.assertIn("1,000", out_color.getvalue())

        # --no-color overrides FORCE_COLOR
        out_plain = io.StringIO()
        with patch("urllib.request.urlopen", side_effect=router), patch.dict(
            os.environ, {"FORCE_COLOR": "1"}, clear=False
        ):
            with redirect_stdout(out_plain):
                code = rbx_user.main(["1", "--no-color"])
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b[", out_plain.getvalue())
        self.assertIn("Roblox (@Roblox)  id=1", out_plain.getvalue())

        # NO_COLOR env overrides FORCE_COLOR
        out_env = io.StringIO()
        with patch("urllib.request.urlopen", side_effect=router), patch.dict(
            os.environ, {"FORCE_COLOR": "1", "NO_COLOR": "1"}, clear=False
        ):
            with redirect_stdout(out_env):
                code = rbx_user.main(["1"])
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b[", out_env.getvalue())

    def test_network_and_http_errors(self):
        out, err = io.StringIO(), io.StringIO()
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with redirect_stdout(out), redirect_stderr(err):
                code = rbx_user.main(["Roblox"])
        self.assertEqual(code, 1)
        self.assertIn("could not reach Roblox API", err.getvalue())

        out, err = io.StringIO(), io.StringIO()
        with patch(
            "urllib.request.urlopen",
            side_effect=make_http_error("https://users.roblox.com/v1/users/999999", 404),
        ):
            with redirect_stdout(out), redirect_stderr(err):
                code = rbx_user.main(["999999"])
        self.assertEqual(code, 1)
        self.assertIn("Roblox API returned 404", err.getvalue())

    def test_help_and_version_exit_zero(self):
        for flag in ("--help", "--version"):
            out = io.StringIO()
            with redirect_stdout(out):
                with self.assertRaises(SystemExit) as ctx:
                    rbx_user.main([flag])
            self.assertEqual(ctx.exception.code, 0)
            self.assertTrue(out.getvalue().strip())


if __name__ == "__main__":
    unittest.main()
