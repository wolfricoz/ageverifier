"""Creates a custom warning modal for the bot."""
import logging

import discord
from classes.responses import send_response


class InputModal(discord.ui.Modal):
    custom_id = "InputModal"

    def __init__(self, confirmation, title):
        super().__init__(timeout=600, title=title)  # Set a timeout for the modal
        self.confirmation = confirmation
        self.submitted = False
    reason = discord.ui.TextInput(label='What is the reason?', style=discord.TextStyle.long, placeholder='Type your reason here...', max_length=500)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.submitted = True
        try:
            await self.send_message(interaction, self.confirmation)
        except discord.errors.HTTPException:
            pass

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logging.error(f"Error in {type(self).__name__}: {error}", exc_info=True)
        await self.send_message(interaction, f"An error occurred: {error}")

    async def send_message(self, interaction: discord.Interaction, message: str) -> None:
        """sends the message to the channel."""
        try:
            await send_response(interaction, message, ephemeral=True)
        except discord.errors.HTTPException:
            pass
        except Exception as e:
            logging.error(e)


async def send_modal(interaction: discord.Interaction, confirmation, title = 'Input Modal', max_length=500) -> str | None:
    """Shows the modal and returns the text, or None when it was closed or timed out.

    Discord doesn't report a closed modal, so that only shows once the timeout ends. Callers must stop on None."""
    view = InputModal(confirmation, title)
    view.reason.max_length = max_length
    try:
        await interaction.response.send_modal(view)
    except discord.InteractionResponded:
        # A dialog can only be the first answer to a click, so there is nothing to show and nothing was typed.
        logging.warning(f"Could not show the dialog '{title}': the interaction was already answered")
        return None

    await view.wait()
    return view.reason.value if view.submitted else None
