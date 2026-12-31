
import discord
from discord import app_commands
from discord.ext import commands
from discord_py_utilities.messages import send_message

from classes.access import AccessControl
from classes.devroom import notify_audit
from classes.encryption import Encryption
from classes.gdpr import pending_removal_date
from classes.idcheck import IdCheck
from classes.premium import premium_only, show_hint
from classes.responses import send_response
from classes.support.queue import Queue
from classes.verification.idlistnotice import notify_added_to_id_list
from databases.current import IdVerification
from databases.transactions.VerificationTransactions import VerificationTransactions
from resources.data.responses import StringStorage
from views.buttons.confirm import Confirm
from views.buttons.confirmButtons import confirmAction
from views.buttons.reasonchoice import ReasonChoice
from views.modals.inputmodal import send_modal


class idcheck(commands.GroupCog, description="Commands for managing manual ID verification requests.") :
	"""
	Commands for managing manual ID verification requests.
	These tools are for server staff to flag users who require a manual ID check and to manage that status.
	Access to these commands is restricted.
	"""
	def __init__(self, bot: commands.Bot) :
		self.bot = bot
		self.index = 0


	@app_commands.command(description="Retrieves the ID check status for a specific user.")
	@app_commands.checks.has_permissions(manage_messages=True)
	async def get(self, interaction: discord.Interaction,
	              user: discord.User) :
		"""
        Retrieves the ID check status for a specific user.
        This command will show you if a user is flagged for a manual ID check, the reason for it, and if they have been verified.
        The information is sensitive and will be shown to you privately.

        **Permissions:**
        - You'll need the `Manage Messages` permission to use this command.
        """
		await send_response(interaction, f"⌛ checking if {user.mention} is on the ID list", ephemeral=True)
		removal_date = pending_removal_date(user.id)
		user = VerificationTransactions().get_id_info(user.id)
		if user is None :
			# A pending removal is worth reporting even with no ID check entry - a bare "Not found"
			# would leave staff thinking there is nothing to know about this user.
			if removal_date :
				await interaction.followup.send(
					f"Not found on the ID list, but this user has requested data removal. "
					f"Their data is scheduled to be permanently removed on or shortly after {removal_date}.", ephemeral=True)
				return
			await interaction.followup.send("Not found", ephemeral=True)
			return
		data = {
			"user"                 : user.uid,
			"Reason"               : user.reason,
			"idcheck"              : user.idcheck,
			"idverified"           : user.idverified,
			"verifieddob"          : Encryption().decrypt(user.verifieddob) if user.verifieddob else "",
			"server"               : user.server if user.server else "",
			"Pending GDPR removal" : f"Yes, on or shortly after {removal_date}" if removal_date else "No",
		}

		embed = discord.Embed(title="USER INFO",
		                      description="Reminder: This data is only allowed to be shared with relevant parties.")
		for title, value in data.items() :
			embed.add_field(name=title, value=value, inline=False)
		# Straight to the followup: the interaction already has its response, and the details must stay private.
		await interaction.followup.send(StringStorage.NO_SHARE_REMINDER, embed=embed, ephemeral=True)

	@app_commands.command(description="Updates a user's ID check status.")
	@app_commands.checks.has_permissions(administrator=True)
	async def update(self, interaction: discord.Interaction, idcheck: bool,
	                 user: discord.User, reason: str = None) :
		"""
        Updates a user's ID check status.
        You can use this to manually flag a user for an ID check or to clear their flag after they've been verified.
        A reason is required to keep a log of why the status was changed.

        **Permissions:**
        - You'll need the `Administrator` permission to use this command.
        """
		await send_response(interaction, f"⌛ updating {user.mention}'s ID check entry'", ephemeral=True)

		if reason is None :
			await interaction.followup.send("Please include a reason", ephemeral=True)
			return
		existing = VerificationTransactions().get_id_info(user.id)
		VerificationTransactions().update_check(user.id, reason, idcheck, server=interaction.guild.name)
		if idcheck and (existing is None or not existing.idcheck) :
			await notify_added_to_id_list(user, interaction.guild.name, reason)
		await interaction.followup.send(
			f"{user.mention}'s userid entry has been updated with reason: {reason} and idcheck: {idcheck}", ephemeral=True)

	@app_commands.command(description="Removes a user's ID check entry from the database.")
	@app_commands.checks.has_permissions(administrator=True)
	async def delete(self, interaction: discord.Interaction,
	                 user: discord.User) :
		"""
        Removes a user's ID check entry from the database.
        This effectively clears their ID check flag. This action is logged for security purposes.

        **Permissions:**
        - You'll need the `Administrator` permission to use this command.
        """
		confirmation = confirmAction()
		await confirmation.send_message(interaction, f"Remove the ID check entry for {user.mention}?", ephemeral=True)
		await confirmation.wait()
		if not confirmation.confirmed :
			return
		if VerificationTransactions().set_idcheck_to_false(user.id, server=interaction.guild.name) is False :
			await interaction.followup.send(f"Can't find entry: <@{user.id}>", ephemeral=True)
			return
		await interaction.followup.send(f"Deleted entry: <@{user.id}>", ephemeral=True)
		Queue().add(notify_audit(interaction.client,
		                         f"{interaction.user.name} in {interaction.guild.name} removed id check for {user.global_name}"),
		            0)

	@app_commands.command(description="Flags a user and adds them to the manual ID check list.")
	@app_commands.checks.has_permissions(manage_messages=True)
	async def create(self, interaction: discord.Interaction, user: discord.User,
	                 reason: str = None) :
		"""
        Flags a user and adds them to the manual ID check list.
        This is the first step in requiring a user to provide manual identification. You must provide a reason for this action.
        If the user is already on the list, you'll be asked if you want to update their entry.

        **Permissions:**
        - You'll need the `Manage Messages` permission to use this command.
        """
		await send_response(interaction, f"⌛ creating {user.mention}'s ID check entry'", ephemeral=True)
		if reason is None :
			await send_response(interaction, "Please include a reason", ephemeral=True)
			return
		reason = discord.utils.escape_mentions(reason)

		# Look before writing: add_idcheck returned the row it had just written, so every new entry was reported as an
		# existing one, showing the reason just typed. /idcheck delete keeps the row with idcheck off, so only a
		# flagged entry counts as already on the list.
		existing = VerificationTransactions().get_id_info(user.id)
		if existing is not None and existing.idcheck :
			if await Confirm().send_confirm(interaction, f"{user.name} is on the ID list already with reason: `{existing.reason}`, do you want to update it?") is not True:
				# None: nobody answered the prompt.
				return
			VerificationTransactions().update_check(user.id, reason, True, server=interaction.guild.name)
			await send_response(interaction, f"{user.mention}'s ID check entry has been updated with reason: {reason} and idcheck: {True}", ephemeral=True)
			await show_hint("idcheck_create", interaction)
			return

		# Creates the entry, or turns a deleted (idcheck off) one back on.
		VerificationTransactions().update_check(user.id, reason, True, server=interaction.guild.name)
		await notify_added_to_id_list(user, interaction.guild.name, reason)
		await send_response(interaction,
			f"<@{user.id}>'s userid entry has been added with reason: {reason} and idcheck: {True}", ephemeral=True)
		await show_hint("idcheck_create", interaction)

	@app_commands.command(description="Sends a direct message to a user requesting they provide their ID.")
	@app_commands.checks.has_permissions(manage_messages=True)
	async def send(self, interaction: discord.Interaction, user: discord.Member) :
		"""
        Sends a direct message to a user requesting they provide their ID for verification.
        This command will first ask you for a reason, which will be included in the message to the user.
        This is a premium feature.

        **Permissions:**
        - You'll need the `Manage Messages` permission.
        - This is a Premium-only command.
        """
		if not AccessControl().is_premium(interaction.guild.id):
			return await premium_only(interaction, "Requesting an ID through the bot", "blocked_idcheck_send",
			                          "Without it, please reach out to the user and verify them manually.")

		idinfo = VerificationTransactions().get_id_info(user.id)
		# Only a flagged entry with a reason has something to keep. A deleted entry (idcheck off, no reason) used to
		# offer "Keep existing reason", which kept None, and that was then taken for a cancelled modal: nothing was sent.
		if idinfo and idinfo.idcheck and idinfo.reason :
			chooser = ReasonChoice()
			choice = await chooser.prompt(
				interaction,
				f"⚠️ {user.mention} is already on the ID check list.\n"
				f"**Current reason:** `{idinfo.reason}`\n\n"
				f"How would you like to proceed?\n"
				f"• **Update reason** — enter a new reason, then send the request\n"
				f"• **Keep existing reason** — send the request using the reason above\n"
				f"• **Cancel** — do nothing",
			)
			if choice is None or choice == ReasonChoice.CANCEL:
				return None
			if choice == ReasonChoice.UPDATE:
				reason = await send_modal(chooser.interaction, f"Adding reason to the ID check for {user.name}", "ID Check Request")
				await chooser.clear_buttons()
			else:
				reason = idinfo.reason

		else:
			reason = await send_modal(interaction, f"Adding reason to the ID check for {user.name}", "ID Check Request")
		if reason is None :
			return None
		id_check: IdVerification = VerificationTransactions().update_check(user.id, str(reason), True, server=interaction.guild.name)
		await IdCheck.send_id_log(interaction.guild, user, reason, interaction.client)
		await IdCheck.send_id_check(interaction, user, id_check)
		return None


async def setup(bot) :
	"""Adds the cog to the bot."""
	await bot.add_cog(idcheck(bot))
