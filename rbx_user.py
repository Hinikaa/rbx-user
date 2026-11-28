#!/usr/bin/env python3
"""Roblox user lookup: username or ID in, profile summary out."""

from __future__ import annotations

import argparse
import calendar
from datetime import datetime, timezone
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

__version__ = "1.1.0"

UA = f"rbx-user/{__version__}"
TIMEOUT = 10
DEFAULT_RETRIES = 3
DEFAULT_BACKOFF = 1.0
MAX_RETRY_AFTER = 30.0
USERNAME_BATCH_LIMIT = 100

_ISO_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$"
)


def _should_use_color(no_color: bool = False) -> bool:
    """Return True when ANSI color output should be emitted."""
    if no_color or os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("TERM") == "dumb":
        return False
    return sys.stdout.isatty()


def _style(text: str, code: str, enabled: bool) -> str:
    """Wrap text with an ANSI SGR sequence when color is enabled."""
    if not enabled or not code:
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def _parse_retry_after(headers) -> float | None:
    """Parse numeric Retry-After header seconds, clamped to MAX_RETRY_AFTER."""
    if not headers:
        return None
    raw = headers.get("Retry-After")
    if not raw:
        return None
    try:
        delay = float(raw.strip())
    except (ValueError, AttributeError):
        return None
    if delay < 0:
        return 0.0
    return min(delay, MAX_RETRY_AFTER)


def _request_json(
    url: str,
    body: dict | None = None,
    method: str = "GET",
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF,
):
    """Perform an HTTP JSON request with exponential backoff on HTTP 429."""
    headers = {"User-Agent": UA}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < retries:
                retry_after = _parse_retry_after(exc.headers)
                delay = retry_after if retry_after is not None else backoff * (2**attempt)
                exc.close()
                time.sleep(delay)
                continue
            raise


def _get(url: str, retries: int = DEFAULT_RETRIES, backoff: float = DEFAULT_BACKOFF):
    return _request_json(url, method="GET", retries=retries, backoff=backoff)


def _post(url: str, body: dict, retries: int = DEFAULT_RETRIES, backoff: float = DEFAULT_BACKOFF):
    return _request_json(url, body=body, method="POST", retries=retries, backoff=backoff)


def _parse_iso_utc(timestamp: str) -> datetime | None:
    """Parse an ISO-8601 timestamp into a UTC-aware datetime (Python 3.10+ safe)."""
    if not timestamp or not isinstance(timestamp, str):
        return None
    normalized = timestamp.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        match = _ISO_RE.match(timestamp.strip())
        if not match:
            return None
        year, month, day, hour, minute, second = (int(g) for g in match.groups())
        return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


def _add_months(d, total_months: int):
    """Advance a date by total_months, clamping day to the target month's length."""
    zero_month = (d.month - 1) + total_months
    year = d.year + zero_month // 12
    month = (zero_month % 12) + 1
    max_day = calendar.monthrange(year, month)[1]
    return d.replace(year=year, month=month, day=min(d.day, max_day))


def calculate_account_age(created: str | None, now: datetime | None = None) -> dict | None:
    """Calculate exact calendar account age (years, months, days) from ISO timestamp."""
    created_dt = _parse_iso_utc(created) if created else None
    if created_dt is None:
        return None

    ref_dt = now if now is not None else datetime.now(timezone.utc)
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=timezone.utc)
    else:
        ref_dt = ref_dt.astimezone(timezone.utc)

    start = created_dt.date()
    end = ref_dt.date()

    if end <= start:
        return {"years": 0, "months": 0, "days": 0, "text": "0y 0m 0d"}

    total_months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        total_months -= 1

    anchor = _add_months(start, total_months)
    days = (end - anchor).days
    years, months = divmod(total_months, 12)

    return {
        "years": years,
        "months": months,
        "days": days,
        "text": f"{years}y {months}m {days}d",
    }


def resolve_id(user: str) -> int:
    """Resolve a single username or numeric ID string to a numeric Roblox user ID."""
    cleaned = user.strip()
    if not cleaned:
        raise LookupError("empty username or ID")
    if cleaned.isdigit():
        return int(cleaned)
    data = _post(
        "https://users.roblox.com/v1/usernames/users",
        {"usernames": [cleaned], "excludeBannedUsers": False},
    )
    hits = data.get("data", [])
    if not hits:
        raise LookupError(f"no user found with username '{cleaned}'")
    return hits[0]["id"]


def resolve_users(users: list[str]) -> list[tuple[str, int | None, str | None]]:
    """Resolve a batch of usernames or numeric IDs while preserving input order.

    Returns a list of (original_input, user_id_or_None, error_message_or_None).
    """
    usernames_to_query: list[str] = []
    seen_lower: set[str] = set()

    for raw in users:
        cleaned = raw.strip()
        if cleaned and not cleaned.isdigit():
            key = cleaned.lower()
            if key not in seen_lower:
                seen_lower.add(key)
                usernames_to_query.append(cleaned)

    resolved_map: dict[str, int] = {}
    for idx in range(0, len(usernames_to_query), USERNAME_BATCH_LIMIT):
        chunk = usernames_to_query[idx : idx + USERNAME_BATCH_LIMIT]
        data = _post(
            "https://users.roblox.com/v1/usernames/users",
            {"usernames": chunk, "excludeBannedUsers": False},
        )
        for hit in data.get("data", []):
            uid = hit.get("id")
            if uid is None:
                continue
            req_name = hit.get("requestedUsername")
            name = hit.get("name")
            if req_name:
                resolved_map[req_name.lower()] = uid
            if name:
                resolved_map.setdefault(name.lower(), uid)

    results: list[tuple[str, int | None, str | None]] = []
    for raw in users:
        cleaned = raw.strip()
        if not cleaned:
            results.append((raw, None, "empty username or ID"))
        elif cleaned.isdigit():
            results.append((raw, int(cleaned), None))
        else:
            uid = resolved_map.get(cleaned.lower())
            if uid is None:
                results.append((raw, None, f"no user found with username '{cleaned}'"))
            else:
                results.append((raw, uid, None))
    return results


def fetch_profile(user_id: int, now: datetime | None = None) -> dict:
    """Fetch a Roblox user's profile, graph counts, account age, and headshot URL."""
    profile = _get(f"https://users.roblox.com/v1/users/{user_id}")

    def safe_count(url: str) -> int | None:
        try:
            return _get(url).get("count")
        except Exception as exc:
            if hasattr(exc, "close"):
                exc.close()
            return None

    friends = safe_count(f"https://friends.roblox.com/v1/users/{user_id}/friends/count")
    followers = safe_count(f"https://friends.roblox.com/v1/users/{user_id}/followers/count")
    following = safe_count(f"https://friends.roblox.com/v1/users/{user_id}/followings/count")

    avatar_url = None
    try:
        thumb = _get(
            f"https://thumbnails.roblox.com/v1/users/avatar-headshot"
            f"?userIds={user_id}&size=420x420&format=Png&isCircular=false"
        )
        thumb_data = thumb.get("data", [])
        if thumb_data:
            avatar_url = thumb_data[0].get("imageUrl")
    except Exception as exc:
        if hasattr(exc, "close"):
            exc.close()

    created = profile.get("created")
    account_age = calculate_account_age(created, now=now)

    return {
        "id": profile.get("id"),
        "name": profile.get("name"),
        "displayName": profile.get("displayName"),
        "description": profile.get("description"),
        "created": created,
        "accountAge": account_age,
        "isBanned": profile.get("isBanned"),
        "hasVerifiedBadge": bool(profile.get("hasVerifiedBadge", False)),
        "friends": friends,
        "followers": followers,
        "following": following,
        "avatarUrl": avatar_url,
    }


def _format_count(value: int | None) -> str:
    return f"{value:,}" if value is not None else "n/a"


def format_human(profile: dict, color: bool | None = None) -> str:
    """Format a profile dictionary as a colored terminal summary card."""
    use_color = _should_use_color() if color is None else color

    accent = "35"       # #bb9af7 lavender/purple
    bright = "1;97"     # bold white
    cyan = "36"         # #7dcfff
    green = "32"        # #9ece6a
    yellow = "33"       # #e0af68
    red = "1;31"        # #f7768e bold
    dim = "90"          # #565f89

    display = profile.get("displayName") or profile.get("name") or "Unknown"
    username = profile.get("name") or "unknown"
    uid = profile.get("id")

    badges = []
    if profile.get("hasVerifiedBadge"):
        badges.append(_style("[verified]", cyan, use_color))
    if profile.get("isBanned"):
        badges.append(_style("[banned/terminated]", red, use_color))
    badge_str = ("  " + " ".join(badges)) if badges else ""

    header_title = (
        f"{_style(display, bright, use_color)} "
        f"{_style(f'(@{username})', accent, use_color)}  "
        f"{_style(f'id={uid}', dim, use_color)}"
        f"{badge_str}"
    )

    plain_header = f"{display} (@{username})  id={uid}"
    rule_len = max(56, min(68, len(plain_header) + 12))
    top_border = _style("╭─ ", accent, use_color) + header_title
    bot_border = _style("╰" + "─" * rule_len, accent, use_color)
    bar = _style("│", accent, use_color)

    lines = [top_border]

    created = profile.get("created") or "unknown"
    created_date = created.split("T", 1)[0] if "T" in created else created
    age = profile.get("accountAge")
    if age:
        age_part = _style(f"({age['text']})", yellow, use_color)
        created_val = f"{created_date}  {age_part}"
    else:
        created_val = created_date
    lines.append(f"{bar}  {_style('Created', cyan, use_color)}    {created_val}")

    friends_str = _style(_format_count(profile.get("friends")), green, use_color)
    followers_str = _style(_format_count(profile.get("followers")), green, use_color)
    following_str = _style(_format_count(profile.get("following")), green, use_color)
    lines.append(
        f"{bar}  {_style('Friends', cyan, use_color)}    {friends_str}   "
        f"{_style('Followers', cyan, use_color)}  {followers_str}   "
        f"{_style('Following', cyan, use_color)}  {following_str}"
    )

    bio = profile.get("description")
    if bio:
        first_line = bio.splitlines()[0].strip()
        if len(first_line) > 58:
            first_line = first_line[:55] + "..."
        if first_line:
            lines.append(f"{bar}  {_style('Bio', cyan, use_color)}        {first_line}")

    avatar = profile.get("avatarUrl")
    if avatar:
        lines.append(f"{bar}  {_style('Avatar', cyan, use_color)}     {_style(avatar, dim, use_color)}")

    lines.append(bot_border)
    return "\n".join(lines)


def print_human(profile: dict, color: bool | None = None) -> None:
    """Print a colored terminal profile summary card to stdout."""
    print(format_human(profile, color=color))


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="rbx-user",
        description="Look up one or more Roblox users by username or numeric ID.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  rbx-user Roblox\n"
            "  rbx-user Roblox 156 builderman\n"
            "  rbx-user Roblox --json\n"
            "  rbx-user Roblox --no-color"
        ),
    )
    parser.add_argument(
        "users",
        nargs="+",
        metavar="USER",
        help="username(s) or numeric user ID(s)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print JSON instead of profile summary cards",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="disable ANSI colors (also honors NO_COLOR)",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for rbx-user."""
    parser = build_parser()
    args = parser.parse_args(argv)

    use_color = _should_use_color(no_color=args.no_color)

    try:
        resolved = resolve_users(args.users)
    except urllib.error.HTTPError as exc:
        print(f"error: Roblox API returned {exc.code}", file=sys.stderr)
        exc.close()
        return 1
    except urllib.error.URLError as exc:
        print(f"error: could not reach Roblox API ({exc.reason})", file=sys.stderr)
        return 1

    profiles: list[dict] = []
    had_error = False

    for target, user_id, err in resolved:
        if err is not None or user_id is None:
            print(f"error: {err}", file=sys.stderr)
            had_error = True
            continue
        try:
            profiles.append(fetch_profile(user_id))
        except urllib.error.HTTPError as exc:
            print(f"error: failed to fetch '{target}' (Roblox API returned {exc.code})", file=sys.stderr)
            exc.close()
            had_error = True
        except urllib.error.URLError as exc:
            print(f"error: could not reach Roblox API ({exc.reason})", file=sys.stderr)
            had_error = True

    if profiles:
        if args.json:
            payload = profiles[0] if len(args.users) == 1 else profiles
            print(json.dumps(payload, indent=2))
        else:
            for idx, profile in enumerate(profiles):
                if idx > 0:
                    print()
                print_human(profile, color=use_color)

    return 1 if had_error or not profiles else 0


if __name__ == "__main__":
    sys.exit(main())
