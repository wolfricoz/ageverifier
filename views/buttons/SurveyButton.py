import discord

from classes.responses import send_response
from views.modals.SurveyModal import SurveyModal


class SurveyButton(discord.ui.View) :
	def __init__(self, ) :
		super().__init__(timeout=None)
		pass
	custom_id = "Survey_buttons"

	@discord.ui.button(label="Answer Survey", style=discord.ButtonStyle.green, custom_id="Asurvey")
	async def allow(self, interaction: discord.Interaction, button: discord.ui.Button) :
		"""This is a button"""
		guild = await self.load_data(interaction)
		if guild is None :
			return await send_response(interaction, "Could not load server data from message!", ephemeral=True)
		await interaction.response.send_modal(
			SurveyModal(interaction.client, "Server Feedback Survey", guild.id)
		)
		await self.disable_buttons(interaction)

	async def disable_buttons(self, interaction: discord.Interaction) :
		# A new view: this one is shared by every survey, so its own button must stay enabled.
		view = SurveyButton()
		for item in view.children :
			item.disabled = True
		try :
			await interaction.message.edit(view=view)
		except Exception :
			pass

	async def load_data(self, interaction: discord.Interaction) -> discord.Guild | None :
		"""The server the survey is for, read from the embed"""
		if len(interaction.message.embeds) < 1 :
			return None
		guild_id = interaction.message.embeds[0].footer.text
		# None when the bot has left the server: there is no channel to post the answers in then.
		return interaction.client.get_guild(int(guild_id)) if guild_id and guild_id.isdigit() else None
