<div align="center">
  <img src="logo.png" alt="rbx-user logo" width="110" />
  <h1>rbx-user</h1>
  <p>Zero-dependency Roblox user lookup CLI with batch resolution, exact account age math, and HTTP 429 backoff.</p>

  <p>
    <a href="https://github.com/Hinikaa/rbx-user/actions/workflows/ci.yml"><img src="https://github.com/Hinikaa/rbx-user/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-bb9af7.svg" alt="License: MIT" /></a>
    <img src="https://img.shields.io/badge/python-3.10%2B-7aa2f7.svg" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS-9ece6a.svg" alt="Platform: Linux | macOS" />
  </p>

  <img src="demo.gif" alt="rbx-user demo" />
</div>

## What is rbx-user?

`rbx-user` is a single-file, standard-library-only Python CLI for inspecting Roblox accounts from the terminal. Pass one or more usernames or numeric user IDs and get back a color-coded profile summary card—display name, verification/ban status, exact calendar account age, friend graph counts, bio, and avatar headshot URL—or pipe structured JSON straight into `jq` and scripts.

## Install

Run directly with Python 3.10+ (no packages to install):

```bash
git clone https://github.com/Hinikaa/rbx-user.git
cd rbx-user
python3 rbx_user.py Roblox
```

Or install the `rbx-user` console script into your environment:

```bash
pip install .
rbx-user --version
```

## Quick tour

Look up a single user by username or numeric ID:

```bash
rbx-user Roblox
rbx-user 156
```

Batch multiple usernames and IDs in one command (usernames are deduplicated and resolved in batches of up to 100):

```bash
rbx-user Roblox 156 builderman
```

Emit machine-readable JSON (object for one target, array for multiple targets):

```bash
rbx-user Roblox --json
rbx-user Roblox 156 --json | jq '.[].followers'
```

Disable ANSI colors explicitly or via environment variable:

```bash
rbx-user Roblox --no-color
NO_COLOR=1 rbx-user Roblox
```

## Options & reference

| Flag / Argument | Description |
| :--- | :--- |
| `USER [USER ...]` | One or more Roblox usernames or numeric user IDs |
| `--json` | Output JSON instead of terminal summary cards |
| `--no-color` | Disable ANSI colors (also honors `NO_COLOR`, `TERM=dumb`, and non-TTY stdout) |
| `-V`, `--version` | Print `rbx-user 1.1.0` and exit |
| `-h`, `--help` | Show CLI help and usage examples |

### Environment variables

- `NO_COLOR` — when non-empty, disables ANSI escape codes in terminal cards.
- `FORCE_COLOR` — when non-empty (and `NO_COLOR` / `--no-color` are unset), forces ANSI colors even when stdout is piped.

### Exit codes

- `0` — all requested users resolved and fetched cleanly.
- `1` — one or more targets failed to resolve, returned an HTTP error, or the Roblox API could not be reached (partial batch successes are still printed before exiting `1`).

## What rbx-user doesn't do

- **No authentication or cookies** — queries public Roblox user, friends, and thumbnails endpoints only; never touches `.ROBLOSECURITY` or private account data.
- **No caching daemon or database** — every invocation makes live requests and exits immediately.
- **No heavy dependencies** — avoids `requests`, `httpx`, `rich`, or async frameworks so it works on any stock Python 3.10+ install.
- **No scraping** — relies purely on Roblox's JSON APIs.

## How it compares

| Feature | `rbx-user` | `curl` + `jq` | Full Roblox SDKs |
| :--- | :---: | :---: | :---: |
| Zero third-party dependencies | Yes | Requires `jq` | No (`aiohttp`/`httpx`) |
| Single-call batch username lookup | Yes (up to 100/req) | Manual | Varies |
| Exact calendar account age | Yes (`Yy Mm Dd`) | Manual | Rarely |
| Automatic HTTP 429 retry + `Retry-After` | Yes | Manual | Varies |
| Tolerates flaky friend/avatar endpoints | Yes (`n/a` / `null`) | Fails pipeline | Often raises |

## Under the hood

1. **Batch username resolution** — numeric IDs bypass the username API completely; usernames are deduplicated case-insensitively and resolved in chunks of 100 via `POST https://users.roblox.com/v1/usernames/users` while preserving your input order.
2. **Resilient profile assembly** — `fetch_profile` loads the core profile from `users.roblox.com/v1/users/{id}`, then independently queries friends, followers, followings, and `420x420` PNG headshot URLs so transient count/thumbnail errors degrade gracefully to `None` (`n/a`).
3. **Rate-limit handling** — `_request_json` retries `HTTP 429` up to 3 times (`1s`, `2s`, `4s` exponential backoff) and respects numeric `Retry-After` headers clamped to 30 seconds.
4. **Calendar account age** — `calculate_account_age` computes exact `(years, months, days)` from the UTC creation timestamp with leap-day and month-end clamping.

## License

MIT — see [LICENSE](LICENSE).
