"""
Startup display utilities for clean PM2-compatible logging.
"""

import logging
import time

log = logging.getLogger(__name__)


class Colors:
    """ANSI color codes for terminal output."""

    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"

    # Softer colors
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"
    GRAY = "\033[90m"


class StartupLogger:
    """Simple startup logger with colors and timing."""

    def __init__(self):
        self.start_time = time.time()
        self.section_start = None

    def _time_str(self, seconds: float) -> str:
        """Format time nicely."""
        if seconds < 1:
            return f"{seconds * 1000:.0f}ms"
        elif seconds < 60:
            return f"{seconds:.2f}s"
        else:
            mins = int(seconds // 60)
            secs = seconds % 60
            return f"{mins}m {secs:.1f}s"

    def header(self):
        """Print startup header."""
        c = Colors
        print(f"\n{c.CYAN}bloob.exe{c.RESET}\n")

    def section(self, title: str):
        """Start a new section."""
        c = Colors
        self.section_start = time.time()
        print(f"{c.WHITE}{title}{c.RESET}")

    def step(self, message: str):
        """Print a step (in progress)."""
        c = Colors
        print(f"{c.GRAY}  {message}...{c.RESET}")

    def done(self, message: str, start_time: float = None):
        """Print completion with time."""
        c = Colors
        elapsed = time.time() - (start_time or self.section_start or self.start_time)
        time_str = self._time_str(elapsed)
        padding = 40 - len(message)
        spaces = " " * max(padding, 2)
        print(f"{c.GREEN}  + {message}{spaces}{c.DIM}{time_str}{c.RESET}")

    def success(self, message: str):
        """Print success without time."""
        c = Colors
        print(f"{c.GREEN}  + {message}{c.RESET}")

    def warn(self, message: str):
        """Print warning."""
        c = Colors
        print(f"{c.YELLOW}  ! {message}{c.RESET}")

    def error(self, message: str):
        """Print error."""
        c = Colors
        print(f"{c.RED}  x {message}{c.RESET}")

    def info(self, message: str):
        """Print info line."""
        c = Colors
        print(f"{c.GRAY}  {message}{c.RESET}")

    def blank(self):
        """Print blank line."""
        print()

    def stats(self, label: str, value: str):
        """Print a stat line."""
        c = Colors
        padding = 20 - len(label)
        spaces = " " * max(padding, 2)
        print(f"{c.WHITE}  {label}{spaces}{c.CYAN}{value}{c.RESET}")

    def footer(self):
        """Print startup complete footer."""
        c = Colors
        elapsed = self._time_str(time.time() - self.start_time)
        print(f"\n{c.GREEN}startup complete in {elapsed}{c.RESET}\n")

    def ready(self, bot):
        """Print bot ready information."""
        c = Colors
        print(f"\n{c.CYAN}bot is online{c.RESET}")

        # Bot info
        self.stats("Logged in as", f"{bot.user} ({bot.user.id})")
        self.stats("Guilds", f"{len(bot.guilds):,}")

        try:
            members = sum(g.member_count or 0 for g in bot.guilds)
            self.stats("Members", f"{members:,}")
        except Exception:
            log.exception("ready failed")

        # Commands
        try:
            text_cmds = len(bot.commands)
            slash_cmds = len(bot.tree.get_commands())
            self.stats("Commands", f"{text_cmds} text, {slash_cmds} slash")
        except Exception:
            log.exception("ready failed")

        print()
