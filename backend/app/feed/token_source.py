"""Read the Upstox access token from the file written by the algo project.

On the VM the token is refreshed daily by algo (auth/webhook_server.py writes the file after
Paresh approves in the Upstox app). Leap reads that file instead of waiting for a paste.
The token value is never logged.
"""

from __future__ import annotations

import json
from pathlib import Path

# Same margin as algo's auth/token_utils.py: a token expiring in under 10 minutes counts as invalid.
MIN_VALID_MS = 10 * 60 * 1000


def read_token_file(path: str | Path, now_ms: int) -> str | None:
    """Return the access token if the file holds one valid for at least MIN_VALID_MS more.

    Returns None when the file is missing, unreadable, half-written, lacks the fields,
    or the token is expired or close to expiry.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    token = data.get("access_token")
    expires_at = data.get("expires_at")
    if not isinstance(token, str) or not token:
        return None
    if not isinstance(expires_at, (int, float)) or isinstance(expires_at, bool):
        return None
    if now_ms > int(expires_at) - MIN_VALID_MS:
        return None
    return token
