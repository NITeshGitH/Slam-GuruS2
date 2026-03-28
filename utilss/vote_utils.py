import discord
import logging
import traceback
from db import db
from views.vote_popup import VoteReminderView
from cogs.vote import VOTE_LINK

logger = logging.getLogger(__name__)

async def check_and_show_vote_popup(interaction: discord.Interaction, user_id: str):
    """
    Checks if the user is eligible for a vote reminder pop-up and displays it as an ephemeral message.
    """
    try:
        if not user_id:
            return

        user_data = await db.users.find_one({"user_id": user_id})
        if not user_data or not isinstance(user_data, dict):
            return

        is_eligible = user_data.get("vote_popup_eligible", False)
        if not is_eligible:
            return

        # They are eligible! Show the pop-up.
        embed = discord.Embed(
            title="`Support Slam Guru!`",
            description="You recently received a vote reminder, but haven't voted yet. Please consider voting to help the bot grow and earn free rewards!",
            color=discord.Color.blurple()
        )
        embed.set_footer(text="This reminder will only appear once per cycle.")

        view = VoteReminderView(VOTE_LINK)

        # Show the ephemeral message
        # We assume this is called at the end of a command, so we use followup.send
        try:
            await interaction.followup.send(embed=embed, view=view, ephemeral=True)
            logger.info(f"Showed vote reminder pop-up to user {user_id}")
        except discord.errors.NotFound:
            # Interaction might be expired
            logger.warning(f"Interaction expired, could not show vote popup to user {user_id}")
            return # Don't update flag if we couldn't send the popup
        except discord.errors.InteractionResponded:
            # Just in case, try edit or normal send if needed, but followup is standard.
            await interaction.followup.send(embed=embed, view=view, ephemeral=True)
        except Exception as e:
            logger.error(f"Failed to send popup interaction: {e}")
            return

        # Successfully shown, now update DB to set `vote_popup_eligible = False`
        await db.users.update_one(
            {"user_id": user_id},
            {"$set": {"vote_popup_eligible": False}}
        )

    except Exception as e:
        logger.error(f"Error checking/showing vote popup for {user_id}: {e}")
        logger.error(traceback.format_exc())
