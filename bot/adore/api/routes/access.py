"""The dashboard's Access page (tools/dashboard/server/access.ts): bloob's commands and modules, named the way
/access stores them. The website writes the settings itself; this only tells it what exists."""

from typing import Any

from commands.security.disablecommand import is_access_command
from fastapi import APIRouter, Depends
from utils import modules, slash

from ..deps import get_bot, verify_token

router = APIRouter(prefix="/internal/access", dependencies=[Depends(verify_token)])


@router.get("/catalog")
async def handle_catalog(bot: Any = Depends(get_bot)):
    commands = []
    roots = {}
    for cmd in bot.walk_commands():
        if getattr(cmd, "hidden", False) or not modules.module_names(cmd):
            continue
        legacy = slash.legacy_path(cmd).lower()
        root = legacy.split()[0]
        if is_access_command(cmd.qualified_name) or is_access_command(root):
            continue
        # /access command disable stores the qualified name; /access restrict stores the old root name
        commands.append({"name": cmd.qualified_name.lower(), "description": cmd.description or cmd.help or ""})
        if legacy == root:
            roots[root] = cmd.qualified_name.lower()
    names = [m for m in modules.all_names(bot) if not modules.is_protected(bot, m)]
    return {
        "commands": sorted(commands, key=lambda c: c["name"]),
        "roots": [{"key": key, "name": name} for key, name in sorted(roots.items(), key=lambda r: r[1])],
        "modules": [{"name": m, "count": len(modules.commands_in(bot, m))} for m in names],
    }
