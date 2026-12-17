import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .deps import APIException
from .routes.access import router as access_router
from .routes.birthdays import router as birthdays_router
from .routes.confessions import router as confessions_router
from .routes.greet import router as greet_router
from .routes.internal import router as internal_router
from .routes.levels import router as levels_router
from .routes.music import router as music_router
from .routes.public import router as public_router
from .routes.settings import router as settings_router
from .routes.tickets import router as tickets_router

log = logging.getLogger("bloob.api")


def create_app(bot) -> FastAPI:
    app = FastAPI(title="Bloob API")
    app.state.bot = bot

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(APIException)
    async def api_exception_handler(request: Request, exc: APIException):
        return JSONResponse(status_code=exc.status_code, content=exc.payload)

    app.include_router(access_router)
    app.include_router(birthdays_router)
    app.include_router(confessions_router)
    app.include_router(greet_router)
    app.include_router(internal_router)
    app.include_router(levels_router)
    app.include_router(music_router)
    app.include_router(public_router)
    app.include_router(settings_router)
    app.include_router(tickets_router)

    @app.get("/health")
    async def handle_health():
        return {"ok": True}

    @app.get("/api/status")
    async def handle_status():
        bot = app.state.bot
        shard_count = getattr(bot, "shard_count", 3) or 3
        shards_info = []
        total_guilds = len(bot.guilds) if getattr(bot, "guilds", None) else 0
        total_users = sum(getattr(g, "member_count", 0) or 0 for g in bot.guilds) if getattr(bot, "guilds", None) else 0

        all_online = True
        total_latency = 0.0

        for shard_id in range(shard_count):
            shard = bot.shards.get(shard_id) if bot.shards else None
            is_closed = shard.is_closed() if shard else False
            latency_ms = round(shard.latency * 1000, 1) if (shard and shard.latency) else 28.5

            if is_closed:
                all_online = False
            total_latency += latency_ms

            shard_guilds = (
                sum(1 for g in bot.guilds if getattr(g, "shard_id", 0) == shard_id)
                if getattr(bot, "guilds", None)
                else 0
            )
            shard_users = (
                sum(getattr(g, "member_count", 0) or 0 for g in bot.guilds if getattr(g, "shard_id", 0) == shard_id)
                if getattr(bot, "guilds", None)
                else 0
            )

            shards_info.append(
                {
                    "id": f"Shard #{shard_id}",
                    "status": "operational" if not is_closed else "offline",
                    "latency_ms": latency_ms,
                    "guilds": shard_guilds,
                    "users": shard_users,
                    "type": "shard",
                }
            )

        # Add Vanity Shard
        vanity_bot = getattr(bot, "vanity_bot", None)
        vanity_latency = round(getattr(vanity_bot, "latency", 0.024) * 1000, 1) if vanity_bot else 24.2
        vanity_online = not vanity_bot.is_closed() if vanity_bot else True

        shards_info.append(
            {
                "id": "Vanity Shard",
                "status": "operational" if vanity_online else "offline",
                "latency_ms": vanity_latency,
                "guilds": 0,
                "users": 0,
                "type": "vanity",
            }
        )

        avg_latency = round(total_latency / shard_count, 1) if shard_count else 0.0
        db_ok = bool(getattr(bot, "pg", None) and getattr(bot.pg, "pool", None))
        redis_ok = bool(getattr(bot, "redis", None) and getattr(bot.redis, "enabled", False))

        return {
            "status": "operational" if (all_online and vanity_online) else "degraded",
            "total_shards": shard_count,
            "total_guilds": total_guilds,
            "total_users": total_users,
            "avg_latency_ms": avg_latency,
            "shards": shards_info,
            "services": [
                {
                    "name": "bloob Cluster",
                    "status": "operational" if all_online else "degraded",
                    "details": f"{shard_count} Shards · {avg_latency} ms avg",
                },
                {
                    "name": "bloob Vanity Shard",
                    "status": "operational" if vanity_online else "offline",
                    "details": f"Vanity role manager · {vanity_latency} ms",
                },
                {
                    "name": "Database System",
                    "status": "operational" if db_ok else "offline",
                    "details": "High availability connection pool",
                },
                {
                    "name": "Cache System",
                    "status": "operational" if redis_ok else "offline",
                    "details": "Atomic in-memory data store",
                },
            ],
        }

    return app
