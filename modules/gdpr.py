"""The /gdpr commands: commands related to your data and privacy.

Here you can request a copy of your data or ask for it to be removed, in compliance with GDPR.
These commands are available to all users.
"""
import asyncio
import io
import logging
import os

import discord
from discord import app_commands
from discord.ext import commands

from classes.gdpr import pending_removal_date
from classes.gdpr_export import build_export, build_summary
from classes.responses import send_response
from databases.transactions.UserTransactions import UserTransactions
from views.buttons.gdprremoval import GDPRRemoval


class gdpr(commands.GroupCog, description="Commands related to your data and privacy.") :
	"""Request a copy of your data or its removal, in compliance with GDPR. Available to all users."""
	def __init__(self, bot: commands.Bot) :
		self.bot = bot

	@app_commands.command(name="removal", description="Request removal of your data")
	async def removal(self, interaction: discord.Interaction) :
		"""
		Starts the process to have your personal data removed from our database.
		When you use this command, we'll walk you through the next steps. Your data will be marked for deletion and permanently removed after a 30-day grace period.
		This action is in accordance with your rights under GDPR.

		This also works if you never verified your age: everything we store about you is removed.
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
		if user is None :
			await send_response(interaction, "No data found for you, so there is nothing to remove.", ephemeral=True)
			return
		# Without a date of birth there can still be join history, an ID check or notes to remove.
		text = """You have requested to have your data removed under GDPR. 

- If a server verified your age with AgeVerifier, we can no longer confirm it and will tell that server.  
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
		# Collecting everything can take longer than Discord's 3 seconds.
		await interaction.response.defer(ephemeral=True)
		dev = os.getenv('DEV')
		supportguild = os.getenv("SUPPORTGUILD")
		server = self.bot.get_guild(int(supportguild if supportguild else 0))

		invite = "Failed to generate invite link, please contact the developer."
		if server:
			invite_channel = server.get_channel_or_thread(int(dev if dev else 0))
			if invite_channel :
				try :
					invite = await invite_channel.create_invite(max_age=3600, max_uses=1,
					                                            reason="GDPR data request")
				except discord.HTTPException as e :
					# The support invite is an extra; the member's data matters more.
					logging.warning(f"Could not create the support invite for a data request: {e}")


		# The summary is kept under Discord's 2000 characters; everything is in the attached file.
		summary = await asyncio.to_thread(build_summary, interaction.user.id, interaction.user.mention, str(invite))
		if summary is None :
			await send_response(interaction, "No data found for you.", ephemeral=True)
			return

		export = await asyncio.to_thread(build_export, interaction.user.id)
		export_file = discord.File(io.BytesIO(export.encode()), filename=f"ageverifier-data-{interaction.user.id}.txt") if export else None

		try :
			await interaction.user.send(summary, file=export_file)
		except discord.Forbidden :
			await send_response(interaction, "We couldn't DM you. Allow direct messages from this server in its Privacy "
			                                 "Settings, then run `/gdpr data` again.", ephemeral=True)
			return
		await send_response(interaction, "Your data has been sent to you by DM.", ephemeral=True)


async def setup(bot) :
	"""Adds cog to the bot"""
	await bot.add_cog(gdpr(bot))
