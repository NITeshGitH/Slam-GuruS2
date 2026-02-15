import discord
from discord.ext import commands
from discord.ext.commands import Cog
from discord import app_commands
import logging
import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from main import WweBot

logger = logging.getLogger(__name__)

ADMIN_IDS = [867377789372334092, 885829739254808617]

SERVERS_PER_PAGE = 10

def admin_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.user.id in ADMIN_IDS:
            return True
        command_name = interaction.command.name if interaction.command else "Unknown"
        logger.warning(f"Unauthorized admin command attempt by {interaction.user.name} ({interaction.user.id}) for command /{command_name}")
        return False
    return app_commands.check(predicate)


class ServerListView(discord.ui.View):
    """Pagination view for the server list embed."""

    def __init__(self, pages: list[discord.Embed], author_id: int):
        super().__init__(timeout=180)
        self.pages = pages
        self.current_page = 0
        self.author_id = author_id
        self._update_buttons()

    def _update_buttons(self):
        self.first_page_btn.disabled = self.current_page == 0
        self.prev_btn.disabled = self.current_page == 0
        self.next_btn.disabled = self.current_page >= len(self.pages) - 1
        self.last_page_btn.disabled = self.current_page >= len(self.pages) - 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Only the command user can navigate these pages.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="⏪", style=discord.ButtonStyle.secondary)
    async def first_page_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = 0
        self._update_buttons()
        await interaction.response.edit_message(embed=self.pages[self.current_page], view=self)

    @discord.ui.button(label="◀️", style=discord.ButtonStyle.primary)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = max(0, self.current_page - 1)
        self._update_buttons()
        await interaction.response.edit_message(embed=self.pages[self.current_page], view=self)

    @discord.ui.button(label="▶️", style=discord.ButtonStyle.primary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = min(len(self.pages) - 1, self.current_page + 1)
        self._update_buttons()
        await interaction.response.edit_message(embed=self.pages[self.current_page], view=self)

    @discord.ui.button(label="⏩", style=discord.ButtonStyle.secondary)
    async def last_page_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = len(self.pages) - 1
        self._update_buttons()
        await interaction.response.edit_message(embed=self.pages[self.current_page], view=self)

    async def on_timeout(self):
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True


def _build_pages(guilds: list[discord.Guild]) -> list[discord.Embed]:
    """Build paginated embeds from the guild list."""
    total_servers = len(guilds)
    total_members = sum(g.member_count or 0 for g in guilds)
    total_pages = max(1, math.ceil(total_servers / SERVERS_PER_PAGE))

    # Sort by member count descending
    guilds_sorted = sorted(guilds, key=lambda g: g.member_count or 0, reverse=True)

    pages: list[discord.Embed] = []

    for page_num in range(total_pages):
        start = page_num * SERVERS_PER_PAGE
        end = start + SERVERS_PER_PAGE
        page_guilds = guilds_sorted[start:end]

        # Build table rows
        rows: list[str] = []
        header = f"{'#':<4} {'Server Name':<28} {'Members':>7}"
        separator = "─" * len(header)
        rows.append(header)
        rows.append(separator)

        for i, guild in enumerate(page_guilds, start=start + 1):
            name = guild.name
            if len(name) > 26:
                name = name[:24] + ".."
            members = guild.member_count or 0
            rows.append(f"{i:<4} {name:<28} {members:>7}")

        table_block = "```\n" + "\n".join(rows) + "\n```"

        # Build detail lines below the table (Server ID + Owner)
        detail_lines: list[str] = []
        for i, guild in enumerate(page_guilds, start=start + 1):
            owner_name = guild.owner.name if guild.owner else "Unknown"
            detail_lines.append(
                f"**{i}.** `{guild.id}` · Owner: **{owner_name}**"
            )

        embed = discord.Embed(
            title="Server List",
            description=table_block + "\n" + "\n".join(detail_lines),
            color=discord.Color.blurple(),
        )
        embed.set_footer(
            text=f"Page {page_num + 1}/{total_pages}  •  Total: {total_servers} servers  •  {total_members:,} members"
        )

        pages.append(embed)

    return pages


class ServerList(Cog):
    """Cog for the server list admin command."""

    def __init__(self, bot: "WweBot"):
        self.bot: "WweBot" = bot

    @app_commands.command(
        name="serverlist",
        description="View all servers the bot is currently in."
    )
    @admin_only()
    async def serverlist(self, interaction: discord.Interaction):
        logger.info(f"Admin action 'serverlist' executed by {interaction.user.name} ({interaction.user.id})")
        await interaction.response.defer(thinking=True)

        guilds = self.bot.guilds
        if not guilds:
            await interaction.followup.send("The bot is not in any servers.")
            return

        pages = _build_pages(list(guilds))
        view = ServerListView(pages, interaction.user.id)
        await interaction.followup.send(embed=pages[0], view=view)


async def setup(bot: "WweBot"):
    await bot.add_cog(ServerList(bot))
    logger.info("ServerList cog loaded successfully")
