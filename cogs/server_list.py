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

SERVERS_PER_PAGE = 20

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

    # Column widths
    NUM_W = 4
    MAX_NAME = 24
    MAX_OWNER = 18

    def _fmt(text: str, width: int) -> str:
        """Format text with consistent padding and truncation (like leaderboard.py)."""
        if len(text) <= width:
            return text.ljust(width)
        return text[:width - 3] + "..."

    pages: list[discord.Embed] = []

    for page_num in range(total_pages):
        start = page_num * SERVERS_PER_PAGE
        end = start + SERVERS_PER_PAGE
        page_guilds = guilds_sorted[start:end]

        # Compute ideal column widths for this page
        name_w = max(
            min(max(len(g.name) for g in page_guilds), MAX_NAME),
            len("Server Name (Server ID)")
        )
        owner_w = max(
            min(max(len(g.owner.name if g.owner else "Unknown") for g in page_guilds), MAX_OWNER),
            len("Owner (Members)")
        )

        rows: list[str] = []

        # Header
        header = f"{'#':^{NUM_W}}│ {_fmt('Server Name (Server ID)', name_w)} │ {_fmt('Owner (Members)', owner_w)}"
        separator = "─" * NUM_W + "┼" + "─" * (name_w + 2) + "┼" + "─" * (owner_w + 2)
        rows.append(header)
        rows.append(separator)

        for i, guild in enumerate(page_guilds, start=start + 1):
            owner_name = guild.owner.name if guild.owner else "Unknown"
            members = guild.member_count or 0

            # Row 1: #, Server Name, Owner Name
            row1 = f"{i:^{NUM_W}}│ {_fmt(guild.name, name_w)} │ {_fmt(owner_name, owner_w)}"
            # Row 2: blank, └Server ID, └Members
            row2 = f"{'':^{NUM_W}}│ {_fmt(f'└{guild.id}', name_w)} │ {_fmt(f'└{members:,}', owner_w)}"

            rows.append(row1)
            rows.append(row2)

        table_block = "```\n" + "\n".join(rows) + "\n```"

        embed = discord.Embed(
            title="Server List",
            description=table_block,
            color=discord.Color.blurple(),
        )
        embed.set_footer(
            text=f"Page {page_num + 1}/{total_pages}  •  Total: {total_servers} servers  •  {total_members:,} members"
        )

        pages.append(embed)

    return pages


class ServerList(Cog):
    """Cog for server management admin commands."""

    def __init__(self, bot: "WweBot"):
        self.bot: "WweBot" = bot

    server_group = app_commands.Group(
        name="server",
        description="Server management commands.",
        default_permissions=discord.Permissions(administrator=True)
    )

    @server_group.command(name="list", description="View all servers the bot is currently in.")
    @admin_only()
    async def serverlist(self, interaction: discord.Interaction):
        logger.info(f"Admin action 'server list' executed by {interaction.user.name} ({interaction.user.id})")
        await interaction.response.defer(thinking=True)

        guilds = self.bot.guilds
        if not guilds:
            await interaction.followup.send("The bot is not in any servers.")
            return

        pages = _build_pages(list(guilds))
        view = ServerListView(pages, interaction.user.id)
        await interaction.followup.send(embed=pages[0], view=view)

    @server_group.command(name="leave", description="Make the bot leave a server by name or ID.")
    @app_commands.describe(server="Server name or ID to leave")
    @admin_only()
    async def leaveserver(self, interaction: discord.Interaction, server: str):
        logger.info(f"Admin action 'server leave' executed by {interaction.user.name} ({interaction.user.id}) for '{server}'")
        await interaction.response.defer(thinking=True)

        # Try exact ID match first
        target_guild: discord.Guild | None = None
        if server.isdigit():
            target_guild = self.bot.get_guild(int(server))

        if target_guild is None:
            # Search by name (case-insensitive)
            query = server.lower()
            matches = [g for g in self.bot.guilds if query in g.name.lower()]

            if not matches:
                await interaction.followup.send(
                    embed=discord.Embed(
                        title="Server Not Found",
                        description=f"No server matching **{server}** was found.",
                        color=discord.Color.red()
                    )
                )
                return

            if len(matches) == 1:
                target_guild = matches[0]
            else:
                # Multiple matches — list them and ask to use the ID
                lines = [f"**{i}.** {g.name} (`{g.id}`) — {g.member_count or 0} members"
                         for i, g in enumerate(matches[:15], 1)]
                await interaction.followup.send(
                    embed=discord.Embed(
                        title="Multiple Servers Found",
                        description="Use the server **ID** to be specific.\n\n" + "\n".join(lines),
                        color=discord.Color.gold()
                    )
                )
                return

        # Confirmation view
        confirm_view = LeaveConfirmView(target_guild, interaction.user.id)
        embed = discord.Embed(
            title="Confirm Server Leave",
            description=(
                f"**Server:** {target_guild.name}\n"
                f"**ID:** `{target_guild.id}`\n"
                f"**Owner:** {target_guild.owner.name if target_guild.owner else 'Unknown'}\n"
                f"**Members:** {target_guild.member_count or 0}\n\n"
                f"Are you sure you want the bot to **leave** this server?"
            ),
            color=discord.Color.orange()
        )
        await interaction.followup.send(embed=embed, view=confirm_view)


class LeaveConfirmView(discord.ui.View):
    """Confirmation view for leaving a server."""

    def __init__(self, guild: discord.Guild, author_id: int):
        super().__init__(timeout=30)
        self.guild = guild
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Only the command user can confirm this.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Leave Server", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild_name = self.guild.name
        guild_id = self.guild.id
        try:
            await self.guild.leave()
            logger.info(f"Bot left server '{guild_name}' ({guild_id}) by admin {interaction.user.name}")
            await interaction.response.edit_message(
                embed=discord.Embed(
                    title="Server Left",
                    description=f"Successfully left **{guild_name}** (`{guild_id}`).",
                    color=discord.Color.green()
                ),
                view=None
            )
        except Exception as e:
            logger.error(f"Failed to leave server '{guild_name}' ({guild_id}): {e}")
            await interaction.response.edit_message(
                embed=discord.Embed(
                    title="Error",
                    description=f"Failed to leave **{guild_name}**. Check logs for details.",
                    color=discord.Color.red()
                ),
                view=None
            )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="Cancelled",
                description="Server leave cancelled.",
                color=discord.Color.greyple()
            ),
            view=None
        )

    async def on_timeout(self):
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True


async def setup(bot: "WweBot"):
    await bot.add_cog(ServerList(bot))
    logger.info("ServerList cog loaded successfully")

