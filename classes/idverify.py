import logging

import discord
from discord_py_utilities.exceptions import NoPermissionException
from discord_py_utilities.messages import send_message

from classes.AgeCalculations import AgeCalculations
from classes.devroom import notify_audit
from classes.lobbyprocess import LobbyProcess
from classes.permissions_notice import PermissionNotice
from classes.responses import send_response
from classes.support.queue import Queue
from classes.verification.inform import notify_verified
from databases.enums.loggedmessagetype import LoggedMessageType
from databases.exceptions.PendingRemoval import PendingRemoval
from databases.transactions.ConfigData import ConfigData
from databases.transactions.LoggedMessageTransactions import LoggedMessageTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions


async def verify(user: discord.Member, interaction: discord.Interaction, dob: str, process=True, reverify=False) -> bool :
	"""ID verifies the member. False when it was refused; whoever pressed the button has been told why then."""
	if await check_staff_status(interaction, user):
		message = ("Staff members can't be verified with this command, so staff accounts can't verify each other. "
		           "If they want to be verified, they can open a ticket in the support server.")
		await _reply(interaction, message)
		return False

	if not interaction.user.guild_permissions.administrator:
		await _reply(interaction, "You must have the administrator permission to execute this action!")
		return False
	try :
		VerificationTransactions().idverify_update(user.id, dob, interaction.guild.name, server=interaction.guild.name,
		                                           guild_id=interaction.guild.id)
	except PendingRemoval as e :
		await _reply(interaction, e.staff_message(user.mention))
		return False
	age = AgeCalculations.dob_to_age(dob)
	id_message = f"**USER ID VERIFICATION**\n**ID VERIFIED BY:** {interaction.user}\n"
	await notify_verified(interaction.client, interaction.guild, user)

	# The verification is stored by now, so a channel the bot can't post in must not stop the roles.
	try :
		await LobbyProcess.log(user, interaction.guild, age, dob, interaction.user, True, id_verify=id_message, reverify=reverify)
	except (discord.HTTPException, NoPermissionException) as e :
		logging.warning(f"Could not log the ID verification of {user.id} in {interaction.guild.id}: {e}")
		await PermissionNotice.notify(interaction.guild, channel=getattr(e, "channel", None), purpose="log ID verifications")
	try :
		message = await interaction.channel.send(
			f"{user.mention} has been ID verified with `{dob}` by {interaction.user.mention}")
		# Tracked for GDPR removal: it carries the date of birth.
		LoggedMessageTransactions().track(message, user.id, LoggedMessageType.AGE_LOG)
	except discord.HTTPException as e :
		logging.info(f"Could not announce the ID verification of {user.id} in {interaction.guild.id}: {e}")
	if not process :
		return True

	await LobbyProcess.approve_user(interaction.guild, user, dob, age, interaction.user.name, idverify=True, reverify=reverify)
	# Links a user to a server and an ID check, so staff-only AUDIT, never the public #status.
	await notify_audit(interaction.client,
	                   f"{user.global_name} ({user.id}) has been ID verified by {interaction.user} in {interaction.guild.name}!")
	return True


async def _reply(interaction: discord.Interaction, message: str) :
	# /lobby idverify defers first; answering the deferral clears its "thinking..." message.
	if interaction.response.is_done() :
		return await interaction.followup.send(message, ephemeral=True)
	return await send_response(interaction, message, ephemeral=True)


async def check_staff_status(interaction: discord.Interaction, member: discord.Member)->bool:
	if member.guild_permissions.manage_guild or member.guild_permissions.manage_permissions or member.guild_permissions.manage_messages or member.guild_permissions.manage_roles or member.guild_permissions.kick_members or member.guild_permissions.ban_members or member.guild_permissions.administrator :
		return True
	if interaction.guild.owner_id == member.id :
		return True
	return False



async def check_servers(interaction: discord.Interaction, member: discord.Member)->bool:
	# Future: [QUALITY] Iterating every guild the bot is in for one member is O(guilds); this scales poorly as the bot grows.
	# Potential fix: Use join history to find guilds user joined.
	for guild in interaction.client.guilds :
		try:
			channel = await ConfigData().get_channel(guild, "verification_failure_log")
			if member in guild.members :
				Queue().add(send_message(channel, f"{member.global_name} ({member.id}) has been ID verified by {interaction.user} in {interaction.guild.name}!"))
		except Exception as e:
			logging.warning(f"Failed to inform server {e}")