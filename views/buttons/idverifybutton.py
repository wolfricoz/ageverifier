import discord
from discord_py_utilities.messages import send_message

from classes.access import AccessControl
from classes.idcheck import IdCheck as IdCheckClass
from classes.premium import premium_only
from classes.responses import send_response
from databases.transactions.VerificationTransactions import VerificationTransactions
from views.modals.idverify import IdVerifyModal


#
class IdVerifyButton(discord.ui.View) :
	def __init__(self) :
		super().__init__(timeout=None)

	custom_id = "id_verify_buttons"

	@discord.ui.button(label="Request ID", style=discord.ButtonStyle.blurple, custom_id="id_request")
	async def idverify(self, interaction: discord.Interaction, button: discord.ui.Button) :
		if not interaction.user.guild_permissions.administrator :
			return await send_response(interaction, "You must have the administrator permission to execute this action!", ephemeral=True)
		user = await self.load_data(interaction)
		if user is None :
			return await send_response(interaction, "Could not load user data from message!", ephemeral=True)
		if not AccessControl().is_premium(interaction.guild.id):
			return await premium_only(interaction, "Requesting an ID through the bot", "blocked_id_request_button",
			                          "Without it, please reach out to the user and then use the **Confirm ID Verify** button.")

		idcheck = VerificationTransactions().get_id_info(user.id)
		if not idcheck :
			return await send_response(interaction, f"No ID verification request found for <@{user.id}>", ephemeral=True)

		if not await IdCheckClass.send_id_check(interaction, user, idcheck) :
			return None
		await send_message(interaction.channel, f"{interaction.user.mention} sent a request to review the ID for <@{user.id}>.")



		return None

	@discord.ui.button(label="Confirm ID Verify", style=discord.ButtonStyle.green, custom_id="id_verify")
	async def idconfirm(self, interaction: discord.Interaction, button: discord.ui.Button) :
		if not interaction.user.guild_permissions.administrator :
			return await send_response(interaction, "You must have the administrator permission to execute this action!", ephemeral=True)
		user = await self.load_data(interaction)
		if user is None :
			return await send_response(interaction, "Could not load user data from message!", ephemeral=True)

		await interaction.response.send_modal(IdVerifyModal(user, interaction.message))
		return None

	@discord.ui.button(label="Remove ID Check", style=discord.ButtonStyle.red, custom_id="remove")
	async def remove(self, interaction: discord.Interaction, button: discord.ui.Button) :
		if not interaction.user.guild_permissions.administrator :
			return await send_response(interaction, "You must have the administrator permission to execute this action!", ephemeral=True)
		user = await self.load_data(interaction)
		if user is None :
			return await send_response(interaction, "Could not load user data from message!", ephemeral=True)

		if VerificationTransactions().set_idcheck_to_false(user.id, server=interaction.guild.name) is False :
			await send_response(interaction,f"Can't find entry: <@{user.id}>")
			return None
		await send_response(interaction, f"Deleted entry: <@{user.id}>")
		await interaction.message.delete()
		return None

	@discord.ui.button(label="User Left", style=discord.ButtonStyle.red, custom_id="left")
	async def left(self, interaction: discord.Interaction, button: discord.ui.Button) :
		if not interaction.user.guild_permissions.administrator :
			return await send_response(interaction, "You must have the administrator permission to execute this action!", ephemeral=True)
		await interaction.message.delete()
		return None


	async def load_data(self, interaction: discord.Interaction) -> discord.Member | None :
		"""The member of the ID check that was pressed. Returned, never stored on self: one view serves every
		ID check in every server, so another press can come in at any await."""
		if len(interaction.message.embeds) < 1 :
			return None
		return interaction.guild.get_member(int(interaction.message.embeds[0].footer.text))
