"""Public, read-only BloobChain endpoints that back the bloob.lol explorer pages."""

import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from ..deps import get_bot

log = logging.getLogger("bloob.public_api")

router = APIRouter(prefix="/api")

_RATE_WINDOW_SECONDS = 60.0
_RATE_MAX_REQUESTS = 60
_rate_state: dict[str, tuple[int, float]] = {}


def _rate_limited(client_ip: str) -> bool:
    """Fixed-window per-IP limit for the unauthenticated ledger endpoints."""
    now = time.time()
    count, window_start = _rate_state.get(client_ip, (0, now))
    if now - window_start >= _RATE_WINDOW_SECONDS:
        count, window_start = 0, now
    count += 1
    _rate_state[client_ip] = (count, window_start)

    if len(_rate_state) > 4096:
        _rate_state.clear()
        _rate_state[client_ip] = (count, window_start)

    return count > _RATE_MAX_REQUESTS


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("CF-Connecting-IP") or request.headers.get("X-Forwarded-For") or ""
    first = forwarded.split(",")[0].strip()
    return first or (request.client.host if request.client else "unknown")


def _throttle(request: Request) -> JSONResponse | None:
    if _rate_limited(_client_ip(request)):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    return None


def _public_item(item: dict[str, Any]) -> dict[str, Any]:
    """Add the display label the site uses, keeping event keys untouched."""
    enriched = dict(item)
    enriched["event_label"] = str(item.get("event_type", "")).replace("_", " ")
    return enriched


@router.get("/transactions")
async def handle_transactions(
    request: Request,
    limit: int = Query(25, ge=1, le=50),
    offset: int = Query(0, ge=0, le=10_000),
    event: str | None = Query(None, max_length=32),
    outcome: str = Query("all", max_length=8),
    bot: Any = Depends(get_bot),
):
    """Every BloobChain block, newest first."""
    throttled = _throttle(request)
    if throttled:
        return throttled

    economydb = getattr(bot, "economydb", None)
    if not economydb:
        return JSONResponse({"error": "db_unavailable"}, status_code=503)

    try:
        feed = await economydb.get_explorer_feed(
            limit=limit,
            offset=offset,
            event_filter=event,
            outcome=outcome,
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("transactions feed read failed: %s", exc)
        return JSONResponse({"error": "db_error"}, status_code=500)

    feed["items"] = [_public_item(item) for item in feed["items"]]
    return JSONResponse(feed)


@router.get("/transactions/events")
async def handle_transaction_events(
    request: Request,
    bot: Any = Depends(get_bot),
):
    """Event types currently present in the ledger, for the explorer filters."""
    throttled = _throttle(request)
    if throttled:
        return throttled

    economydb = getattr(bot, "economydb", None)
    if not economydb:
        return JSONResponse({"error": "db_unavailable"}, status_code=503)

    try:
        events: list[str] = await economydb.get_explorer_event_types()
    except Exception as exc:  # noqa: BLE001
        log.exception("transaction event list read failed: %s", exc)
        return JSONResponse({"error": "db_error"}, status_code=500)

    return JSONResponse({"events": events})


@router.get("/transactions/hash/{tx_code}")
async def handle_transaction_by_code(
    tx_code: str,
    request: Request,
    bot: Any = Depends(get_bot),
):
    """One BloobChain block by its transaction code."""
    throttled = _throttle(request)
    if throttled:
        return throttled

    economydb = getattr(bot, "economydb", None)
    if not economydb:
        return JSONResponse({"error": "db_unavailable"}, status_code=503)

    try:
        item = await economydb.get_transaction_by_code(tx_code)
    except Exception as exc:  # noqa: BLE001
        log.exception("transaction %s lookup failed: %s", tx_code, exc)
        return JSONResponse({"error": "db_error"}, status_code=500)

    if not item:
        return JSONResponse({"error": "not_found"}, status_code=404)

    return JSONResponse({"item": _public_item(item)})
