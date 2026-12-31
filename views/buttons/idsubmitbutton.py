import logging

import discord
from discord_py_utilities.messages import await_message, send_message

from classes.responses import send_response
from classes.verification.setup_check import describe_setting
from databases.transactions.ConfigData import ConfigData
from databases.transactions.VerificationTransactions import VerificationTransactions
from views.buttons.idreviewbuttons import IdReviewButton
from views.buttons.idwithdrawbutton import attach_withdraw_button


#
class IdSubmitButton(discord.ui.View) :
	def __init__(self, user_initiated: bool = False, reverify = False) :
		super().__init__(timeout=None)
		self.user_initiated = user_initiated
		self.reverify = reverify

	custom_id = "id_submit_buttons"

	# Discord caps a bot's file uploads at 25 MB regardless of guild boost tier.
	DISCORD_BOT_UPLOAD_LIMIT = 25 * 1024 * 1024




	@discord.ui.button(label="Submit ID", style=discord.ButtonStyle.blurple, custom_id="id_answer")
	async def idverify(self, interaction: discord.Interaction, button: discord.ui.Button) :
		# Acknowledge straight away: await_message() below waits up to 10 minutes without answering the
		# interaction, and an interaction that isn't answered within 3 seconds can never be responded to or
		# followed up on again (Unknown interaction -> Invalid Webhook Token, AGEVERIFIER-EC). Deferring keeps
		# the followup webhook valid for 15 minutes, so every send_response() below lands as a followup.
		try:
			await interaction.response.defer()
		except discord.HTTPException as e:
			logging.info(f"Could not defer the ID submit interaction for {interaction.user.id}: {e}")
		guild, reverify = await self.load_data(interaction)
		if guild is None:
			await send_response(interaction, "Could not load guild data from message. Please contact the developer.", ephemeral=True)
			return
		if interaction.user not in guild.members:
			await send_response(interaction, "You are not a member of this server.", ephemeral=True)
			return
		try:
			message = await await_message(interaction, """ID verification reminder:
	* Black out everything on your ID except your date of birth (DOB). Make sure the DOB is clear and legible.
	* Include a handwritten note in the same image with your username, the text For ID verification, and the current date (YYYY-MM-DD).
	* Send the redacted ID image and the note together in one message.
	
	By providing your ID, you consent to AgeVerifier storing it for a maximum of 7 days.
	""")
		except TimeoutError:
			await send_response(interaction, "You did not respond in time. Please try again.", ephemeral=True)
			return
		if len(message.attachments) < 1:
			await send_response(interaction, "No attachments attached to this message")
			return
		if len(message.attachments) > 1:
			return await send_response(interaction, "Too many attachments attached to this message, please send only 1 image.")

		channel_key = "approval_channel" if self.requested_by_member(interaction.message) else "verification_failure_log"
		mod_channel: discord.TextChannel = guild.get_channel_or_thread(
			ConfigData().get_key_int_or_zero(guild.id, channel_key))
		if mod_channel is None:
			await send_response(interaction, f"This server's {describe_setting(channel_key)} is not set, please contact the server staff.", ephemeral=True)
			return
		attachment = message.attachments[0]
		if attachment.size > self.DISCORD_BOT_UPLOAD_LIMIT:
			await send_response(
				interaction,
				f"Your image is too large ({attachment.size / 1024 / 1024:.1f} MB). "
				f"The maximum accepted size is {self.DISCORD_BOT_UPLOAD_LIMIT // (1024 * 1024)} MB. "
				"Please compress or resize it and try again.",
				ephemeral=True,
			)
			return
		# Safety net for anything the size check can't predict: don't let a rejected upload
		# surface as an unhandled error.
		try:
			message = await send_message(
				interaction.user,
				"Thank you — we received your ID for verification. Attached is a private copy of what you submitted.\n\n"
				"This message is the only storage location for your submission. We keep it on Discord for review only, for up to 7 days. "
				"When the review is complete, or 7 days pass (whichever comes first), this message will be deleted and no other copies will be kept.\n\n"
				"You can withdraw your consent at any time with the button below: it deletes your ID straight away and cancels the review.",
				files=[await attachment.to_file()]
			)
		except discord.HTTPException as e:
			logging.error(f"Failed to store ID copy for {interaction.user.id} in {guild.name}: {e}", exc_info=True)
			await send_response(
				interaction,
				"We couldn't store your ID — Discord rejected the upload, most likely because the file is too large. "
				"Please try again with a smaller image, or contact server staff if this keeps happening.",
				ephemeral=True,
			)
			await send_message(mod_channel, f"[ID submit fail] Could not store an ID copy for {interaction.user.mention}; they were asked to retry with a smaller image.")
			return
		idcheck = VerificationTransactions().get_id_info(interaction.user.id)
		if idcheck and idcheck.idmessage:
			from classes.idcheck import IdCheck
			await IdCheck.remove_idmessage(interaction.user, idcheck)

		try:
			VerificationTransactions().add_idcheck(interaction.user.id, idcheck=False)
			VerificationTransactions().update_verification(interaction.user.id, idmessage=message.id)
		except Exception as e:
			logging.error(f"Failed to update ID record for {interaction.user.id} in {guild.name}: {e}", exc_info=True)
			await send_message(mod_channel, f"[ID record fail] Failed to update ID record, continuing verification.")
		embed = discord.Embed(
			title="ID Verification Submission",
			description=f"Submission from {interaction.user.mention}.",
			color=discord.Color.blue()
		)
		embed.add_field(
			name="Staff Notice",
			value="Do not share this ID outside of staff members responsible for verification or save this ID. Abuse will be grounds for immediate blacklisting.",
			inline=False
		)
		if reverify:
			embed.add_field(name="Reverify", value="true")
		embed.set_footer(text=interaction.user.id)
		staff_message = await mod_channel.send(f"{interaction.user.mention} has submitted an ID for verification.", embed=embed, view=IdReviewButton(reverify=reverify))
		await attach_withdraw_button(message, staff_message)
		await send_response(interaction, "Your ID submission has been sent to the server staff for review. You will be notified once the review is complete.", ephemeral=True)
		await self.disable_buttons(interaction)

	@discord.ui.button(label="Decline ID Verification", style=discord.ButtonStyle.red, custom_id="id_decline")
	async def iddecline(self, interaction: discord.Interaction, button: discord.ui.Button):
		guild, _ = await self.load_data(interaction)
		if guild is None:
			await send_response(interaction, "Could not load guild data from message. Please contact the developer.", ephemeral=True)
			return
		if interaction.user not in guild.members:
			await send_response(interaction, "You are not a member of this server.", ephemeral=True)
			return
		await send_response(interaction, f"{interaction.user.mention} You have declined to submit ID verification. You will not be able to proceed with verification without submitting ID. If you change your mind, you can click the 'Submit ID' button again.", ephemeral=True)
		mod_channel = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, "approval_channel"))
		if mod_channel is None:
			await send_response(interaction, f"This server's {describe_setting('approval_channel')} is not set, please contact the server staff.", ephemeral=True)
			return
		await mod_channel.send(f"{interaction.user.mention} ({interaction.user.id}) has declined to submit ID verification.")

	async def disable_buttons(self, interaction: discord.Interaction):
		view = IdSubmitButton(self.user_initiated, self.reverify)
		for item in view.children:
			item.disabled = True
		try:
			await interaction.message.edit(view=view)
		except Exception:
			pass

	def requested_by_member(self, message: discord.Message) -> bool :
		"""Whether the member asked for ID verification themselves, rather than staff requesting it.

		After a restart one view serves every request and user_initiated is lost, so read it from the message: only
		requests from staff carry the "ID Check" field with their reason (IdCheck.send_id_check)."""
		return self.user_initiated or not any(field.name == "ID Check" for field in message.embeds[0].fields)

	async def load_data(self, interaction: discord.Interaction) -> tuple[discord.Guild | None, bool]:
		"""The server the ID is for (None when it can't be found) and whether this is a reverification.

		Returned, never stored on self: one view serves every request, and members get up to 10 minutes to
		send their ID, so other presses come in while this one waits."""
		if len(interaction.message.embeds) < 1:
			return None, False
		embed = interaction.message.embeds[0]

		if not embed.footer.text or not embed.footer.text.isnumeric():
			return None, False

		reverify = self.reverify or any(field.name == "Reverify" for field in embed.fields)
		guild = interaction.client.get_guild(int(embed.footer.text))
		if not guild:
			try:
				guild = await interaction.client.fetch_guild(int(embed.footer.text))
			except Exception:
				return None, False
		return guild, reverify
