import discord
from discord.ext import commands
from discord import app_commands
import logging
from typing import Literal, Optional
from datetime import datetime, timezone

from cogs.admin import admin_only
from utilss.ring_config_manager import ring_config

logger = logging.getLogger(__name__)

class RingAdmin(commands.Cog):
    """Administrative commands for ring match configuration."""
    
    def __init__(self, bot: commands.Bot):
        self.bot = bot
    
    ring_admin_group = app_commands.Group(
        name="radm",
        description="Manage ring match configuration.",
        default_permissions=discord.Permissions(administrator=True)
    )
    
    config_group = app_commands.Group(
        name="cfg",
        description="Ring configuration management.",
        parent=ring_admin_group
    )
    
    cache_group = app_commands.Group(
        name="ch",
        description="Ring cache management.",
        parent=ring_admin_group
    )
    
    @config_group.command(name="view", description="View current ring configuration.")
    @admin_only()
    async def view_config(self, interaction: discord.Interaction):
        """Display the current ring configuration."""
        logger.info(f"Admin {interaction.user.name} ({interaction.user.id}) viewing ring configuration")
        
        await interaction.response.defer(thinking=True, ephemeral=True)
        
        try:
            config = await ring_config.get_config()
            
            # Build YAML-style configuration display
            win_calc = config.get('win_calculation', {})
            loss_calc = config.get('loss_calculation', {})
            
            yaml_content = f"""```yaml
            # Ring Match Configuration

            auto_win_trophies: {config.get('auto_win_trophies', 15)}
            penalty_trophies: {config.get('penalty_trophies', 15)}

            win_calculation:
            base_gain: {win_calc.get('base_gain', 30)}
            min_gain: {win_calc.get('min_gain', 20)}
            max_gain: {win_calc.get('max_gain', 40)}
            ovr_multiplier: {win_calc.get('ovr_multiplier', 0.5)}
            random_variation: {win_calc.get('random_variation', 2)}

            loss_calculation:
            base_loss: {loss_calc.get('base_loss', -20)}
            min_loss: {loss_calc.get('min_loss', -30)}
            max_loss: {loss_calc.get('max_loss', -10)}
            ovr_multiplier: {loss_calc.get('ovr_multiplier', 0.5)}
            random_variation: {loss_calc.get('random_variation', 2)}
            ```"""
            
            embed = discord.Embed(
                title="Ring Match Configuration",
                description=yaml_content,
                color=discord.Color.blue()
            )
            
            # Last Updated with IST
            last_updated = config.get('last_updated')
            if last_updated and isinstance(last_updated, datetime):
                # Convert to IST (UTC +5:30)
                from datetime import timedelta
                ist_time = last_updated + timedelta(hours=5, minutes=30)
                embed.set_footer(text=f"Last Updated: {ist_time.strftime('%Y-%m-%d %H:%M:%S')} IST (GMT +5:30)")
            else:
                embed.set_footer(text="Configuration Status: Active")
            
            await interaction.followup.send(embed=embed, ephemeral=True)
            
        except Exception as e:
            logger.error(f"Error viewing ring configuration: {e}", exc_info=True)
            await interaction.followup.send(
                "❌ An error occurred while fetching the configuration.",
                ephemeral=True
            )
    
    @config_group.command(name="set", description="Update ring configuration values.")
    @app_commands.describe(
        setting="The configuration setting to update",
        value="The new value for the setting"
    )
    @admin_only()
    async def set_config(
        self,
        interaction: discord.Interaction,
        setting: Literal[
            "auto_win_trophies",
            "penalty_trophies",
            "win_base_gain",
            "win_min_gain",
            "win_max_gain",
            "win_ovr_multiplier",
            "win_random_variation",
            "loss_base_loss",
            "loss_min_loss",
            "loss_max_loss",
            "loss_ovr_multiplier",
            "loss_random_variation"
        ],
        value: float
    ):
        """Update a specific ring configuration value."""
        logger.info(f"Admin {interaction.user.name} ({interaction.user.id}) updating ring config: {setting} = {value}")
        
        await interaction.response.defer(thinking=True, ephemeral=True)
        
        try:
            # Prepare the update based on setting type
            updates = {}
            
            # Direct settings
            if setting in ["auto_win_trophies", "penalty_trophies"]:
                if value < 0 or value > 100:
                    await interaction.followup.send(
                        f"❌ Invalid value for `{setting}`. Must be between 0 and 100.",
                        ephemeral=True
                    )
                    return
                updates[setting] = int(value)
            
            # Win calculation settings
            elif setting.startswith("win_"):
                field_name = setting.replace("win_", "")
                current_config = await ring_config.get_config()
                win_calc = current_config.get("win_calculation", {}).copy()
                
                # Validation
                if field_name in ["base_gain", "min_gain", "max_gain", "random_variation"]:
                    if value < 0 or value > 100:
                        await interaction.followup.send(
                            f"❌ Invalid value for `{setting}`. Must be between 0 and 100.",
                            ephemeral=True
                        )
                        return
                    win_calc[field_name] = int(value)
                elif field_name == "ovr_multiplier":
                    if value < 0 or value > 2:
                        await interaction.followup.send(
                            f"❌ Invalid value for `{setting}`. Must be between 0 and 2.",
                            ephemeral=True
                        )
                        return
                    win_calc[field_name] = float(value)
                
                updates["win_calculation"] = win_calc
            
            # Loss calculation settings
            elif setting.startswith("loss_"):
                field_name = setting.replace("loss_", "")
                current_config = await ring_config.get_config()
                loss_calc = current_config.get("loss_calculation", {}).copy()
                
                # Validation
                if field_name in ["base_loss", "min_loss", "max_loss"]:
                    if value > 0 or value < -100:
                        await interaction.followup.send(
                            f"❌ Invalid value for `{setting}`. Must be between -100 and 0.",
                            ephemeral=True
                        )
                        return
                    loss_calc[field_name] = int(value)
                elif field_name == "random_variation":
                    if value < 0 or value > 20:
                        await interaction.followup.send(
                            f"❌ Invalid value for `{setting}`. Must be between 0 and 20.",
                            ephemeral=True
                        )
                        return
                    loss_calc[field_name] = int(value)
                elif field_name == "ovr_multiplier":
                    if value < 0 or value > 2:
                        await interaction.followup.send(
                            f"❌ Invalid value for `{setting}`. Must be between 0 and 2.",
                            ephemeral=True
                        )
                        return
                    loss_calc[field_name] = float(value)
                
                updates["loss_calculation"] = loss_calc
            
            # Update the configuration
            success = await ring_config.update_config(updates)
            
            if success:
                embed = discord.Embed(
                    title="`✅ Configuration Updated`",
                    description=f"Successfully updated **{setting}** to `{value}`",
                    color=discord.Color.green()
                )
                embed.set_footer(text="Cache has been automatically refreshed.")
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.followup.send(
                    "⚠️ Configuration update failed. Please check logs.",
                    ephemeral=True
                )
                
        except Exception as e:
            logger.error(f"Error updating ring configuration: {e}", exc_info=True)
            await interaction.followup.send(
                "❌ An error occurred while updating the configuration.",
                ephemeral=True
            )
    
    @cache_group.command(name="refresh", description="Force refresh the ring configuration cache.")
    @admin_only()
    async def refresh_cache(self, interaction: discord.Interaction):
        """Force refresh the configuration cache."""
        logger.info(f"Admin {interaction.user.name} ({interaction.user.id}) refreshing ring config cache")
        
        await interaction.response.defer(thinking=True, ephemeral=True)
        
        try:
            config = await ring_config.refresh_cache()
            
            embed = discord.Embed(
                title="`✅ Cache Refreshed`",
                description="Ring configuration cache has been successfully refreshed from the database.",
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc)
            )
            
            # Show quick summary
            embed.add_field(
                name="Auto Win",
                value=f"`{config.get('auto_win_trophies', 15)}` 🏆",
                inline=True
            )
            embed.add_field(
                name="Penalty",
                value=f"`{config.get('penalty_trophies', 15)}` ⚠️",
                inline=True
            )
            
            await interaction.followup.send(embed=embed, ephemeral=True)
            
        except Exception as e:
            logger.error(f"Error refreshing ring config cache: {e}", exc_info=True)
            await interaction.followup.send(
                "❌ An error occurred while refreshing the cache.",
                ephemeral=True
            )

async def setup(bot: commands.Bot):
    await bot.add_cog(RingAdmin(bot))
    logger.info("RingAdmin cog loaded successfully")
