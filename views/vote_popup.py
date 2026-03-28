import discord

class VoteReminderView(discord.ui.View):
    def __init__(self, vote_link: str):
        super().__init__(timeout=None)
        
        # Link button
        self.add_item(discord.ui.Button(
            label="Vote Now", 
            url=vote_link, 
            style=discord.ButtonStyle.link,
            emoji="🔗"
        ))

    @discord.ui.button(label="Not Now", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def not_now(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Reminder dismissed. Use `/vote` when you're ready!", embed=None, view=None)
