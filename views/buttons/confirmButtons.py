"""This module is for the confirm buttons, which are used to confirm or cancel an action.

The prompt survives an interaction that was already deferred (it goes out as a followup) or whose
token died early (it goes to the channel), and pressing a button always ends the wait, even when
removing the prompt afterwards fails. /config setup relies on that (AGEVERIFIER-G6)."""
import logging

import discord
from discord_py_utilities.messages import send_response


class confirmAction(discord.ui.View):
    """This class is for the confirm buttons, which are used to confirm or cancel an action."""
    confirmed = None
    interaction: discord.Interaction
    # Set when the prompt went out as its own message (a followup or a channel post) rather than
    # as the interaction's original response.
    message: discord.Message | None = None

    async def send_message(self, interaction, description="Are you sure you want to confirm this action?", ephemeral=False):
        embed = await self.create_embed(description=description)
        self.interaction = interaction
        if not interaction.response.is_done():
            await send_response(interaction, " ", embed=embed, view=self, ephemeral=ephemeral)
            return
        try:
            self.message = await interaction.followup.send(embed=embed, view=self, ephemeral=ephemeral, wait=True)
        except discord.HTTPException as e:
            # The token is gone (Unknown interaction / Invalid Webhook Token); the channel still works.
            logging.info(f"Confirm prompt fell back to the channel: {e}")
            self.message = await interaction.channel.send(embed=embed, view=self)

    async def remove_message(self):
        try:
            if self.message is not None:
                await self.message.delete()
            else:
                await self.interaction.delete_original_response()
        except discord.HTTPException as e:
            # Already deleted by staff, or the token expired; the answer has been recorded either way.
            logging.info(f"Could not remove the confirm prompt: {e}")

    async def create_embed(self, description):
        embed = discord.Embed(title="Confirm action", description=description, color=discord.Color.green())
        return embed

    async def answer(self, interaction: discord.Interaction, confirmed: bool, text: str):
        # Record the answer before any Discord call, so a failed reply can't leave the caller waiting.
        self.confirmed = confirmed
        self.stop()
        try:
            await send_response(interaction, text, ephemeral=True)
        except Exception as e:
            logging.info(f"Could not acknowledge the confirm button: {e}")
        await self.remove_message()

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.green, custom_id="confirm")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Confirms the action"""
        await self.answer(interaction, True, "Confirmed!")

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.red, custom_id="cancel")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Cancels the action"""
        await self.answer(interaction, False, "Cancelled!")
