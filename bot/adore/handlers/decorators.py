from discord import app_commands
from discord.ext import commands


def _attach_meta(result, permission=None, bot=None, syntax=None, example=None):
    result.permission = permission
    result.bot_permission = bot
    result.syntax = syntax
    result.example = example
    if not hasattr(result, "extras") or result.extras is None:
        result.extras = {}
    result.extras["permission"] = permission
    result.extras["bot"] = bot
    return result


def _apply_permission_check(result, permission):
    if permission and permission.lower() not in ("none", ""):
        from handlers.permission import has_permission

        return has_permission()(result)
    return result


class CustomGroup(commands.Group):
    def __init__(self, *args, **kwargs):
        self.permission = kwargs.pop("permission", None)
        self.bot_permission = kwargs.pop("bot", None)
        self.syntax = kwargs.pop("syntax", None)
        self.example = kwargs.pop("example", None)
        super().__init__(*args, **kwargs)

    def command(self, *args, **kwargs):
        cmdpermission = kwargs.pop("permission", None)
        cmdbot = kwargs.pop("bot", None)
        cmdsyntax = kwargs.pop("syntax", None)
        cmdexample = kwargs.pop("example", None)

        def decorator(func):
            func._permission = cmdpermission
            func._bot_permission = cmdbot
            func._syntax = cmdsyntax
            func._example = cmdexample
            result = super(CustomGroup, self).command(*args, **kwargs)(func)
            _attach_meta(result, cmdpermission, cmdbot, cmdsyntax, cmdexample)
            return _apply_permission_check(result, cmdpermission)

        return decorator

    def group(self, *args, **kwargs):
        grppermission = kwargs.pop("permission", None)
        grpbot = kwargs.pop("bot", None)
        grpsyntax = kwargs.pop("syntax", None)
        grpexample = kwargs.pop("example", None)

        def decorator(func):
            kwargs["cls"] = CustomGroup
            kwargs["permission"] = grppermission
            kwargs["bot"] = grpbot
            kwargs["syntax"] = grpsyntax
            kwargs["example"] = grpexample
            result = super(CustomGroup, self).group(*args, **kwargs)(func)
            return _apply_permission_check(result, grppermission)

        return decorator


def command(**kwargs):
    permission = kwargs.pop("permission", None)
    bot = kwargs.pop("bot", None)
    syntax = kwargs.pop("syntax", None)
    example = kwargs.pop("example", None)

    def decorator(func):
        func._permission = permission
        func._bot_permission = bot
        func._syntax = syntax
        func._example = example
        cmd = commands.command(**kwargs)(func)
        _attach_meta(cmd, permission, bot, syntax, example)
        return _apply_permission_check(cmd, permission)

    return decorator


def group(**kwargs):
    permission = kwargs.get("permission", None)

    def decorator(func):
        kwargs["cls"] = CustomGroup
        result = commands.group(**kwargs)(func)
        return _apply_permission_check(result, permission)

    return decorator


class slash:
    @staticmethod
    def command(**kwargs):
        permission = kwargs.pop("permission", None)
        bot = kwargs.pop("bot", None)

        def decorator(func):
            cmd = app_commands.command(**kwargs)(func)
            cmd.permission = permission
            cmd.bot_permission = bot
            return cmd

        return decorator


class CustomHybridGroup(commands.HybridGroup):
    def __init__(self, *args, **kwargs):
        self.permission = kwargs.pop("permission", None)
        self.bot_permission = kwargs.pop("bot", None)
        self.syntax = kwargs.pop("syntax", None)
        self.example = kwargs.pop("example", None)
        super().__init__(*args, **kwargs)

    def command(self, *args, **kwargs):
        cmdpermission = kwargs.pop("permission", None)
        cmdbot = kwargs.pop("bot", None)
        cmdsyntax = kwargs.pop("syntax", None)
        cmdexample = kwargs.pop("example", None)

        def decorator(func):
            func._permission = cmdpermission
            func._bot_permission = cmdbot
            func._syntax = cmdsyntax
            func._example = cmdexample
            result = super(CustomHybridGroup, self).command(*args, **kwargs)(func)
            _attach_meta(result, cmdpermission, cmdbot, cmdsyntax, cmdexample)
            return _apply_permission_check(result, cmdpermission)

        return decorator

    def group(self, *args, **kwargs):
        grppermission = kwargs.pop("permission", None)
        grpbot = kwargs.pop("bot", None)
        grpsyntax = kwargs.pop("syntax", None)
        grpexample = kwargs.pop("example", None)
        kwargs.pop("cls", None)

        def decorator(func):
            func._permission = grppermission
            func._bot_permission = grpbot
            func._syntax = grpsyntax
            func._example = grpexample
            kwargs["permission"] = grppermission
            kwargs["bot"] = grpbot
            kwargs["syntax"] = grpsyntax
            kwargs["example"] = grpexample
            result = CustomHybridGroup(func, *args, parent=self, **kwargs)
            _attach_meta(result, grppermission, grpbot, grpsyntax, grpexample)
            self.add_command(result)
            return _apply_permission_check(result, grppermission)

        return decorator


class hybrid:
    @staticmethod
    def command(**kwargs):
        permission = kwargs.pop("permission", None)
        bot = kwargs.pop("bot", None)
        syntax = kwargs.pop("syntax", None)
        example = kwargs.pop("example", None)

        def decorator(func):
            func._permission = permission
            func._bot_permission = bot
            func._syntax = syntax
            func._example = example
            cmd = commands.hybrid_command(**kwargs)(func)
            _attach_meta(cmd, permission, bot, syntax, example)
            return _apply_permission_check(cmd, permission)

        return decorator

    @staticmethod
    def group(**kwargs):
        permission = kwargs.pop("permission", None)
        bot = kwargs.pop("bot", None)
        syntax = kwargs.pop("syntax", None)
        example = kwargs.pop("example", None)

        def decorator(func):
            func._permission = permission
            func._bot_permission = bot
            func._syntax = syntax
            func._example = example
            kwargs["permission"] = permission
            kwargs["bot"] = bot
            kwargs["syntax"] = syntax
            kwargs["example"] = example
            cmd = CustomHybridGroup(func, **kwargs)
            return _apply_permission_check(cmd, permission)

        return decorator
