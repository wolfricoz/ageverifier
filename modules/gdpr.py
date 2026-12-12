"""Checks the users invite info when they join and logs it"""
import asyncio
import io
import os

import discord
from discord import app_commands
from discord.ext import commands
from discord_py_utilities.messages import send_response

from classes.encryption import Encryption
from classes.gdpr import pending_removal_date
from classes.gdpr_export import build_export
from databases.transactions.AgeVerificationTransactions import AgeVerificationTransactions
from databases.transactions.DobAccessLogTransactions import DobAccessLogTransactions
from databases.transactions.MemberNoteTransactions import MemberNoteTransactions
from databases.transactions.UserTransactions import UserTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions
from views.buttons.gdprremoval import GDPRRemoval


class gdpr(commands.GroupCog, description="Commands related to your data and privacy.") :
	"""
	Commands related to your data and privacy.
	Here you can request a copy of your data or ask for it to be removed, in compliance with GDPR.
	These commands are available to all users.
	"""
	def __init__(self, bot: commands.Bot) :
		self.bot = bot

	@app_commands.command(name="removal", description="Request removal of your data")
	async def removal(self, interaction: discord.Interaction) :
		"""
		Starts the process to have your personal data removed from our database.
		When you use this command, we'll walk you through the next steps. Your data will be marked for deletion and permanently removed after a 30-day grace period.
		This action is in accordance with your rights under GDPR.

		Verifying your age will cancel the removal process, abuse of this feature may result in blacklisting.

		**Permissions:**
		- No special permissions are needed. This command can be used by anyone to manage their own data.
		"""
		removal_date = pending_removal_date(interaction.user.id)
		if removal_date is not None :
			await send_response(interaction,
			                    f"You have already requested to have your data removed.\n"
			                    f"Your data is hidden and will be permanently removed on or shortly after {removal_date}.\n\n"
			                    f"If you want to cancel the removal, submit your date of birth again before that date and we will ask you to confirm.",
			                    ephemeral=True)
			return

		user = UserTransactions().get_user(interaction.user.id)
		if user is None or user.date_of_birth is None :
			await send_response(interaction, "No data found for you.")
			return
		text = """You have requested to have your data removed under GDPR. 

- AgeVerifier can no longer confirm your age, so we will tell the servers that verified you.  
- Your data will be **hidden for 30 days** before being permanently deleted.  
- If you submit your date of birth again during this time, the removal process will be **canceled**.  

If you want to continue, please confirm your request."""

		await send_response(interaction, text, view=GDPRRemoval(), ephemeral=True)

	@app_commands.command(name="data", description="Request your data")
	async def data(self, interaction: discord.Interaction) :
		"""
		Use this command to request a copy of all the personal data we have stored about you.
		For your privacy and security, the bot will send this information directly to your DMs.

		**Permissions:**
		- No special permissions are needed. This command can be used by anyone to request their own data.
		"""
		dev = os.getenv('DEV')
		supportguild = os.getenv("SUPPORTGUILD")
		# deleted=True: a user with a pending removal still has their data on file for the rest of
		# the grace period, so a subject access request has to return it rather than claim it is gone.
		user_data = UserTransactions().get_user(interaction.user.id, deleted=True)
		id_verified = VerificationTransactions().get_id_info(interaction.user.id)
		removal_date = pending_removal_date(interaction.user.id)
		server = self.bot.get_guild(int(supportguild if supportguild else 0))

		invite = "Failed to generate invite link, please contact the developer."
		if server:
			invite_channel = server.get_channel_or_thread(int(dev if dev else 0))
			if invite_channel :
				invite = await invite_channel.create_invite(max_age=3600, max_uses=1,
				                                            reason="GDPR data request")


		if user_data is None :
			await interaction.user.send(f"**__User Data Request__**"
			                            f"\nUser: {interaction.user.mention}({interaction.user.id})"
			                            f"\n**No data found for you.**")
			return

		# Only the number: the notes are written by each server's staff, and their content is
		# handed out through a support ticket rather than posted straight into the DM.
		note_count = MemberNoteTransactions().count_for_user(interaction.user.id)
		notes_line = f"\nModeration notes: {note_count}"
		if note_count > 0 :
			notes_line += f" (to view your moderation notes, open a ticket in our [support server]({invite}))"
		verified_names = [verification.guild_name or str(verification.guild)
		                  for verification in AgeVerificationTransactions().get_for_user(interaction.user.id)]
		# Capped so a member of many servers can't push the DM past Discord's 2000 characters.
		verified_in = ", ".join(verified_names) if verified_names else "None"
		if len(verified_in) > 600 :
			verified_in = verified_in[:600].rsplit(", ", 1)[0] + f" and more ({len(verified_names)} in total)"

		# Everything, as a file: the summary below is what fits in one message.
		export = await asyncio.to_thread(build_export, interaction.user.id)
		export_file = discord.File(io.BytesIO(export.encode()), filename=f"ageverifier-data-{interaction.user.id}.txt") if export else None

		await interaction.user.send(f"**__User Data Request__**"
		                            f"\nUser: {interaction.user.mention}({interaction.user.id})"
		                            f"\ndate of birth (decrypted): {Encryption().decrypt(user_data.date_of_birth) if user_data.date_of_birth is not None else 'Not set'}"
		                            f"\nLast server: {user_data.server if user_data.server is not None else 'Not set'}"
		                            f"\nVerified in: {verified_in}"
		                            f"\nID Verified: {'Yes' if id_verified and id_verified.idverified else 'No'}"
		                            f"\nOn the ID check list: {'Yes' if id_verified and id_verified.idcheck else 'No'}"
		                            f"\nPending removal: {f'Yes, scheduled for on or shortly after {removal_date}' if removal_date else 'No'}"
		                            f"{notes_line}"
		                            f"\nDate of birth lookups through our API (last year): {DobAccessLogTransactions().count_for_user(interaction.user.id)}"
		                            f"\n\nThe attached file has everything AgeVerifier stores about you, including join history and ID check details."
		                            f"\n\n-# Note: All personal data is encrypted and stored securely. If you have any questions or concerns please contact the developer `ricostryker` or join our [support server]({invite}) and open a ticket.",
		                            file=export_file)

		await send_response(interaction, "Your data will be sent to you through DM..", ephemeral=True)


async def setup(bot) :
	"""Adds cog to the bot"""
	await bot.add_cog(gdpr(bot))
