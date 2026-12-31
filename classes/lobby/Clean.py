import io
import logging
import os
from datetime import UTC, datetime, timedelta

import discord
from discord_py_utilities.messages import send_message
from discord_py_utilities.permissions import check_missing_channel_permissions, check_missing_guild_permissions

from classes.permissions_notice import PermissionNotice
from classes.support.queue import Queue
from classes.text import plural
from databases.transactions.AgeVerificationTransactions import AgeVerificationTransactions
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ServerTransactions import ServerTransactions

DEBUG = os.getenv("DEBUG")


def waiting_in_lobby(member: discord.Member) -> bool :
	"""Whether the member still has to verify, so a cleanup may kick them.

	Verification takes the lobby roles away, so holding one means they are waiting. A server without lobby roles is
	judged by the roles verification gives and by whether AgeVerifier verified the member there. Bots never verify.
	"""
	if member.bot is True :
		return False
	held = {role.id for role in member.roles}
	config = ConfigData()
	lobby_roles = (config.get_key_or_none(member.guild.id, "server_join_role") or []) + (
			config.get_key_or_none(member.guild.id, "verification_remove_role") or [])
	if lobby_roles :
		return any(int(role) in held for role in lobby_roles)
	verified_roles = config.get_key_or_none(member.guild.id, "verification_add_role") or {}
	if any(int(role) in held for role in verified_roles) :
		return False
	return not AgeVerificationTransactions().verified_in(member.id, member.guild.id)


async def clean_lobby(bot, guild: discord.Guild, custom_days = None, clean = True, kick = True) :
	"""Cleans the lobby and posts a report. Returns the channel the report went to, or None when there was none."""
	# Setup for the function; preparing the variables.
	logging.info(f"cleaning lobby for {guild.name} with variables:")
	logging.info(f" {guild.id}: clean: {clean}, kick: {kick}, custom_days: {custom_days}")
	count_messages = 0
	kicked_users = {}
	lobby_channel = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, "server_join_channel"))
	mod_lobby = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, "approval_channel"))
	days = ConfigData().get_key_int_or_zero(guild.id, "clean_lobby_days")
	if custom_days:
		days = custom_days
	guild_db = ServerTransactions().get(guild.id)
	invite = guild_db.invite if guild_db else None
	removal_message = (
		f"You have been removed from the server due to {plural(days, 'day')} of inactivity. "
		f"If you’d like to rejoin, you’re always welcome back!"
		f"{f' Here’s a new invite link: {invite}' if invite else ''}"
	)
	info_message = "[NOTICE] All actions are taken through the queue system, meaning you may not see immediate results. The bot may take 10m to 24 hours depending on the amount of messages.\n"

	if not lobby_channel :
		logging.warning(f"[clean-up] No lobby channel found for {guild.name}")
		return
	# A negative number would put the cutoff in the future and match everyone.
	if days < 1 :
		logging.info(f"[clean-up] Days are set to {days}, skipping {guild.name}")
		return
	removal_date = datetime.now(tz=UTC) - timedelta(days=days)

	dry_run = not kick and not clean

	# Queued kicks and deletes fail without telling anyone, so check up front. A kick that can't happen also skips the removal DM.
	if missing := check_missing_channel_permissions(lobby_channel, ["view_channel", "read_message_history"]) :
		await PermissionNotice.notify(guild, channel=lobby_channel, missing=missing, purpose="read the lobby to find members to clean up")
		return
	skipped = []
	if kick and (missing := check_missing_guild_permissions(guild, ["kick_members"])) :
		await PermissionNotice.notify(guild, missing=missing, purpose="kick members who have waited in the lobby too long")
		kick = False
		skipped.append("kicks")
	if clean and (missing := check_missing_channel_permissions(lobby_channel, ["manage_messages"])) :
		await PermissionNotice.notify(guild, channel=lobby_channel, missing=missing, purpose="clean up old lobby messages")
		clean = False
		skipped.append("message removal")

	async for message in lobby_channel.history(limit=None, before=removal_date) :
		try:
			if not message.author or not isinstance(message.author, discord.Member) :
				logging.warning(f"[clean-up] No author in {message.author}")
				count_messages += await clean_messages([message], clean)
				continue
			if not message.author.bot or message.author != bot.user or len(message.mentions) < 1 :
				continue
			if message.author != bot.user and isinstance(message.author, discord.Member) and message.author.guild_permissions.manage_messages :
				continue
			user = message.mentions[0]
			# Look the member up now: the mention says who the message was about, not whether they are still here.
			member = guild.get_member(user.id)
			if member and member.guild_permissions.manage_messages :
				continue
			# An old message only means the member waited that long if they joined before it. Someone who left
			# and rejoined still has the old welcome message from their first join, and was kicked on it.
			# joined_at can be None (Discord doesn't always send it); without it we can't tell, so don't kick.
			# Verified members keep their old welcome message too when it wasn't cleaned up, so check they still wait.
			waited_too_long = (member is not None and member.joined_at is not None and member.joined_at <= removal_date
			                   and waiting_in_lobby(member))
			# A member can have several old messages; one kick is enough.
			if waited_too_long and member.id not in kicked_users :
				kicked_users[member.id] = member.global_name or member.name
				# Only DM the members actually removed; someone who already left was never removed by us.
				if kick and not DEBUG :
					Queue().add(member.send(removal_message), 0)
					Queue().add(member.kick(reason=f"In lobby for more than {plural(days, 'day')}"), 0)
			# The message is stale either way, so it goes; otherwise every daily run would look at it again.
			count_messages += await clean_messages([message], clean and not DEBUG)
		except Exception as e:
			logging.error(f"[clean-up] {guild.name}: {e}")
	# A dry run reports what would happen; otherwise only what was done, not what was switched off or skipped.
	kicked_names = list(kicked_users.values()) if kick or dry_run else []
	if not clean and not dry_run :
		count_messages = 0
	if mod_lobby is None :
		logging.info(f"[clean-up] No approval channel to report to in {guild.name}")
		return
	if count_messages < 1 and not kicked_names and not skipped :
		await send_message(mod_lobby, f"Nothing to clean up!")
		return

	if dry_run:
		info_message = "[NOTICE] Ran in dry mode: No user have been kicked or messages have been removed.\n"
	if skipped:
		info_message += f"[NOTICE] Skipped {' and '.join(skipped)}: AgeVerifier is missing permissions. Staff were sent a notice with the fix.\n"
	await send_to_channel(mod_lobby, kicked_names, count_messages, info_message)
	return mod_lobby



async def clean_messages(messages : list[discord.Message], clean):
	"""Mass delete messages without using bulk method (often because more complex logic needs to be used)"""
	if len(messages) < 1 :
		return 0
	for message in messages :
		if clean :
			Queue().add(message.delete(), 0)
	return len(messages)


async def send_to_channel(mod_lobby: discord.TextChannel, kicked_users: list, count_messages: int, info_message: str):
	names = "\n".join(str(name) if name is not None else "Unknown User" for name in kicked_users) or "No users kicked"
	report = (
		"=== Lobby Clean Up ===\n"
		f"{info_message}"
		f"Amount of messages to be cleaned up: {count_messages}\n"
		"These users were queue'd for removal during the purge:\n"
		f"{names}"
	)
	# In memory: with one file on disk, two servers cleaning up at once could get each other's list.
	await mod_lobby.send(
		f"[Automatic Lobby Cleanup] cleaned up {plural(len(kicked_users), 'user')} and {plural(count_messages, 'message')}",
		file=discord.File(io.BytesIO(report.encode()), "autocleanup.txt")
	)
