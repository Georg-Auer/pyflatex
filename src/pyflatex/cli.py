"""Command-line interface for pyflatex."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from typing import Optional

from .client import COUNTRIES, FlatexClient

DEFAULT_KEYRING_SERVICE = "pyflatex"


def _from_keyring(service: str, key: str) -> Optional[str]:
    """Read a secret from the OS keychain; None if keyring/entry is absent."""
    try:
        import keyring
        return keyring.get_password(service, key) or None  # treat "" as missing
    except Exception:
        return None


def _today() -> str:
    return date.today().strftime("%d.%m.%Y")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="pyflatex",
        description="Export Flatex securities transactions (Depotumsätze) as CSV.",
    )
    p.add_argument("--country", choices=sorted(COUNTRIES), default="at",
                   help="Flatex country platform (default: at)")
    p.add_argument("--host", help="Override WebFiliale host (advanced)")
    p.add_argument("--app", help="Override WebFiliale app path (advanced)")
    p.add_argument("--login-app", help="Override login app path (advanced)")

    p.add_argument("--user", default=os.environ.get("FLATEX_USER"),
                   help="Flatex customer number (or env FLATEX_USER, or keyring)")
    p.add_argument("--password", default=os.environ.get("FLATEX_PASS"),
                   help="Flatex password (or env FLATEX_PASS, or keyring)")

    p.add_argument("--start", default="01.01.2000",
                   help="Start date dd.mm.yyyy (default 01.01.2000 = all history)")
    p.add_argument("--end", default=_today(),
                   help="End date dd.mm.yyyy (default today)")
    p.add_argument("--deposit-index", type=int, default=0,
                   help="Depot to export; 0 = all depots (default)")

    p.add_argument("-o", "--output", default="-",
                   help="Output CSV path, or '-' for stdout (default)")
    p.add_argument("--keyring-service", default=DEFAULT_KEYRING_SERVICE,
                   help=f"OS keychain service name (default {DEFAULT_KEYRING_SERVICE})")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="Log each step to stderr")
    args = p.parse_args(argv)

    # Credential resolution order: CLI arg / env (argparse defaults) -> keyring.
    if not args.user:
        args.user = _from_keyring(args.keyring_service, "user")
    if not args.password:
        args.password = _from_keyring(args.keyring_service, "password")

    missing = [name for name, val in (("user", args.user),
                                      ("password", args.password)) if not val]
    if missing:
        p.error(
            f"missing credential(s): {', '.join(missing)}. Provide via "
            "--user/--password, FLATEX_USER/FLATEX_PASS env vars, or the OS "
            "keychain. To store in the keychain:\n"
            + "\n".join(f"    keyring set {args.keyring_service} {m}"
                        for m in missing))

    client = FlatexClient(
        country=args.country, host=args.host, app=args.app,
        login_app=args.login_app, verbose=args.verbose,
    )
    csv_bytes = client.export(
        args.user, args.password, args.start, args.end,
        deposit_index=args.deposit_index,
    )

    if args.output == "-":
        sys.stdout.buffer.write(csv_bytes)
    else:
        with open(args.output, "wb") as f:
            f.write(csv_bytes)
        rows = max(csv_bytes.decode("windows-1252", "replace").count("\n") - 1, 0)
        print(f"Wrote {len(csv_bytes)} bytes (~{rows} rows) to {args.output}",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
