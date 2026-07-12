# rbx-user

Roblox user lookup CLI. Username or numeric ID in, profile summary out:
display name, bio, account age, friend/follower/following counts, avatar.

## Overview

Zero dependencies, standard library only. Resolves a username to an ID via
the same endpoint Roblox's own site uses, then pulls the profile, friend
graph counts, and headshot thumbnail with a handful of plain requests.

## Usage

```
python3 rbx_user.py <username-or-id>
python3 rbx_user.py <username-or-id> --json
```

## Example

```
$ python3 rbx_user.py Roblox
Roblox (@Roblox)  id=1
  created:   2006-02-27T21:06:40.3Z
  bio:       Welcome to the Roblox profile!...
  friends:   0
  followers: 16940287
  following: 0
  avatar:    https://tr.rbxcdn.com/...
```

## Notes

- Friend/follower/following counts are fetched independently and each
  fail silently to `null` rather than aborting the whole lookup -- those
  endpoints occasionally 429 under load and shouldn't take down a name
  lookup that otherwise succeeded.
- Banned/terminated accounts still resolve; the summary flags them.

## License

MIT, see `LICENSE`.
