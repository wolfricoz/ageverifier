import logging

import discord
from classes.messagedestination import send_dm
from classes.responses import send_response
from databases.transactions.VerificationTransactions import VerificationTransactions
from views.modals.inputmodal import send_modal


#
class IdReviewButton(discord.ui.View) :
	def __init__(self, reverify: bool =False) :
		super().__init__(timeout=None)
		self.reverify = reverify

	custom_id = "id_review_buttons"

	@discord.ui.button(label="Review ID", style=discord.ButtonStyle.blurple, custom_id="id_review")
	async def idverify(self, interaction: discord.Interaction, button: discord.ui.Button) :
		member = await self.load_data(interaction)
		if member is None :
			return await send_response(interaction, "Could not load user data from message!", ephemeral=True)
		if not interaction.user.guild_permissions.administrator :
			return await send_response(interaction, "You must have the administrator permission to execute this action!",
			                           ephemeral=True)
		idcheck = VerificationTransactions().get_id_info(member.id)
		if not idcheck :
			return await send_response(interaction, f"No ID verification request found for <@{member.id}>",
			                           ephemeral=True)
		if not idcheck.idmessage :
			return await send_response(interaction,
			                           f"ID verification message expired for <@{member.id}>, we hold these up to 7 days.",
			                           ephemeral=True)

		# fetch the image from DMs
		if not member.dm_channel :
			await member.create_dm()


		try :
			message = await member.dm_channel.fetch_message(idcheck.idmessage)
		except discord.HTTPException as e :
			logging.info(f"[ID Review] Could not fetch the ID message of {member.id}: {e}")
			return await send_response(interaction, f"The ID of <@{member.id}> can't be opened; it has probably been deleted. "
			                                        f"Ask them to submit it again.", ephemeral=True)
		logging.info(f"[ID Review] {interaction.user}({interaction.user.id}) viewed the ID of "
		             f"{member.id} in {interaction.guild.name}({interaction.guild.id})")
		await send_response(interaction, f"Here is the ID verification request for <@{member.id}>\n"
		                                 f"{message.attachments[0].url}", ephemeral=True)

	@discord.ui.button(label="Confirm Date of Birth", style=discord.ButtonStyle.green, custom_id="confirm_dob")
	async def idconfirm(self, interaction: discord.Interaction, button: discord.ui.Button) :
		if not interaction.user.guild_permissions.administrator :
			return await send_response(interaction, "You must have the administrator permission to execute this action!",
			                           ephemeral=True)
		member = await self.load_data(interaction)
		if member is None :
			return await send_response(interaction, "Could not load user data from message!", ephemeral=True)

		from views.modals.idverify import IdVerifyModal

		# After a restart one view serves every review, so self.reverify is lost; the embed still says it.
		reverify = self.reverify or any(field.name == "Reverify" for field in interaction.message.embeds[0].fields)
		await interaction.response.send_modal(IdVerifyModal(member, interaction.message, reverify=reverify))
		return None

	@discord.ui.button(label="Decline ID", style=discord.ButtonStyle.red, custom_id="decline_id")
	async def decline(self, interaction: discord.Interaction, button: discord.ui.Button) :
		if not interaction.user.guild_permissions.administrator :
			return await send_response(interaction, "You must have the administrator permission to execute this action!",
			                           ephemeral=True)
		member = await self.load_data(interaction)
		if member is None :
			return await send_response(interaction, "Could not load user data from message!", ephemeral=True)

		reason = await send_modal(interaction, title="Decline ID Verification",
		                          confirmation=f"Thank you for providing a reason for declining the ID verification for <@{member.id}>.")
		if reason is None :
			# Closed without a reason: the review stays open and the ID is kept.
			return None
		idcheck = VerificationTransactions().get_id_info(member.id)

		logging.info(f"[ID Decline] {interaction.user}({interaction.user.id}) declined the ID of "
		             f"{member.id} in {interaction.guild.name}({interaction.guild.id})")
		await send_response(interaction,
		                    f"Declined ID verification for: <@{member.id}> by {interaction.user.mention}", )
		if idcheck and idcheck.idmessage :
			try :
				from classes.idcheck import IdCheck
				await IdCheck.remove_idmessage(member, idcheck)

			except (discord.NotFound, discord.Forbidden) as e :
				logging.info(f"Could not delete previous ID message for {member.id}: {e}")
		delivered = await send_dm(member,
		                          "Your ID verification has been declined by the server staff with the following reason:\n"
		                          f"{reason}")
		if not delivered :
			await send_response(interaction, f"<@{member.id}> couldn't be told by DM; their DMs are probably closed.", ephemeral=True)
		try :
			await interaction.message.delete()
		except discord.HTTPException as e :
			logging.info(f"Could not delete the ID review of {member.id}: {e}")
		return None

	async def load_data(self, interaction: discord.Interaction) -> discord.Member | None :
		"""The member of the review that was pressed. Returned, never stored on self: one view serves every
		review in every server, so another press can come in at any await."""
		if len(interaction.message.embeds) < 1 :
			return None
		user_id = int(interaction.message.embeds[0].footer.text)
		member = interaction.guild.get_member(user_id)
		if member is None :
			try :
				member = await interaction.guild.fetch_member(user_id)
			except Exception :
				return None
		return member
