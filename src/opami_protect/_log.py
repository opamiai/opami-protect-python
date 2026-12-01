"""The SDK's only logger (TS-23 section 1, SB-8).

The logger is ``opami_protect`` and carries a ``NullHandler``, so the SDK writes nothing
unless the application configures logging. The only record is one DEBUG line per retry,
holding the method, path, status, attempt number, wait time and ``request_id``. Never the
text, detections, placeholders, replacements, seed or API key. Nothing here is exported.
"""

from __future__ import annotations

import logging
from typing import Final

LOGGER_NAME: Final = "opami_protect"
logger: Final = logging.getLogger(LOGGER_NAME)
logger.addHandler(logging.NullHandler())

RETRY_MESSAGE: Final = "retrying %s %s after HTTP %d on attempt %d; waiting %.3f s (request_id %s)"


def log_retry(
    *,
    method: str,
    path: str,
    status: int,
    attempt: int,
    wait: float,
    request_id: str | None,
) -> None:
    """Write the one DEBUG record for a retry."""
    logger.debug(RETRY_MESSAGE, method, path, status, attempt, wait, request_id)
