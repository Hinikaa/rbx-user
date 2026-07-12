#!/usr/bin/env python3
"""Roblox user lookup: username or ID in, profile summary out."""

import argparse
import json
import sys
import urllib.error
import urllib.request

UA = "rbx-user/1.0"
TIMEOUT = 10


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.load(resp)


def _post(url, body):
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"User-Agent": UA, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.load(resp)


def resolve_id(user):
    """user is either a numeric ID (string) or a username."""
    if user.isdigit():
        return int(user)
    data = _post(
        "https://users.roblox.com/v1/usernames/users",
        {"usernames": [user], "excludeBannedUsers": False},
    )
    hits = data.get("data", [])
    if not hits:
        raise LookupError(f"no user found with username '{user}'")
    return hits[0]["id"]


def fetch_profile(user_id):
    profile = _get(f"https://users.roblox.com/v1/users/{user_id}")

    def safe_count(url):
        try:
            return _get(url).get("count")
        except Exception:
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
    except Exception:
        pass

    return {
        "id": profile.get("id"),
        "name": profile.get("name"),
        "displayName": profile.get("displayName"),
        "description": profile.get("description"),
        "created": profile.get("created"),
        "isBanned": profile.get("isBanned"),
        "friends": friends,
        "followers": followers,
        "following": following,
        "avatarUrl": avatar_url,
    }


def print_human(profile):
    print(f"{profile['displayName']} (@{profile['name']})  id={profile['id']}")
    if profile["isBanned"]:
        print("  ** account is banned/terminated **")
    print(f"  created:   {profile['created']}")
    if profile["description"]:
        first_line = profile["description"].splitlines()[0]
        print(f"  bio:       {first_line}")
    print(f"  friends:   {profile['friends']}")
    print(f"  followers: {profile['followers']}")
    print(f"  following: {profile['following']}")
    if profile["avatarUrl"]:
        print(f"  avatar:    {profile['avatarUrl']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Look up a Roblox user by username or ID.")
    parser.add_argument("user", help="username or numeric user ID")
    parser.add_argument("--json", action="store_true", help="print raw JSON instead of a human summary")
    args = parser.parse_args(argv)

    try:
        user_id = resolve_id(args.user)
        profile = fetch_profile(user_id)
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except urllib.error.HTTPError as e:
        print(f"error: Roblox API returned {e.code}", file=sys.stderr)
        return 1
    except urllib.error.URLError as e:
        print(f"error: could not reach Roblox API ({e.reason})", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(profile, indent=2))
    else:
        print_human(profile)
    return 0


if __name__ == "__main__":
    sys.exit(main())
