"""PostHog telemetry for crash observability and command analytics.

Initialized from POSTHOG_API_KEY env var. When the key is not set or invalid,
all capture calls are silently no-ops.
"""

import logging
import os

log = logging.getLogger("bloob.telemetry")


class TelemetryService:
    """PostHog telemetry wrapper. Safe to call even when disabled or unconfigured."""

    def __init__(self):
        api_key = os.getenv("POSTHOG_API_KEY", "").strip()
        host = os.getenv("POSTHOG_HOST", "https://us.i.posthog.com").strip()
        self.enabled = bool(api_key)
        self._client = None

        if api_key.startswith("phx_"):
            log.warning(
                "POSTHOG_API_KEY starts with 'phx_' (Personal API Key). "
                "PostHog event ingestion requires a Project API Key (starts with 'phc_'). "
                "Telemetry disabled. (Get your Project Key from PostHog -> Project Settings -> Project API Key)"
            )
            self.enabled = False
        elif self.enabled:
            try:
                from posthog import Posthog

                self._client = Posthog(
                    api_key,
                    host=host,
                    enable_exception_autocapture=False,
                )
                log.info("PostHog telemetry enabled")
            except Exception as e:
                log.warning("PostHog initialization failed: %s", e)
                self.enabled = False
        else:
            log.info("PostHog telemetry disabled (POSTHOG_API_KEY not set)")

    def capture_error(
        self,
        *,
        error_id: str,
        guild_id: int | None,
        user_id: int,
        command: str,
        exception: BaseException,
        traceback_str: str,
    ) -> None:
        """Ship a crash event to PostHog with full context."""
        if not self._client:
            return
        try:
            self._client.capture(
                distinct_id=str(user_id),
                event="command_error",
                properties={
                    "error_id": error_id,
                    "guild_id": str(guild_id) if guild_id else None,
                    "command": command,
                    "exception_class": type(exception).__name__,
                    "exception_message": str(exception),
                    "traceback": traceback_str,
                },
            )
        except Exception as e:
            log.debug("PostHog capture failed: %s", e)

    def capture_rate_limit(
        self,
        *,
        guild_id: int | None,
        user_id: int,
        command: str,
    ) -> None:
        """Ship a rate-limit event to PostHog telemetry."""
        if not self._client:
            return
        try:
            self._client.capture(
                distinct_id=str(user_id),
                event="rate_limit_exceeded",
                properties={
                    "guild_id": str(guild_id) if guild_id else None,
                    "command": command,
                },
            )
        except Exception as e:
            log.debug("PostHog capture failed: %s", e)

    def shutdown(self) -> None:
        """Flush and close the PostHog client."""
        if self._client:
            try:
                self._client.shutdown()
            except Exception:
                log.exception("shutdown failed")
