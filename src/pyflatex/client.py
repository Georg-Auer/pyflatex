"""HTTP client that exports Flatex securities transactions (Depotumsätze) as CSV.

Replicates the Flatex WebFiliale browser session with plain HTTP requests — no
browser. Login needs only customer number + password (Flatex requires 2FA only
for placing orders, not for reading account data), so the export is unattended.

The flow was reverse-engineered from the WebFiliale ("@web" / FinTech-Group
framework). Every interaction is a POST to ``ajaxCommandServlet`` that mutates
server-side form state; the final export returns a JSON command pointing at a
generated CSV download URL.

Flow:
    1. login(user, password)   -> session cookies + tokenId / windowId
    2. open_transactions_page  -> initialises the Depotumsätze form state
    3. set_date_range          -> applies a custom date range and runs the search
    4. export_csv              -> triggers the CSV export and downloads it

NOTE: Flatex's edge is behind a WAF (Myra) that blocks datacenter IP ranges,
so this generally only works from a residential IP, not from CI runners or
cloud VMs.
"""

from __future__ import annotations

import json
import re
import sys
import time
from typing import Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Per-country WebFiliale endpoints.
#   "at" is verified against a real account.
#   "de" is a best-effort guess at the host/path names and may need adjusting —
#        contributions/confirmations welcome.
COUNTRIES = {
    "at": {"host": "konto.flatex.at", "app": "banking-flatex.at", "login_app": "login.at"},
    "de": {"host": "konto.flatex.de", "app": "banking-flatex", "login_app": "login"},
}

FORM = "depositTransactionsForm"

# A realistic desktop UA; the framework branches on UA for layout.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class FlatexError(RuntimeError):
    pass


def _device_json() -> str:
    """Minimal device fingerprint the login/engine endpoints expect."""
    return json.dumps(
        {
            "windowWidth": 1766,
            "windowHeight": 1264,
            "screenWidth": 1920,
            "screenHeight": 1080,
            "userAgent": USER_AGENT,
            "browserName": "chrome",
            "browserVersion": "124.0.0.0",
            "platform": "Win32",
            "touchDevice": False,
            "pdfSupport": True,
            "time": int(time.time() * 1000),
        },
        separators=(",", ":"),
    )


def _event_data(value: str = "") -> str:
    """A serialised DOM event; the server only reads "value", but we send a
    plausible full payload to mirror the browser."""
    return json.dumps(
        {
            "screenX": 0,
            "screenY": 0,
            "innerWidth": 1280,
            "innerHeight": 1024,
            "scrollX": 0,
            "scrollY": 0,
            "button": 0,
            "value": value,
        },
        separators=(",", ":"),
    )


class FlatexClient:
    """A logged-in Flatex WebFiliale session for exporting transactions.

    Parameters
    ----------
    country:
        Key into :data:`COUNTRIES` (``"at"`` or ``"de"``). Ignored if all of
        ``host``/``app``/``login_app`` are given explicitly.
    host, app, login_app:
        Override the WebFiliale endpoints directly (advanced).
    verbose:
        Log each step to stderr.
    """

    def __init__(
        self,
        country: str = "at",
        host: Optional[str] = None,
        app: Optional[str] = None,
        login_app: Optional[str] = None,
        verbose: bool = False,
    ):
        cfg = COUNTRIES.get(country, {})
        self.host = host or cfg.get("host")
        self.app = app or cfg.get("app")
        self.login_app = login_app or cfg.get("login_app")
        if not (self.host and self.app and self.login_app):
            raise FlatexError(
                f"Unknown country {country!r} and host/app/login_app not fully "
                f"specified. Known countries: {sorted(COUNTRIES)}."
            )

        self.base = f"https://{self.host}/{self.app}"
        self.ajax_url = f"{self.base}/ajaxCommandServlet"
        self.login_sso = f"https://{self.host}/{self.login_app}/sso"
        self.login_page = f"https://{self.host}/{self.login_app}/"
        self.page_action = f"{self.base}/{FORM}Action.do"
        # The "I1I" suffix is the framework's encoding of entries[1] == the CSV
        # entry in the export dropdown (entries[0] is the PDF entry).
        self.w_export_csv = f"{FORM}_tableActionCombobox_entriesI1I"

        self.token_id: Optional[str] = None
        self.window_id: Optional[str] = None
        self.verbose = verbose

        self.s = requests.Session()
        # Realistic browser headers — the WAF rejects requests lacking a
        # plausible browser fingerprint.
        self.s.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                       "image/avif,image/webp,*/*;q=0.8"),
            "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
            "Upgrade-Insecure-Requests": "1",
            "sec-ch-ua": ('"Chromium";v="124", "Google Chrome";v="124", '
                          '"Not-A.Brand";v="99"'),
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-User": "?1",
        })
        retry = Retry(
            total=4, backoff_factor=2,
            status_forcelist=[429, 502, 503, 504],
            allowed_methods=["GET", "POST"],
            respect_retry_after_header=True,
        )
        self.s.mount("https://", HTTPAdapter(max_retries=retry))

    # ----------------------------- helpers -------------------------------- #

    def _log(self, *a):
        if self.verbose:
            print("[pyflatex]", *a, file=sys.stderr)

    def _ajax_headers(self) -> dict:
        h = {
            "X-AJAX": "true",
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Referer": self.page_action,
        }
        if self.token_id is not None:
            h["X-tokenId"] = self.token_id
        if self.window_id is not None:
            h["X-windowID"] = self.window_id
        return h

    def _scrape_session_ids(self, html: str) -> None:
        """Pull windowId and tokenId out of a rendered page.

        The framework embeds them as JS calls in the page HTML, e.g.::

            webcore.setTokenId( "<uuid>" );
            ...windowManagement().setCurrentWindowId( "W123456" );
        """
        tok = re.search(r'setTokenId\(\s*"([0-9a-f-]{36})"', html)
        if tok:
            self.token_id = tok.group(1)

        wid = re.search(r'setCurrentWindowId\(\s*"(W\d+)"', html)
        if wid:
            self.window_id = wid.group(1)

        self._log("session ids:", "window=", self.window_id, "token=", self.token_id)

    def _ajax(self, body, url: Optional[str] = None) -> dict:
        """POST to an AJAX endpoint (ajaxCommandServlet or a *Action.do form),
        return parsed JSON. ``body`` may be a urlencoded string or a dict."""
        r = self.s.post(url or self.ajax_url, data=body, headers=self._ajax_headers())
        r.raise_for_status()
        # The framework echoes a fresh windowId in response headers.
        if "x-windowid" in r.headers:
            self.window_id = r.headers["x-windowid"]
        try:
            return r.json()
        except ValueError:
            raise FlatexError(
                f"Expected JSON from {url or self.ajax_url}, got:\n{r.text[:500]}"
            )

    # ------------------------------ steps --------------------------------- #

    def login(self, user: str, password: str) -> None:
        """Authenticate against the WebFiliale (customer number + password)."""
        # 0. Prime the session: GET the login page so the WAF/app sets its
        #    cookies before we POST credentials. A cold POST is rejected (503).
        try:
            r0 = self.s.get(self.login_page)
            self._log(f"prime GET {self.login_page} -> {r0.status_code}; "
                      f"cookies: {list(self.s.cookies.keys())}")
        except requests.RequestException as e:
            self._log(f"prime GET failed (continuing): {e}")

        # 1. POST credentials. The 302 redirect chain is followed automatically
        #    and lands on a page that embeds tokenId/windowId.
        payload = {
            "userId": user,
            "password": password,
            "deviceDetails": _device_json(),
            "windowWidth": "1920",
            "windowHeight": "1080",
        }
        r = self.s.post(
            self.login_sso,
            data=payload,
            headers={
                "Referer": self.login_page,
                "Origin": f"https://{self.host}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Sec-Fetch-Site": "same-origin",
            },
            allow_redirects=True,
        )
        r.raise_for_status()
        self._scrape_session_ids(r.text)

        if not self.token_id:
            raise FlatexError(
                "Login did not yield a tokenId — credentials may be wrong or the "
                "login flow changed. Re-run with verbose=True and inspect the "
                "response. (If you got a 503, the WAF is blocking your IP — try "
                "from a residential connection.)"
            )
        prev_window = self.window_id

        # 2. Start the AJAX engine, exactly as the SPA does post-login.
        body = "command=engineStartUp"
        if prev_window:
            body += f"&windowIdPreviouslyUsed={prev_window}"
        body += f"&deviceData={requests.utils.quote(_device_json())}"
        try:
            self._ajax(body)
        except (FlatexError, requests.HTTPError) as e:
            self._log(f"engineStartUp skipped: {e}")

    def open_transactions_page(self) -> None:
        """Load the Depotumsätze page so its form state exists server-side."""
        r = self.s.get(self.page_action, headers={"Referer": self.base + "/"})
        r.raise_for_status()
        self._scrape_session_ids(r.text)

    def set_date_range(self, start: str, end: str, deposit_index: int = 0) -> None:
        """Apply a custom date range and run the search ("Übernehmen").

        Submits to depositTransactionsFormAction.do with the retrieval period set
        to "Individueller Zeitraum" (index 5) and both dates, then runs the
        search — populating the table the export reads.

        Parameters
        ----------
        start, end:
            German date format ``dd.mm.yyyy``.
        deposit_index:
            Which depot to export; ``0`` is "all depots" (the default).
        """
        payload = {
            "dateRangeComponent.startDate.text": start,
            "dateRangeComponent.endDate.text": end,
            "depositSelection.deposit.selecteditemindex": str(deposit_index),
            "searchType.selecteditemindex": "0",  # "Zeitraum" (by period)
            "dateRangeComponent.retrievalPeriodSelection.selecteditemindex": "5",  # custom
            "applyFilterButton.clicked": "true",
        }
        self._ajax(payload, url=self.page_action)
        self._log(f"applied filter {start} - {end} (deposit index {deposit_index})")

    def export_csv(self) -> bytes:
        """Trigger the CSV export and return the downloaded file's bytes.

        The returned bytes are the raw WebFiliale CSV export (semicolon
        separated, windows-1252 encoded).
        """
        body = (
            "command=triggerAction"
            f"&widgetId={self.w_export_csv}"
            f"&formName={FORM}"
            "&widgetName=tableActionCombobox.entries%5B1%5D"
            "&eventType=click&delay=0"
            f"&eventData={requests.utils.quote(_event_data())}"
        )
        resp = self._ajax(body)

        path = self._extract_download_path(resp)
        if not path:
            # An empty commands list means the results table was empty, i.e. no
            # transactions in the requested range.
            if not resp.get("commands"):
                raise FlatexError(
                    "No transactions found in the requested date range — Flatex "
                    "returned an empty result. Try a narrower / more recent "
                    "range (very old history may be unavailable)."
                )
            raise FlatexError(
                f"Export response had no CSV path:\n{json.dumps(resp)[:800]}"
            )
        self._log("download path:", path)

        url = (f"https://{self.host}{path}" if path.startswith("/")
               else f"{self.base}/{path}")
        r = self.s.get(url, headers={"Referer": self.page_action})
        r.raise_for_status()
        return r.content

    def export(self, user: str, password: str, start: str, end: str,
               deposit_index: int = 0) -> bytes:
        """Convenience: full login -> open -> filter -> export, returning bytes."""
        self.login(user, password)
        self.open_transactions_page()
        self.set_date_range(start, end, deposit_index=deposit_index)
        return self.export_csv()

    @staticmethod
    def _extract_download_path(resp: dict) -> Optional[str]:
        for cmd in resp.get("commands", []):
            script = cmd.get("script", "")
            m = re.search(r'DocumentViewer\.display\(\s*"([^"]+\.csv)"', script)
            if m:
                return m.group(1)
            # Fallback: any quoted *.csv path in the script.
            m = re.search(r'"(/[^"]+\.csv)"', script)
            if m:
                return m.group(1)
        return None
