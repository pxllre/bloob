"""
Command Documentation Generator

Statically scans every command file with Python's AST, applies all runtime
``slash.mount(...)`` and ``slash.merge_group(...)`` re-mounts from each file's
``setup(bot)``, and extracts each command's real slash metadata:

  - name          (full slash path, e.g. "embed create", "user avatar")
  - description
  - permission
  - syntax
  - example
  - aliases
  - is_group      (whether it is a group/parent command or a single command)
  - subcommands   (nested, recursively)

The scan never imports discord.py, so it runs anywhere with plain Python.

It writes the result to two places so both the bot and the website stay in sync:

  - adore/scripts/commands.json              (canonical output)
  - $BLOOP_COMMANDS_JSON, when set            (the website's copy: bloob-status's tools/bloop/src/data/commands.json)

Usage:  python3 adore/scripts/cmds.py
"""

import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

# Allow importing adore/utils/categories.py whether invoked from repo root or bloob/.
_ADORE_ROOT = Path(__file__).resolve().parent.parent
if str(_ADORE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ADORE_ROOT))

from utils.categories import ALL_CATEGORIES, SECTIONS, category_for  # noqa: E402

# Decorator "namespaces" that mark a brand-new top-level command/group rather
# than a subcommand of an existing group.
TOP_LEVEL_NAMESPACES = {"hybrid", "commands", "slash", "app_commands"}

# Top-level command/group folders to exclude from the public listing.
SKIP_FOLDERS = {"developer"}

# Umbrella consolidation groups that pack unrelated features under one Discord
# top-level slash slot solely to stay under Discord's 100-command cap. Keeping
# each mounted feature as its own top-level card (with its full slash path like
# "/setup welcome" or "/utility emoji") preserves clean category browsing while
# showing the exact real slash command users type in Discord.
UMBRELLA_GROUPS = {"setup", "automation", "utility", "social", "bump"}

# Canonical category for each merged feature-level shared slash group.
SHARED_GROUP_CATEGORY: dict[str, str] = {
    "embed": "server_setup",
    "user": "personal",
    "names": "personal",
    "server": "info",
    "snipe": "utility",
    "channel": "moderation",
    "mod": "moderation",
    "hardban": "moderation",
    "unban": "moderation",
    "timeout": "moderation",
    "mute": "moderation",
    "jail": "moderation",
    "warn": "moderation",
    "access": "security",
    "overview": "security",
    "antiraid": "security",
    "economy": "fun_games",
    "bet": "fun_games",
    "family": "fun_games",
    "game": "fun_games",
    "action": "fun_games",
    "call": "social_feeds",
}


def extract_decorator_kwargs(decorator: ast.Call) -> dict[str, Any]:
    """Pull simple keyword arguments out of a decorator call."""
    kwargs: dict[str, Any] = {}
    extras: dict[str, Any] = {}
    for keyword in decorator.keywords:
        if keyword.arg is None:
            continue
        value = keyword.value
        if isinstance(value, ast.Constant):
            kwargs[keyword.arg] = value.value
        elif isinstance(value, ast.List):
            kwargs[keyword.arg] = [elt.value for elt in value.elts if isinstance(elt, ast.Constant)]
        elif keyword.arg == "extras" and isinstance(value, ast.Dict):
            for k, v in zip(value.keys, value.values, strict=True):
                if isinstance(k, ast.Constant) and isinstance(k.value, str) and isinstance(v, ast.Constant):
                    extras[k.value] = v.value
    for key in ("syntax", "example", "permission"):
        if key not in kwargs and key in extras:
            kwargs[key] = extras[key]
    return kwargs


def _base_name(node: ast.expr) -> str | None:
    """Resolve the left side of an attribute decorator (e.g. 'role' in @role.command(...))."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def is_command_decorator(decorator: ast.expr) -> tuple[bool, bool, dict[str, Any]]:
    """Classify a decorator.

    Returns (is_command, is_group, kwargs). When the decorator marks a
    subcommand, kwargs["_parent"] holds the parent's Python function name.
    """
    if not isinstance(decorator, ast.Call):
        return False, False, {}

    func = decorator.func

    # Attribute form: hybrid.command(), hybrid.group(), commands.group(),
    # app_commands.command(), parent.command(), parent.group()
    if isinstance(func, ast.Attribute):
        attr = func.attr
        if attr in ("command", "group", "hybrid_command", "hybrid_group"):
            kwargs = extract_decorator_kwargs(decorator)
            is_grp = attr in ("group", "hybrid_group")
            base = _base_name(func.value)
            if base == "app_commands":
                kwargs["_app_command"] = True
            elif base not in TOP_LEVEL_NAMESPACES:
                kwargs["_parent"] = base
            return True, is_grp, kwargs

    # Bare form: @command(), @group()
    if isinstance(func, ast.Name) and func.id in ("command", "group"):
        kwargs = extract_decorator_kwargs(decorator)
        return True, func.id == "group", kwargs

    return False, False, {}


def _extract_app_command_syntax(item: ast.FunctionDef | ast.AsyncFunctionDef, cmd_name: str) -> str:
    """Synthesize slash syntax from function args for bare @app_commands.command defs."""
    args = item.args.args
    # Skip self and interaction parameters.
    params = args[2:] if len(args) >= 2 else []
    defaults = item.args.defaults
    num_required = len(params) - len(defaults)
    parts = [f"/{cmd_name}"]
    for idx, arg in enumerate(params):
        if idx < num_required:
            parts.append(f"({arg.arg})")
        else:
            parts.append(f"[{arg.arg}]")
    return " ".join(parts)


def build_full_command_paths(commands: list[dict[str, Any]], parent_path: str = "") -> None:
    """Recursively expand each command's name into its full invocation path."""
    for cmd in commands:
        leaf = cmd.get("_leaf_name") or cmd["name"].split()[-1]
        cmd["_leaf_name"] = leaf
        if parent_path:
            cmd["full_name"] = f"{parent_path} {leaf}"
            cmd["name"] = cmd["full_name"]
        else:
            cmd["full_name"] = cmd["name"]

        if cmd.get("subcommands"):
            build_full_command_paths(cmd["subcommands"], cmd["full_name"])


def _rewrite_usage_text(text: str, legacy_full: str, new_full: str) -> str:
    """Mirror utils.slash.rewrite_usage for static documentation."""
    if not text:
        return text
    if legacy_full and legacy_full != new_full:
        text = re.sub(
            r"(?:\{prefix\}|/)" + re.escape(legacy_full) + r"(?=\s|$)",
            f"/{new_full}",
            text,
            flags=re.IGNORECASE,
        )
    return text.replace("{prefix}", "/")


def rewrite_command_tree(
    cmd: dict[str, Any],
    legacy_root: str,
    new_root: str,
    *,
    clear_aliases: bool = True,
) -> None:
    """Update names, full_names, syntax, and example after mounting under a slash group."""
    if clear_aliases:
        cmd["aliases"] = []

    old_full = cmd.get("full_name") or cmd.get("name") or ""
    if old_full == legacy_root:
        new_full = new_root
    elif old_full.startswith(legacy_root + " "):
        new_full = f"{new_root}{old_full[len(legacy_root) :]}"
    else:
        new_full = new_root

    cmd["full_name"] = new_full
    cmd["name"] = new_full
    cmd["syntax"] = _rewrite_usage_text(cmd.get("syntax", ""), old_full, new_full)
    cmd["example"] = _rewrite_usage_text(cmd.get("example", ""), old_full, new_full)

    for sub in cmd.get("subcommands", []):
        sub_old = sub.get("full_name") or f"{old_full} {sub.get('_leaf_name', sub['name'])}"
        suffix = (
            sub_old[len(old_full) :].strip()
            if sub_old.startswith(old_full + " ")
            else sub.get("_leaf_name", sub["name"])
        )
        rewrite_command_tree(sub, sub_old, f"{new_full} {suffix}", clear_aliases=clear_aliases)


def extract_slash_groups(project_root: Path) -> dict[str, str]:
    """Read GROUPS descriptions from utils/slash.py without importing discord.py."""
    slash_file = project_root / "utils" / "slash.py"
    if not slash_file.exists():
        return {}
    try:
        tree = ast.parse(slash_file.read_text(encoding="utf-8"))
    except Exception:
        return {}

    for node in tree.body:
        target = None
        value = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target, value = node.target.id, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        if target == "GROUPS" and isinstance(value, ast.Dict):
            out: dict[str, str] = {}
            for k, v in zip(value.keys, value.values, strict=True):
                if (
                    isinstance(k, ast.Constant)
                    and isinstance(k.value, str)
                    and isinstance(v, ast.Constant)
                    and isinstance(v.value, str)
                ):
                    out[k.value] = v.value
            return out
    return {}


def extract_setup_transforms(
    tree: ast.AST,
) -> tuple[list[tuple[str | tuple[str, str], dict[str, str | None]]], list[str], set[str]]:
    """Extract slash.mount(...), slash.merge_group(...), and _NATIVE_DUPLICATES drops from setup(bot)."""
    mounts: list[tuple[str | tuple[str, str], dict[str, str | None]]] = []
    merges: list[str] = []
    dropped: set[str] = set()

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name != "setup":
            continue
        for stmt in ast.walk(node):
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name) and target.id == "_NATIVE_DUPLICATES":
                        if isinstance(stmt.value, (ast.Set, ast.Tuple, ast.List)):
                            for elt in stmt.value.elts:
                                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                    dropped.add(elt.value)
            if not isinstance(stmt, ast.Call):
                continue
            func = stmt.func
            if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "slash"):
                continue

            if func.attr == "mount" and len(stmt.args) >= 4:
                parent_arg = stmt.args[2]
                mapping_arg = stmt.args[3]
                parent_spec: str | tuple[str, str] | None = None
                if isinstance(parent_arg, ast.Constant) and isinstance(parent_arg.value, str):
                    parent_spec = parent_arg.value
                elif isinstance(parent_arg, ast.Attribute) and isinstance(parent_arg.value, ast.Name):
                    # e.g. slash.mount(bot, cog, cog.history, {"reason": None})
                    parent_spec = ("attr", parent_arg.attr)

                if parent_spec is not None and isinstance(mapping_arg, ast.Dict):
                    mapping: dict[str, str | None] = {}
                    for k, v in zip(mapping_arg.keys, mapping_arg.values, strict=True):
                        if isinstance(k, ast.Constant) and isinstance(k.value, str):
                            if isinstance(v, ast.Constant) and (isinstance(v.value, str) or v.value is None):
                                mapping[k.value] = v.value
                    if mapping:
                        mounts.append((parent_spec, mapping))

            elif func.attr == "merge_group" and len(stmt.args) >= 3:
                grp_arg = stmt.args[2]
                if isinstance(grp_arg, ast.Constant) and isinstance(grp_arg.value, str):
                    merges.append(grp_arg.value)

    return mounts, merges, dropped


def _fallback_leaf(group: dict[str, Any], verb: str) -> dict[str, Any]:
    """The subcommand a group's ``fallback`` callback is (e.g. ``role`` with fallback "give" is ``role give``)."""
    full = f"{group['full_name']} {verb}"
    # keep the group's parameters; the verb and "(subcommand)" placeholders are not parameters
    params = [
        t
        for t in re.sub(r"^(\{prefix\}|/)", "", group.get("syntax", "")).split()
        if t[:1] in "([" and t != "(subcommand)"
    ]
    return {
        "name": full,
        "_leaf_name": verb,
        "full_name": full,
        "description": group.get("description", ""),
        "syntax": " ".join(["{prefix}" + full, *params]),
        "example": group.get("example", ""),
        "aliases": [],
        "permission": group.get("permission", ""),
        "is_group": False,
        "subcommands": [],
    }


def _add_fallback_leaves(commands: list[dict[str, Any]]) -> None:
    """Give every group with a ``fallback`` verb its own subcommand entry, as the bot registers it."""
    for cmd in commands:
        _add_fallback_leaves(cmd.get("subcommands", []))
        verb = cmd.pop("_fallback", None)
        subs = cmd.setdefault("subcommands", [])
        if verb and not any(s.get("_leaf_name") == verb for s in subs):
            subs.insert(0, _fallback_leaf(cmd, verb))


def parse_command_file(
    file_path: Path,
) -> tuple[list[dict[str, Any]], list[tuple[str | tuple[str, str], dict[str, str | None]]], list[str]]:
    """Parse one Python file and return (commands, slash_mounts, slash_merges)."""
    commands: list[dict[str, Any]] = []
    parents: dict[str, dict[str, Any]] = {}

    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8"))
    except Exception as exc:  # pragma: no cover - defensive
        print(f"  Error parsing {file_path.name}: {exc}")
        return commands, [], []

    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue

        for item in node.body:
            if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue

            for decorator in item.decorator_list:
                is_cmd, is_grp, kwargs = is_command_decorator(decorator)
                if not is_cmd:
                    continue

                parent = kwargs.pop("_parent", None)
                is_app_cmd = kwargs.pop("_app_command", False)
                cmd_name = kwargs.get("name", item.name)
                syntax = kwargs.get("syntax", "")
                if not syntax and is_app_cmd:
                    syntax = _extract_app_command_syntax(item, cmd_name)
                example = kwargs.get("example", "")
                if not example and is_app_cmd and syntax == f"/{cmd_name}":
                    example = syntax

                command_info: dict[str, Any] = {
                    "name": cmd_name,
                    "_leaf_name": cmd_name,
                    "_func_name": item.name,
                    "description": kwargs.get("description", ""),
                    "syntax": syntax,
                    "example": example,
                    "aliases": kwargs.get("aliases", []),
                    "permission": kwargs.get("permission", ""),
                    "is_group": is_grp,
                    "subcommands": [],
                }

                if parent and parent in parents:
                    parents[parent]["subcommands"].append(command_info)
                elif not parent:
                    commands.append(command_info)

                if is_grp and kwargs.get("fallback"):
                    # the group's own callback is also a subcommand (see _add_fallback_leaves)
                    command_info["_fallback"] = kwargs["fallback"]

                if is_grp:
                    parents[item.name] = command_info

                break  # one command decorator per function

    build_full_command_paths(commands)
    _add_fallback_leaves(commands)
    mounts, merges, dropped = extract_setup_transforms(tree)
    if dropped:
        commands = [c for c in commands if c["name"] not in dropped]

    # Apply file-local mounts (e.g. slash.mount(bot, cog, cog.history, {"reason": None})).
    remaining_mounts: list[tuple[str | tuple[str, str], dict[str, str | None]]] = []
    by_func = {c.get("_func_name"): c for c in commands}
    by_name = {c["name"]: c for c in commands}

    for parent_spec, mapping in mounts:
        if isinstance(parent_spec, tuple) and parent_spec[0] == "attr":
            target = by_func.get(parent_spec[1])
            if not target:
                continue
            for old_name, new_name in mapping.items():
                child = by_name.get(old_name)
                if not child or child is target:
                    continue
                commands.remove(child)
                leaf = new_name or old_name
                child["_leaf_name"] = leaf
                rewrite_command_tree(child, old_name, f"{target['full_name']} {leaf}")
                target["is_group"] = True
                target["subcommands"].append(child)
        else:
            remaining_mounts.append((parent_spec, mapping))

    return commands, remaining_mounts, merges


def get_category_from_path(file_path: Path, commands_root: Path) -> str:
    """Resolve a command file to its canonical category id from utils/categories.py."""
    try:
        relative = file_path.relative_to(commands_root)
        parts = list(relative.parts[:-1])
        folder = parts[0] if parts else "utility"
        package = parts[-1] if len(parts) > 1 else None
        return category_for(folder, file_path.stem, package).id
    except Exception:
        return "utility"


def _get_or_create_shared_group(
    shared_groups: dict[str, dict[str, Any]],
    slash_group_descs: dict[str, str],
    group_path: str,
) -> dict[str, Any]:
    """Return (or create) a synthetic shared slash group (e.g. 'embed' or 'mute image')."""
    if group_path in shared_groups:
        return shared_groups[group_path]

    parent_path, _, leaf = group_path.rpartition(" ")
    entry: dict[str, Any] = {
        "name": group_path,
        "full_name": group_path,
        "_leaf_name": leaf,
        "description": slash_group_descs.get(group_path, ""),
        "syntax": f"/{group_path} (subcommand)",
        "example": "",
        "aliases": [],
        "permission": "",
        "is_group": True,
        "_synthetic_group": True,
        "subcommands": [],
    }
    shared_groups[group_path] = entry

    if parent_path:
        parent = _get_or_create_shared_group(shared_groups, slash_group_descs, parent_path)
        parent["subcommands"].append(entry)

    return entry


def _strip_internal_fields(cmd: dict[str, Any]) -> dict[str, Any]:
    """Remove private underscore helper keys before serializing commands.json."""
    cleaned = {k: v for k, v in cmd.items() if not k.startswith("_")}
    cleaned["subcommands"] = [_strip_internal_fields(s) for s in cmd.get("subcommands", [])]
    return cleaned


def scan_all_commands(commands_dir: Path, project_root: Path) -> dict[str, list[dict[str, Any]]]:
    """Scan every command file, apply slash.mount/merge_group, and group by category."""
    slash_group_descs = extract_slash_groups(project_root)
    all_commands: dict[str, list[dict[str, Any]]] = {}
    shared_groups: dict[str, dict[str, Any]] = {}
    # Remember category fallback if a shared group isn't in SHARED_GROUP_CATEGORY.
    shared_group_fallback_cat: dict[str, str] = {}

    for py_file in sorted(commands_dir.rglob("*.py")):
        if py_file.name.startswith("_"):
            continue

        relative = py_file.relative_to(commands_dir)
        if relative.parts and relative.parts[0] in SKIP_FOLDERS:
            continue

        category = get_category_from_path(py_file, commands_dir)
        commands, mounts, merges = parse_command_file(py_file)
        if not commands:
            continue

        # Map command name -> (parent_path, new_name) for shared mounts in this file.
        mount_lookup: dict[str, tuple[str, str]] = {}
        for parent_spec, mapping in mounts:
            if not isinstance(parent_spec, str):
                continue
            for old_name, new_name in mapping.items():
                mount_lookup[old_name] = (parent_spec, new_name or old_name)

        merge_set = set(merges)

        for cmd in commands:
            cmd["file"] = py_file.name
            orig_name = cmd["name"]

            # Case 1: slash.merge_group(bot, cog, group_name)
            if orig_name in merge_set:
                grp = _get_or_create_shared_group(shared_groups, slash_group_descs, orig_name)
                shared_group_fallback_cat.setdefault(orig_name, category)
                if not grp["description"] and cmd.get("description"):
                    grp["description"] = cmd["description"]
                if not grp.get("permission") and cmd.get("permission"):
                    grp["permission"] = cmd["permission"]
                grp.setdefault("file", py_file.name)
                for sub in cmd.get("subcommands", []):
                    rewrite_command_tree(sub, sub["full_name"], sub["full_name"], clear_aliases=False)
                    grp["subcommands"].append(sub)
                continue

            # Case 2: slash.mount(bot, cog, parent_path, {old_name: new_name})
            if orig_name in mount_lookup:
                parent_path, new_leaf = mount_lookup[orig_name]
                root_group = parent_path.split()[0]
                new_full = f"{parent_path} {new_leaf}"
                cmd["_leaf_name"] = new_leaf
                rewrite_command_tree(cmd, orig_name, new_full)

                if root_group in UMBRELLA_GROUPS:
                    # Keep umbrella-mounted features in their canonical category under their exact slash path.
                    all_commands.setdefault(category, []).append(cmd)
                else:
                    target = _get_or_create_shared_group(shared_groups, slash_group_descs, parent_path)
                    shared_group_fallback_cat.setdefault(root_group, category)
                    target.setdefault("file", py_file.name)
                    target["subcommands"].append(cmd)
                continue

            # Case 3: Genuine top-level command (normalize {prefix} -> /).
            rewrite_command_tree(cmd, orig_name, orig_name, clear_aliases=False)
            all_commands.setdefault(category, []).append(cmd)

    # Attach top-level shared feature groups into their canonical categories.
    for group_path, grp in shared_groups.items():
        if " " in group_path:
            continue  # subgroup already attached under its root group
        cat_id = SHARED_GROUP_CATEGORY.get(group_path) or shared_group_fallback_cat.get(group_path, "utility")
        all_commands.setdefault(cat_id, []).append(grp)

    return all_commands


def count_commands_recursive(commands: list[dict[str, Any]]) -> tuple[int, int]:
    """Count parent commands and (recursively) their invocable subcommands."""
    total_commands = 0
    total_subcommands = 0
    for cmd in commands:
        total_commands += 1
        subs = cmd.get("subcommands", [])
        if subs:
            for sub in subs:
                if sub.get("_synthetic_group") and sub.get("subcommands"):
                    _, nested = count_commands_recursive([sub])
                    total_subcommands += nested
                else:
                    sub_c, nested = count_commands_recursive([sub])
                    total_subcommands += sub_c + nested
    return total_commands, total_subcommands


PERM_LABELS: dict[str, str] = {
    "manage_guild": "Manage Server",
    "server_owner": "Server Owner",
    "administrator": "Administrator",
    "ban_members": "Ban Members",
    "kick_members": "Kick Members",
    "manage_messages": "Manage Messages",
    "manage_channels": "Manage Channels",
    "manage_roles": "Manage Roles",
    "manage_nicknames": "Manage Nicknames",
    "manage_emojis": "Manage Expressions",
    "manage_emojis_and_stickers": "Manage Expressions",
    "manage_webhooks": "Manage Webhooks",
    "moderate_members": "Timeout Members",
    "move_members": "Move Members",
    "mute_members": "Mute Members",
    "deafen_members": "Deafen Members",
    "view_audit_log": "View Audit Log",
    "mention_everyone": "Mention Everyone",
    "security_admin": "Security Admin",
    "bot_owner": "Bot Owner",
}


def _format_perms(raw_perm: Any) -> list[str]:
    if not raw_perm:
        return []
    out: list[str] = []
    for part in re.split(r"[,+/&]+", str(raw_perm)):
        key = part.strip().lower().replace(" ", "_")
        if key in ("", "none", "null"):
            continue
        label = PERM_LABELS.get(key) or " ".join(w.capitalize() for w in key.split("_"))
        if label not in out:
            out.append(label)
    return out


def _parse_params(syntax: str, full_name: str) -> list[dict[str, Any]]:
    if not syntax:
        return []
    cleaned = syntax.replace("{prefix}", "").strip().lstrip("/")
    if cleaned.lower().startswith(full_name.lower()):
        rest = cleaned[len(full_name) :].strip()
    else:
        rest = re.sub(r"^/?\S+", "", cleaned).strip()
    if not rest:
        return []
    params: list[dict[str, Any]] = []
    for match in re.finditer(r"\[([^\]]+)\]|\(([^)]+)\)|<([^>]+)>", rest):
        opt = match.group(1) is not None
        val = (match.group(1) or match.group(2) or match.group(3) or "").strip()
        if not val or val.lower() in ("subcommand", "subcommands"):
            continue
        params.append({"name": val, "opt": opt})
    return params


def _flatten_web_subs(subs: list[dict[str, Any]], root_name: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for sub in subs or []:
        # Skip non-invocable intermediate subgroups (e.g. 'user server', 'mute image', 'invoke ban')
        # and surface their actual invocable subcommands directly.
        if sub.get("_synthetic_group") and sub.get("subcommands"):
            for nested in _flatten_web_subs(sub["subcommands"], root_name):
                if nested["name"] not in seen:
                    seen.add(nested["name"])
                    out.append(nested)
            continue

        full = (sub.get("full_name") or sub.get("name") or "").strip()
        rel = (
            full[len(root_name) :].strip()
            if full.lower().startswith(root_name.lower() + " ")
            else (sub.get("name") or "").strip()
        )
        if not rel or rel in seen:
            continue
        seen.add(rel)

        # If a subgroup has children (e.g. 'access fakepermissions add'), surface the children.
        if sub.get("subcommands"):
            for nested in _flatten_web_subs(sub["subcommands"], root_name):
                if nested["name"] not in seen:
                    seen.add(nested["name"])
                    out.append(nested)
            continue

        entry: dict[str, Any] = {
            "name": rel,
            "desc": (sub.get("description") or "").strip(),
        }
        params = _parse_params(sub.get("syntax", ""), full or f"{root_name} {rel}")
        if params:
            entry["params"] = params
        perms = _format_perms(sub.get("permission"))
        if perms:
            entry["perms"] = perms
        out.append(entry)
    return out


def build_bloop_sections(all_commands: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Build the sectioned JSON payload consumed by tools/bloop/src/components/Commands.vue."""
    sections_out: list[dict[str, Any]] = []
    for section_title, cats in SECTIONS:
        section_cats: list[dict[str, Any]] = []
        for cat in cats:
            by_name: dict[str, dict[str, Any]] = {}
            for cmd in all_commands.get(cat.id, []):
                name = (cmd.get("full_name") or cmd.get("name") or "").strip()
                if not name:
                    continue
                subs = _flatten_web_subs(cmd.get("subcommands", []), name)
                obj: dict[str, Any] = {
                    "name": name,
                    "desc": (cmd.get("description") or "").strip(),
                }
                params = _parse_params(cmd.get("syntax", ""), name)
                if params:
                    obj["params"] = params
                perms = _format_perms(cmd.get("permission"))
                if perms:
                    obj["perms"] = perms
                if subs:
                    obj["subs"] = subs
                prev = by_name.get(name)
                if not prev or len(json.dumps(obj)) > len(json.dumps(prev)):
                    by_name[name] = obj
            commands_list = sorted(by_name.values(), key=lambda x: x["name"])
            if not commands_list:
                continue
            total_count = sum(max(1, len(c.get("subs") or [])) for c in commands_list)
            section_cats.append(
                {
                    "id": cat.id,
                    "title": cat.title,
                    "desc": cat.desc,
                    "count": total_count,
                    "commands": commands_list,
                }
            )
        if section_cats:
            sections_out.append({"section": section_title, "categories": section_cats})
    return sections_out


def main() -> None:
    script_dir = Path(__file__).parent
    project_root = script_dir.parent
    commands_dir = project_root / "commands"
    output_file = script_dir / "commands.json"
    bloop_path = os.environ.get("BLOOP_COMMANDS_JSON", "")

    print("=" * 60)
    print("Command Documentation Generator")
    print("=" * 60)
    print(f"Scanning: {commands_dir}")
    print()

    if not commands_dir.exists():
        print(f"Error: Commands directory not found: {commands_dir}")
        return

    all_commands = scan_all_commands(commands_dir, project_root)
    ordered_categories = {cat.id: all_commands.get(cat.id, []) for cat in ALL_CATEGORIES}

    total_commands = 0
    total_subcommands = 0

    for cat in ALL_CATEGORIES:
        commands = ordered_categories[cat.id]
        cmd_count, sub_count = count_commands_recursive(commands)
        total_commands += cmd_count
        total_subcommands += sub_count
        print(f"Category: {cat.title:18s} ({cat.id:14s})  {cmd_count:3d} commands, {sub_count:3d} subcommands")

    print()
    print("=" * 60)
    print(f"Total categories:   {len(ordered_categories)}")
    print(f"Total commands:     {total_commands}")
    print(f"Total subcommands:  {total_subcommands}")
    print(f"Grand total:        {total_commands + total_subcommands}")
    print("=" * 60)

    clean_categories = {
        cat_id: [_strip_internal_fields(c) for c in cmds] for cat_id, cmds in ordered_categories.items()
    }
    output = {
        "total_commands": total_commands,
        "total_subcommands": total_subcommands,
        "categories": clean_categories,
    }

    payload = json.dumps(output, indent=2, ensure_ascii=False)
    output_file.write_text(payload, encoding="utf-8")
    print(f"\nOutput saved to: {output_file}")

    # Mirror the sectioned format into the website's copy so its commands page stays in sync.
    if not bloop_path:
        return
    bloop_output = Path(bloop_path)
    try:
        bloop_output.parent.mkdir(parents=True, exist_ok=True)
        bloop_payload = json.dumps(build_bloop_sections(ordered_categories), separators=(",", ":"), ensure_ascii=False)
        bloop_output.write_text(bloop_payload, encoding="utf-8")
        print(f"Bloop copy saved to: {bloop_output}")
    except Exception as exc:  # pragma: no cover - defensive
        print(f"Could not write bloop copy: {exc}")


if __name__ == "__main__":
    main()
