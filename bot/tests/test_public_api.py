"""Tests for the public BloobChain API that feeds bloob.lol/transactions."""

from __future__ import annotations

import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _path in (ROOT / "adore", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from api.routes import public as public_api  # noqa: E402


class StubRequest:
    """Minimal stand-in for the parts of fastapi.Request the routes read."""

    def __init__(self, ip: str = "203.0.113.7"):
        self.headers = {"CF-Connecting-IP": ip}
        self.client = None


class StubEconomy:
    def __init__(self):
        self.feed_calls = []

    async def get_explorer_feed(self, limit, offset, event_filter, outcome):
        self.feed_calls.append((limit, offset, event_filter, outcome))
        return {
            "items": [
                {"id": 1, "event_type": "coin_flip", "profit": 10, "tx_code": "111111111111111"},
                {"id": 2, "event_type": "transfer_in", "profit": 5, "tx_code": "222222222222222"},
            ],
            "has_more": True,
            "offset": offset,
            "limit": limit,
        }

    async def get_transaction_by_code(self, tx_code):
        if tx_code == "000000000000000":
            return None
        return {"id": 3, "event_type": "coin_flip", "profit": -10, "tx_code": tx_code}

    async def get_explorer_event_types(self):
        return ["coin_flip", "transfer"]


class StubBot:
    def __init__(self, economydb=None):
        if economydb is not None:
            self.economydb = economydb


def _payload(response):
    return json.loads(response.body.decode())


@pytest.mark.asyncio
async def test_transactions_route_returns_labeled_items():
    economy = StubEconomy()
    response = await public_api.handle_transactions(
        request=StubRequest(ip="203.0.113.1"),
        limit=25,
        offset=0,
        event="transfer",
        outcome="wins",
        bot=StubBot(economydb=economy),
    )

    assert response.status_code == 200
    assert economy.feed_calls == [(25, 0, "transfer", "wins")]
    body = _payload(response)
    assert body["has_more"] is True
    assert len(body["items"]) == 2
    assert body["items"][0]["event_label"] == "coin flip"


@pytest.mark.asyncio
async def test_transactions_route_without_database():
    response = await public_api.handle_transactions(
        request=StubRequest(ip="203.0.113.2"),
        limit=25,
        offset=0,
        event=None,
        outcome="all",
        bot=StubBot(),
    )
    assert response.status_code == 503
    assert _payload(response) == {"error": "db_unavailable"}


@pytest.mark.asyncio
async def test_transaction_events_route():
    response = await public_api.handle_transaction_events(
        request=StubRequest(ip="203.0.113.3"),
        bot=StubBot(economydb=StubEconomy()),
    )
    assert response.status_code == 200
    assert _payload(response) == {"events": ["coin_flip", "transfer"]}


@pytest.mark.asyncio
async def test_transaction_by_code_route_found_and_missing():
    bot = StubBot(economydb=StubEconomy())

    found = await public_api.handle_transaction_by_code(
        tx_code="123456789012345",
        request=StubRequest(ip="203.0.113.4"),
        bot=bot,
    )
    assert found.status_code == 200
    assert _payload(found)["item"]["tx_code"] == "123456789012345"

    missing = await public_api.handle_transaction_by_code(
        tx_code="000000000000000",
        request=StubRequest(ip="203.0.113.5"),
        bot=bot,
    )
    assert missing.status_code == 404
    assert _payload(missing) == {"error": "not_found"}


@pytest.mark.asyncio
async def test_transaction_by_code_route_reports_lookup_failure():
    class BrokenEconomy(StubEconomy):
        async def get_transaction_by_code(self, tx_code):
            raise RuntimeError("connection reset")

    response = await public_api.handle_transaction_by_code(
        tx_code="123456789012345",
        request=StubRequest(ip="203.0.113.6"),
        bot=StubBot(economydb=BrokenEconomy()),
    )
    assert response.status_code == 500
    assert _payload(response) == {"error": "db_error"}


@pytest.mark.asyncio
async def test_public_routes_throttle_per_ip():
    economy = StubEconomy()
    bot = StubBot(economydb=economy)
    ip = "198.51.100.42"

    statuses = set()
    for _ in range(public_api._RATE_MAX_REQUESTS + 5):
        response = await public_api.handle_transactions(
            request=StubRequest(ip=ip),
            limit=10,
            offset=0,
            event=None,
            outcome="all",
            bot=bot,
        )
        statuses.add(response.status_code)

    assert statuses == {200, 429}
    assert len(economy.feed_calls) == public_api._RATE_MAX_REQUESTS


def test_throttle_prunes_state_when_it_grows():
    public_api._rate_state.clear()
    for index in range(4200):
        public_api._rate_limited(f"10.0.{index // 256}.{index % 256}")

    assert len(public_api._rate_state) <= 4096
    public_api._rate_state.clear()
