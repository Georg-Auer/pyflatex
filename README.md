# pyflatex

[![CI](https://github.com/Georg-Auer/pyflatex/actions/workflows/ci.yml/badge.svg)](https://github.com/Georg-Auer/pyflatex/actions/workflows/ci.yml)

Unofficial Python client to export your **Flatex / flatexDEGIRO** securities
transaction history (*Depotumsätze*) as CSV — no browser, no manual clicking.

It replicates the Flatex WebFiliale login + export flow over plain HTTP, so you
can pull your full transaction history programmatically (e.g. for a portfolio
tracker, tax prep, or Portfolio Performance).

> ⚠️ **Unofficial & use at your own risk.** This is not affiliated with or
> endorsed by Flatex/flatexDEGIRO. It relies on the undocumented WebFiliale and
> may break if Flatex changes their site. Automated access may be against
> Flatex's terms of service — you are responsible for your own use. No warranty.

## Why

Flatex has no official API for transaction history, and existing community tools
only fetch holdings or PDFs. `pyflatex` exports the structured **Depotumsätze
CSV** — including corporate actions (splits, mergers, capital changes) — the
same file you'd get from the manual UI export.

## Install

```bash
pip install pyflatex          # core
pip install "pyflatex[keyring]"   # + OS keychain support for credentials
```

(Pre-release: install from source with `pip install .` in a checkout.)

## Usage

### CLI

```bash
# credentials via flags
pyflatex --user 1234567 --password 'secret' --start 01.01.2020 -o transactions.csv

# or via environment variables
export FLATEX_USER=1234567 FLATEX_PASS=secret
pyflatex --start 01.01.2020 -o transactions.csv

# or via the OS keychain (no secrets on the command line / in env)
keyring set pyflatex user        # your customer number
keyring set pyflatex password
pyflatex -o transactions.csv -v
```

Key options: `--country {at,de}`, `--start`/`--end` (dd.mm.yyyy),
`--deposit-index` (0 = all depots), `-o` (output file or `-` for stdout),
`-v` (verbose).

### Library

```python
from pyflatex import FlatexClient

client = FlatexClient(country="at", verbose=True)
csv_bytes = client.export("1234567", "secret", start="01.01.2020", end="31.12.2024")
open("transactions.csv", "wb").write(csv_bytes)
```

The returned bytes are the raw WebFiliale CSV (semicolon-separated,
windows-1252 encoded).

## Important caveats

- **Residential IP required.** Flatex's edge is behind a WAF (Myra) that blocks
  datacenter IP ranges, so this typically fails from CI runners and cloud VMs
  with a `503`. Run it from a normal home/office connection.
- **`at` is verified; `de` is best-effort.** The Austrian platform is tested
  against a real account. The German endpoints are a reasonable guess and may
  need adjusting — issues/PRs with confirmation are very welcome. You can also
  override endpoints directly with `--host/--app/--login-app`.
- **No 2FA for reading.** Flatex requires 2FA only for placing orders, not for
  reading account data, so login is just customer number + password. (This is
  the opposite of Trade Republic, which does 2FA on login.)
- **Credentials** are read from `--user/--password`, the `FLATEX_USER` /
  `FLATEX_PASS` env vars, or the OS keychain (via the optional `keyring`
  extra) — never stored by this tool.

## How it works

1. `GET` the login page to seed WAF/session cookies.
2. `POST` customer number + password to the SSO endpoint; follow the redirect
   chain to the logged-in app and scrape the `tokenId` / `windowId`.
3. Open the Depotumsätze page, apply a custom date range (which runs the search).
4. Trigger the CSV export and download the generated file.

## Contributing

This was reverse-engineered from a single account, so edge cases (German
platform, multiple depots, locales) need real-world testing. If something
doesn't work, run with `-v` and open an issue with the (redacted) output.

## License

Released into the public domain under [The Unlicense](LICENSE) — no copyright,
no attribution required, use it however you like.
