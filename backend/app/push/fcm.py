"""FCM HTTP v1 transport for push notifications.

Same approach as the Sirious backend: no firebase-admin SDK. On a GCE VM the access token comes
from the metadata server, which is exactly what Application Default Credentials would fetch, so the
whole transport is the standard library plus the instance service account.

The project is the existing Firebase project (the leap app is a second Android app inside it), so
nothing new was created for leap. The VM service account holds `roles/firebasecloudmessaging.admin`
on that project; no key file exists on disk.

Failures never propagate: a push that cannot be delivered is recorded on the event row and the app
keeps trading. UNREGISTERED / NOT_FOUND marks the device token dead so the sender stops trying it.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request

log = logging.getLogger("push.fcm")

METADATA_TOKEN_URL = ("http://metadata.google.internal/computeMetadata/v1/instance/"
                      "service-accounts/default/token?scopes="
                      "https://www.googleapis.com/auth/firebase.messaging")
SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
# Where a tap on the notification lands. The app maps this to the Alerts screen.
DEFAULT_ROUTE = "alerts"

_token_cache: dict = {"value": None, "expires_at": 0.0}


def project() -> str:
    """Firebase project id, from the environment. Empty disables sending (tests, local runs)."""
    return os.environ.get("LEAP_FCM_PROJECT", "")


def enabled() -> bool:
    return bool(project())


def _access_token() -> str:
    """OAuth2 access token from the metadata server, cached until a minute before expiry."""
    now = time.time()
    if _token_cache["value"] and now < _token_cache["expires_at"] - 60:
        return _token_cache["value"]
    req = urllib.request.Request(METADATA_TOKEN_URL, headers={"Metadata-Flavor": "Google"})
    with urllib.request.urlopen(req, timeout=5) as r:
        body = json.load(r)
    _token_cache["value"] = body["access_token"]
    _token_cache["expires_at"] = now + float(body.get("expires_in", 3600))
    return _token_cache["value"]


def reset_token_cache() -> None:
    """Test helper: forget the cached access token."""
    _token_cache["value"] = None
    _token_cache["expires_at"] = 0.0


def send(token: str, title: str, body: str, data: dict | None = None) -> tuple[bool, str | None]:
    """Send one notification. Returns (delivered_to_fcm, error_code).

    error_code is 'UNREGISTERED' for a dead token, otherwise the FCM status text. A missing project
    or an unreachable metadata server is reported, never raised.
    """
    proj = project()
    if not proj:
        return False, "DISABLED"
    payload = {
        "message": {
            "token": token,
            "notification": {"title": title, "body": body},
            "android": {"priority": "high", "notification": {"channel_id": "leap_alerts"}},
            "data": {k: str(v) for k, v in (data or {}).items()} or {"route": DEFAULT_ROUTE},
        }
    }
    try:
        access = _access_token()
        req = urllib.request.Request(
            SEND_URL.format(project=proj),
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {access}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()
        return True, None
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode()[:300]
        except Exception:  # noqa: BLE001 - the body is diagnostic only
            pass
        if e.code == 404 or "UNREGISTERED" in detail or "NOT_FOUND" in detail:
            return False, "UNREGISTERED"
        log.warning("fcm send failed http=%s detail=%s", e.code, detail)
        return False, f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001 - a push must never break the caller
        log.warning("fcm send error: %s", e)
        return False, type(e).__name__
