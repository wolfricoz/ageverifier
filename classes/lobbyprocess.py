import datetime
import logging
import re

import discord
from discord.utils import get
from discord_py_utilities.exceptions import NoPermissionException
from discord_py_utilities.messages import send_message

from classes.AgeCalculations import AgeCalculations
from classes.ageroles import change_age_roles
from classes.devroom import notify_audit
from classes.messagedestination import send_dm, sends_to_channel, sends_to_dm
from classes.permissions_notice import PermissionNotice
from classes.support.queue import Queue
from classes.templating import dm_footer, fit, member_context, render, stored_message
from classes.whitelist import check_whitelist
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.enums.loggedmessagetype import LoggedMessageType
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ConfigTransactions import ConfigTransactions
from databases.transactions.HistoryTransactions import JoinHistoryTransactions
from databases.transactions.LoggedMessageTransactions import LoggedMessageTransactions
from databases.transactions.UserTransactions import UserTransactions
from resources.data.config_variables import DISCORD_MESSAGE_LIMIT


class LobbyProcess :

	@staticmethod
	async def approve_user(guild: discord.Guild, user: discord.Member, dob: str, age: int, staff: str, idverify: bool = False, reverify: bool =False) :
		"""Raises PendingRemoval, before anything is stored, if the user asked for their data to be removed.

		A member who verifies again is asked first and the removal is cancelled when they confirm (see
		classes.gdpr.confirm_removal_cancellation), so a removal still pending here means the approval
		came from staff or from a verification that started before the request. Neither may undo it.
		"""
		UserTransactions().refuse_if_pending_removal(user.id)
		# checks if user is on the id list
		id_msg = ""
		if await AgeCalculations.id_check(guild, user) :
			return
		logging.info(f"Approving {user}({user.id}) in {guild.name}({guild.id}) by {staff} "
		             f"(age: {age}, idverify: {idverify}, reverify: {reverify})")
		# updates user's age if it exists, otherwise makes a new entry
		exists = UserTransactions().update_user_dob(user.id, dob, guild.name, override=True, guild_id=guild.id)

		# changes user's roles; adds


		Queue().add(change_age_roles(guild, user, age, remove=reverify, reverify=reverify), priority=2)

		# Log age and dob to lobbylog
		if idverify:
			id_msg = "**ID VERIFIED**\n"
		Queue().add(LobbyProcess.log(user, guild, age, dob, staff, exists, id_verify=id_msg , reverify=reverify), priority=2)
		if not reverify :
			# fetches welcoming message and welcomes them in verification_completed_channel channel

			Queue().add(LobbyProcess.welcome(user, guild), priority=2)

		# changes user's roles; removes - Moved here to give some time between adding and removing roles (potential fixing a discord syncing bug)

			Queue().add(LobbyProcess.remove_user_roles(user, guild), priority=2)

		# Cleans up the messages in the lobby and where the command was executed
		Queue().add(LobbyProcess.clean_up(guild, user), priority=0)

	@staticmethod
	async def remove_user_roles(user: discord.Member, guild: discord.Guild) :
		id = user.id
		if isinstance(user, discord.User) :
			user = guild.get_member(id)
			if user is None :
				try:
					user = await guild.fetch_member(id)
				except Exception as e:
					logging.warning(f"Could not get user {id}: {e}")
					return
		config_rem_roles = ConfigData().get_key(guild.id, "verification_remove_role")
		rem_roles = await LobbyProcess.get_roles(guild, config_rem_roles, "verification_remove_role")
		if user is None :
			logging.info('user is none in remove_user_roles')
			return
		Queue().add(user.remove_roles(*rem_roles), priority=2)


	@staticmethod
	async def get_roles(guild, roles, key: str) :
		results = []
		for role in roles :
			verrole = get(guild.roles, id=int(role))
			if verrole is None :
				ConfigTransactions().config_key_remove(guildid=guild.id, key=key.upper(), value=role)
				# The owner may not be cached or may have closed DMs; the other roles still have to go.
				if guild.owner is not None :
					await send_dm(guild.owner, f"Role {role} couldn't be found and has been removed from the config in {guild.name}")
				continue
			results.append(verrole)
		return results


	@staticmethod
	async def channel_viewers(channel) -> list[discord.Member] :
		"""The members who can read the channel. A thread's own list has ThreadMembers, which don't say who is a bot."""
		if not isinstance(channel, discord.Thread) :
			return channel.members
		if channel.parent is not None and not channel.is_private() :
			return channel.parent.members
		members = [channel.guild.get_member(member.id) for member in await channel.fetch_members()]
		return [member for member in members if member is not None]

	@staticmethod
	async def log(user, guild, age, dob, staff, exists, id_verify = "", reverify=False) :
		# Before anything about the channel: a server without a usable age_log still has verified members, and one left
		# on NEW counts as FAILED when they leave.
		JoinHistoryTransactions().update(user.id, guild.id,
		                                 JoinHistoryStatus.VERIFIED if id_verify else JoinHistoryStatus.SUCCESS,
		                                 verification_date=datetime.datetime.now())
		# Empty variables, these may be filled based on the type of verification
		dob_field = ""
		reverify_field = ""

		lobbylog = ConfigData().get_channel_id(guild.id, "age_log")
		if reverify:
			revlog = ConfigData().get_channel_id(guild.id, "reverify_age_log")
			if revlog is not None:
				lobbylog = revlog

		channel = guild.get_channel_or_thread(lobbylog) if lobbylog else None
		# age_log may be unset or deleted; there is nowhere to log to then (AGEVERIFIER-GQ).
		if channel is None :
			logging.warning(f"{guild.name} ({guild.id}) has no usable age_log channel, verification of {user.id} was not logged")
			return

		viewers = [member for member in await LobbyProcess.channel_viewers(channel) if member.bot is False]
		if len(viewers) > 20:
			await send_message(channel, f"[SECURITY NOTICE] More than 20 non-bot users have access to the lobby log channel. AgeVerifier will not log verifications here to protect user privacy. Please reduce the number of users with access to under 20 to re-enable logging.")
			return


		if check_whitelist(guild.id) :
			dob_field = f"DOB: {dob} \n"
		if reverify:
			reverify_field = "[REVERIFICATION]\n"
		if isinstance(user, discord.User) :
			member = guild.get_member(user.id)
			# get_member() returns None when the user has already left the guild; keep the
			# original discord.User in that case so mention/id/created_at still resolve
			# instead of crashing on None (AGEVERIFIER-9Y).
			if member is not None :
				user = member

		# discord.User has no joined_at (only Member does), so guard it (AGEVERIFIER-9Y).
		joined_at = getattr(user, "joined_at", None)
		message = await send_message(channel, f"{id_verify}"
		                            f"{reverify_field}"
		                            f"user: {user.mention}\n"
		                            f"Age: {age} \n"
		                            f"{dob_field}"
		                            f"User info: \n"
		                            f"UID: {user.id} \n"
		                            f"Joined at: {joined_at.strftime('%m/%d/%Y %I:%M:%S %p') if joined_at else 'None'} \n"
		                            f"Account created at: {user.created_at.strftime('%m/%d/%Y %I:%M:%S %p')} \n"
		                            f"Executed at: {datetime.datetime.now().strftime('%m/%d/%Y %I:%M:%S %p')} \n"
		                            f"first time: {f'yes' if not exists else 'no'}\n"
		                            f"Staff: {staff}")
		# Tracked so a GDPR removal can delete this entry directly; it carries the age and, on
		# whitelisted guilds, the date of birth.
		LoggedMessageTransactions().track(message, user.id, LoggedMessageType.LOBBY_LOG)
		JoinHistoryTransactions().update(user.id, guild.id, message_id=message.id)


	@staticmethod
	async def clean_up(guild, user) :
		lobbymod = ConfigData().get_channel_id(guild.id, "approval_channel")

		channel = await ConfigData().get_channel(guild, "server_join_channel")
		# get_channel() returns None when server_join_channel is unset or deleted; nothing
		# to clean up in that case (AGEVERIFIER-EB).
		if channel is None :
			return
		messages = channel.history(limit=100)
		notify = re.compile(r"Info", flags=re.IGNORECASE)
		count = 0
		if ConfigData().get_toggle(guild.id, "cleanup_messages", "DISABLED", "ENABLED") :
			return

		async for message in messages :

			if (message.author == user or user in message.mentions) and count < 10 :
				count += 1
				Queue().add(message.delete(), priority=0)
		channel = guild.get_channel_or_thread(lobbymod) if lobbymod else None
		# Same guard as above: approval_channel may be unset or deleted (AGEVERIFIER-EB).
		if channel is None :
			return
		messages = channel.history(limit=100)
		count = 0
		async for message in messages :
			if user in message.mentions and count < 5 :
				if message.author.bot :
					notify_match = notify.search(message.content)
					if notify_match is not None :
						pass
					else :
						count += 1
						Queue().add(message.delete(), priority=0)

	@staticmethod
	async def welcome(user: discord.Member, guild: discord.Guild) :

		# SEND_VERIFICATION_COMPLETED_MESSAGE switches the message on, and its destination
		# (classes.messagedestination) picks the channel, the member's DMs or both.
		if not ConfigData().get_toggle(guild.id, "send_verification_completed_message", "ENABLED", "ENABLED") :
			return
		template = stored_message(guild.id, "verification_completed_message")

		if sends_to_dm(guild.id, "verification_completed_message") :
			# The member may have DMs closed; that is not a config problem, so it is ignored.
			footer = dm_footer(guild)
			await send_dm(user, fit(render(template, member_context(user, guild, dm=True)),
			                        DISCORD_MESSAGE_LIMIT - len(footer)) + footer)

		if not sends_to_channel(guild.id, "verification_completed_message") :
			return
		welcome_message = fit(render(template, member_context(user, guild)))

		verification_completed_channel = ConfigData().get_channel_id(guild.id, "verification_completed_channel")
		# Unset (or stored as the string "None") means there is no channel to welcome in (AGEVERIFIER-GY).
		if verification_completed_channel is None :
			logging.info(f"{guild.name} ({guild.id}) has no verification_completed_channel, skipping the welcome message")
			return
		channel = guild.get_channel_or_thread(verification_completed_channel)


		if channel is None:
			try :
				channel = await guild.fetch_channel(verification_completed_channel)
			except discord.NotFound :
				logging.info(f"{guild.name} ({guild.id})'s verification_completed_channel no longer exists")
				return
			except discord.Forbidden :
				# No channel object to name, so point staff at the setting instead.
				await PermissionNotice.notify(guild, missing=["view_channel"],
				                              purpose="see the welcome channel set as verification_completed_channel")
				return

		# if verification_completed_channel != server_join_channel:
		# 	logging.info("Checking if user is in recent memory history")
		# 	async for cmessage in channel.history(limit=20) :
		# 		if cmessage.author.bot and user in cmessage.mentions :
		# 			return

		try :
			await send_message(channel, welcome_message)
		except NoPermissionException :
			# Runs from the queue under the member's name, which the queue can't turn into a notice itself.
			await PermissionNotice.notify(guild, channel=channel, purpose="welcome newly verified members")

	@staticmethod
	async def age_log(userid, dob, interaction, operation="added", log=True, reason="") :
		channel_id = ConfigData().get_channel_id(interaction.guild.id, "age_log")
		age_log = interaction.guild.get_channel_or_thread(channel_id) if channel_id else None
		dob_field = ""
		if check_whitelist(interaction.guild.id) :
			dob_field = f"DOB: {dob}\n"
		# Links a user to a server and its staff, so staff-only AUDIT, never the public #status.
		Queue().add(notify_audit(interaction.client,
		                         f"{userid}'s dob {operation} in {interaction.guild.name} by {interaction.user.name}. {f'Reason: {reason}' if reason else ''}"), 0)
		no_log = ""
		if age_log is None :
			# Never another channel instead: that one may be public.
			no_log = "\n-# This was not logged: the age log channel isn't set or no longer exists. Set one with `/config channels`."
		else :
			message = await send_message(age_log, f"USER {operation.upper()}\n"
			                                    f"{dob_field}"
			                                    f"UID: {userid}\n"
			                                    f"Entry updated by: {interaction.user.name}")
			LoggedMessageTransactions().track(message, userid, LoggedMessageType.AGE_LOG)
		# Sent directly rather than queued so the message can be tracked: it repeats the date of birth.
		try :
			echo = await send_message(interaction.channel, f"{operation} <@{userid}>({userid}) date of birth with dob: {dob}{no_log}")
			LoggedMessageTransactions().track(echo, userid, LoggedMessageType.AGE_LOG)
		except (discord.HTTPException, NoPermissionException) as e :
			logging.info(f"Could not post the age log confirmation in {interaction.guild.id}: {e}")



