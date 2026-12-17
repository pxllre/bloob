import logging
import random

import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from embeds.views import not_for_you
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class TicTacToeButton(discord.ui.Button):
    """A single cell on the Tic-Tac-Toe board."""

    def __init__(self, index: int):
        super().__init__(style=discord.ButtonStyle.secondary, label="\u200b", row=index // 3)
        self.index = index

    async def callback(self, interaction: discord.Interaction):
        await self.view.process_move(interaction, self)


class TicTacToeGame(discord.ui.View):
    """3x3 Tic-Tac-Toe between two players."""

    WINS = [
        (0, 1, 2),
        (3, 4, 5),
        (6, 7, 8),  # rows
        (0, 3, 6),
        (1, 4, 7),
        (2, 5, 8),  # columns
        (0, 4, 8),
        (2, 4, 6),  # diagonals
    ]

    # Chance the bot plays a "smart" positional move instead of a random one,
    # once winning/blocking moves have already been ruled out. This is what
    # keeps the bot at a "mildly hard, kinda hard" difficulty rather than
    # unbeatable.
    BOT_DIFFICULTY = 0.75

    def __init__(
        self,
        cog: "Games",
        player_x: discord.Member,
        player_o: discord.Member,
        color: int,
        timeout: float = 180.0,
        vs_bot: bool = False,
    ):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.player_x = player_x
        self.player_o = player_o
        self.current = player_x  # X always starts
        self.color = color
        self.vs_bot = vs_bot
        self.board: list[str | None] = [None] * 9
        self.buttons: list[TicTacToeButton] = []
        self.message: discord.Message | None = None
        self.finished = False

        for i in range(9):
            button = TicTacToeButton(i)
            self.buttons.append(button)
            self.add_item(button)

    @property
    def symbol(self) -> str:
        return "X" if self.current.id == self.player_x.id else "O"

    def _matchup(self) -> str:
        return f"{self.player_x.mention} __vs__ {self.player_o.mention}"

    def build_content(self, *, result: str | None = None, winner: discord.Member | None = None) -> str:
        matchup = self._matchup()

        if result == "win" and winner:
            status = f"**{winner.name.lower()} wins**"
        elif result == "draw":
            status = "**draw**"
        elif result == "timeout":
            status = "**game expired**"
        else:
            status = f"**{self.current.name.lower()}'s turn**"

        return f"{matchup} ( {status} )"

    @classmethod
    def _winner_of(cls, board: list[str | None]) -> str | None:
        for a, b, c in cls.WINS:
            if board[a] and board[a] == board[b] == board[c]:
                return board[a]
        return None

    def check_winner(self) -> str | None:
        return self._winner_of(self.board)

    def _disable_all(self):
        for button in self.buttons:
            button.disabled = True

    async def _apply_move(self, index: int) -> str:
        """Place the current player's mark, update state, and return the content to show."""
        symbol = self.symbol
        mover = self.current
        self.board[index] = symbol
        button = self.buttons[index]
        button.label = symbol
        button.disabled = True
        button.style = discord.ButtonStyle.danger if symbol == "X" else discord.ButtonStyle.success

        if self.check_winner():
            self.finished = True
            self._disable_all()
            loser = self.player_o if mover.id == self.player_x.id else self.player_x
            content = self.build_content(result="win", winner=mover)
            if not self.vs_bot:
                await self.cog.record_result(mover, loser, draw=False)
            self.stop()
        elif all(cell is not None for cell in self.board):
            self.finished = True
            self._disable_all()
            content = self.build_content(result="draw")
            if not self.vs_bot:
                await self.cog.record_result(self.player_x, self.player_o, draw=True)
            self.stop()
        else:
            self.current = self.player_o if mover.id == self.player_x.id else self.player_x
            content = self.build_content()

        return content

    def _pick_bot_move(self) -> int:
        """Pick a move for the bot opponent. 'Kinda hard': always takes a
        winning move or blocks the opponent's winning move, otherwise mixes
        strategic picks with random ones based on BOT_DIFFICULTY."""
        open_cells = [i for i, cell in enumerate(self.board) if cell is None]
        symbol = self.symbol
        opponent_symbol = "O" if symbol == "X" else "X"

        # 1. Take the win if it's available.
        for index in open_cells:
            trial = self.board.copy()
            trial[index] = symbol
            if self._winner_of(trial) == symbol:
                return index

        # 2. Block the opponent's winning move.
        for index in open_cells:
            trial = self.board.copy()
            trial[index] = opponent_symbol
            if self._winner_of(trial) == opponent_symbol:
                return index

        # 3. Otherwise play strategically most of the time, randomly the rest.
        if random.random() <= self.BOT_DIFFICULTY:
            for preferred in (4, 0, 2, 6, 8, 1, 3, 5, 7):
                if preferred in open_cells:
                    return preferred

        return random.choice(open_cells)

    async def process_move(self, interaction: discord.Interaction, button: TicTacToeButton):
        # Only the human player(s) may interact
        allowed = (self.player_x.id,) if self.vs_bot else (self.player_x.id, self.player_o.id)
        if interaction.user.id not in allowed:
            return await not_for_you(interaction, "game")

        # Enforce turns
        if interaction.user.id != self.current.id:
            return await interaction.response.send_message(
                view=embeds.interaction_card("It's **not** your turn!", level="warn"), ephemeral=True
            )

        # Cell already taken
        if self.board[button.index] is not None:
            return await interaction.response.send_message(
                view=embeds.interaction_card("That cell is **already** taken!", level="warn"), ephemeral=True
            )

        content = await self._apply_move(button.index)

        # Let the bot take its turn immediately if the game isn't over yet.
        if self.vs_bot and not self.finished and self.current.id == self.player_o.id:
            content = await self._apply_move(self._pick_bot_move())

        await interaction.response.edit_message(content=content, embed=None, view=self)

    async def on_timeout(self):
        if self.finished:
            return
        self._disable_all()
        if self.message:
            await embeds.safe_edit(
                self.message,
                content=self.build_content(result="timeout"),
                embed=None,
                view=self,
            )


class Games(commands.Cog):
    """Fun games like 8ball."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_games: dict[str, dict] = {}

    @hybrid.command(
        name="8ball",
        aliases=["8b"],
        description="Ask the magic 8-ball a question",
        syntax="{prefix}8ball (question)",
        example="{prefix}8ball am i gay?",
        bot="none",
    )
    async def eightball(self, ctx: commands.Context, *, question: str = None):
        if not question:
            return await embeds.warn(ctx, "Please provide a question for the magic 8-ball!")

        answers = [
            "no",
            "yes",
            "ur mom lol",
            "it is certain",
            "Most likely",
            "Outlook good",
            "Very doubtful",
            "Without a doubt",
            "Ask again later",
            "My reply is no",
            "You may rely on it",
            "Yes definitely",
            "My sources say no",
            "Do NOT count on it",
            "Reply hazy, try again",
            "Cannot predict now",
            "Better not tell you now",
            "Signs point to yes",
            "As I see it, yes",
            "Outlook not so good",
            "It is decidedly so",
            "Concentrate and ask again",
            "ask again later dickhead",
            "its best not to tell u now",
            "yes but ur a skid",
            "no you weak fuck",
            "indeed my good sir",
            "lmao no but where yo mom at?",
            "nope but add me in other servers",
        ]

        await ctx.reply(random.choice(answers))

    async def record_result(self, winner: discord.Member, loser: discord.Member, draw: bool):
        """Persist a finished tic-tac-toe game to the stats table."""
        try:
            if draw:
                await self.bot.usersdb.update_tictactoe(str(winner.id), "draw")
                await self.bot.usersdb.update_tictactoe(str(loser.id), "draw")
            else:
                await self.bot.usersdb.update_tictactoe(str(winner.id), "win")
                await self.bot.usersdb.update_tictactoe(str(loser.id), "loss")
        except Exception:
            log.exception("record_result failed")

    @hybrid.group(
        name="tictactoe",
        aliases=["ttt"],
        description="Challenge someone to a game of Tic-Tac-Toe",
        syntax="/game tictactoe (subcommand)",
        example="/game tictactoe play bob",
        invoke_without_command=True,
        bot="none",
    )
    async def tictactoe(self, ctx: commands.Context, *, opponent: str = None):
        if ctx.invoked_subcommand is not None:
            return
        return await self._start_tictactoe(ctx, opponent)

    @tictactoe.command(
        name="play",
        description="Challenge a member to tic-tac-toe",
        syntax="/game tictactoe play [opponent]",
        example="/game tictactoe play bob",
        bot="none",
    )
    async def tictactoe_play(self, ctx: commands.Context, *, opponent: discord.Member = None):
        return await self._start_tictactoe(ctx, opponent)

    async def _start_tictactoe(self, ctx: commands.Context, opponent: str | None = None):

        color = await embeds.getcolor(ctx)

        # No opponent mentioned -> auto-play against the bot instead
        if not opponent:
            view = TicTacToeGame(self, ctx.author, ctx.guild.me, color, vs_bot=True)
            view.message = await ctx.send(content=view.build_content(), view=view)
            return

        result = await self.bot.find.member(ctx.guild, opponent)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        target = result.result
        if target.bot:
            return await embeds.warn(ctx, "You **cannot** play against a bot")
        if target.id == ctx.author.id:
            return await embeds.warn(ctx, "You **cannot** play against yourself")

        view = TicTacToeGame(self, ctx.author, target, color)
        view.message = await ctx.send(content=view.build_content(), view=view)

    @tictactoe.command(
        name="stats",
        aliases=["stat", "profile"],
        description="View Tic-Tac-Toe win/loss/draw stats",
        syntax="{prefix}tictactoe stats (user)",
        example="{prefix}tictactoe stats bob",
        bot="none",
    )
    async def tictactoe_stats(self, ctx: commands.Context, *, user: discord.Member = None):
        target = ctx.author
        if user:
            result = await self.bot.find.member(ctx.guild, user)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            target = result.result

        stats = await self.bot.usersdb.get_tictactoe(str(target.id))
        wins = stats.get("wins", 0)
        losses = stats.get("losses", 0)
        draws = stats.get("draws", 0)
        total = wins + losses + draws
        winrate = (wins / total * 100) if total else 0

        embed = discord.Embed(color=await embeds.getcolor(ctx))
        embed.set_author(name=f"{target.name}'s Tic Tac Toe stats", icon_url=target.display_avatar.url)
        embed.add_field(name="Wins", value=f"{wins:,}", inline=True)
        embed.add_field(name="Losses", value=f"{losses:,}", inline=True)
        embed.add_field(name="Draws", value=f"{draws:,}", inline=True)
        embed.set_footer(text=f"{total:,} games played • {winrate:.1f}% win rate")

        return await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
            allowed_mentions=ALLOWED_MENTIONS,
        )


async def setup(bot: commands.Bot):
    cog = Games(bot)
    slash.mount(bot, cog, "game", {"8ball": "8ball", "tictactoe": "tictactoe"})
    await bot.add_cog(cog)
