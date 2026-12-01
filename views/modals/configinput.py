"""Allows users to text(str) data into the database through discord.ui.Modal"""
import logging

import discord
from discord_py_utilities.messages import send_response

from classes.config.utils import ConfigUtils
from classes.support.queue import Queue
from databases.transactions.ConfigTransactions import ConfigTransactions


class ConfigInputUnique(discord.ui.Modal, title='set config message'):

    def __init__(self, key, max_length: int = 512, placeholder: str = None):
        super().__init__(timeout=None)  # Set a timeout for the modal
        self.key = key
        # Modal children are deep-copied per instance, so this only affects this modal.
        # Shorter limits are used for values Discord itself caps, such as button labels.
        self.text.max_length = max_length
        if max_length <= 80:
            self.text.style = discord.TextStyle.short
        if placeholder:
            # Discord caps a text input's placeholder at 100 characters.
            self.text.placeholder = placeholder[:100]
    text = discord.ui.TextInput(
            label='What is the message?',
            style=discord.TextStyle.long,
            placeholder='Type the message here',
            max_length=512
    )

    async def on_submit(self, interaction: discord.Interaction):
        ConfigTransactions().config_unique_add(guildid=interaction.guild.id, key=self.key, value=self.text.value, overwrite=True)
        Queue().add(ConfigUtils.log_change(interaction.guild, {self.key: self.text.value}, user_name=interaction.user.mention,
                                           ))
        await send_response(interaction, f"{self.key} has been added to the database with value:\n{self.text.value}", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logging.error(f"Error in {type(self).__name__}: {error}", exc_info=True)
        await send_response(interaction, 'Oops! Something went wrong.', ephemeral=True)


class ConfigInput(discord.ui.Modal, title='set config message'):
    custom_id = ""

    def __init__(self, key):
        super().__init__(timeout=None)
        self.key = key

    text = discord.ui.TextInput(
            label='What is the message?',
            style=discord.TextStyle.long,
            placeholder='Type your waning here...',
            max_length=1024,
    )

    async def on_submit(self, interaction: discord.Interaction):
        result = ConfigTransactions().config_unique_add(guildid=interaction.guild.id, key=self.key.upper(),
                                                      value=self.text.value, overwrite=False)
        if result is False:
            await send_response(interaction, f"{self.key} already exists", ephemeral=True)
            return

        await send_response(interaction, f"{self.key} has been added to the database with value:\n{self.text.value}", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logging.error(f"Error in {type(self).__name__}: {error}", exc_info=True)
        await send_response(interaction, 'Oops! Something went wrong.', ephemeral=True)
