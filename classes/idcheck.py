import datetime
import logging
from abc import ABC, abstractmethod

import discord
from discord_py_utilities.exceptions import NoChannelException, NoPermissionException
from discord_py_utilities.messages import send_message
from discord_py_utilities.permissions import check_missing_guild_permissions

from classes.gdpr import pending_removal_date
from classes.messagedestination import send_dm
from classes.permissions_notice import PermissionNotice
from classes.responses import send_response
from classes.verification.idlistnotice import notify_added_to_id_list
from classes.verification.inform import notify_agecheck
from databases.current import IdVerification
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.enums.loggedmessagetype import LoggedMessageType
from databases.transactions.AgeRoleTransactions import AgeRoleTransactions
from databases.transactions.ConfigData import ConfigData
from databases.transactions.HistoryTransactions import JoinHistoryTransactions
from databases.transactions.LoggedMessageTransactions import LoggedMessageTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions
from resources.data.IDVerificationMessage import create_message
from views.buttons.idsubmitbutton import IdSubmitButton


def owner_ping(guild: discord.Guild) -> str :
	"""The owner's mention when PING_OWNER_ON_FAILURE is on, else "". By id: the owner isn't always cached."""
	if guild.owner_id is None or not ConfigData().get_toggle(guild.id, "ping_owner_on_failure") :
		return ""
	return f"<@{guild.owner_id}>"


class IdCheck(ABC) :
	STAFF_UNREACHABLE_MESSAGE = ("AgeVerifier is missing permissions in this server, so your submission could not be sent to the staff. "
	                             "The staff have been told; please try again later.")



	@staticmethod
	@abstractmethod
	async def send_check(interaction: discord.Interaction, channel, message, age, dob, date_of_birth=None, years=None,
	                     id_check=False, verify_button=True, id_check_reason=None, server=None) :
		logging.debug(f"Sending ID check message for {interaction.user.id}")
		messages = {
			"underage"          : {
				"user-message"    : f"Unfortunately, you are too young to join our server. If you are 17, you may wait in the lobby until you are old enough to join.",
				"channel-message" : f"[ID CHECK: underage] User {interaction.user.mention}\'s gave an age below 18 and was added to the ID list in {server}",
			},
			"mismatch"          : {
				"user-message"    : f"It seems that the age you've given does not match the date of birth you've provided. Please try again. As a reminder, you must use your CURRENT age.",
				"channel-message" : f"[INFO: Age Mismatch] [Info] User {interaction.user.mention}\'s age does not match. User gave {age} but dob indicates {years}. User may retry."
			},
			"age_too_high"      : {
				"user-message"    : (
					"The age you've entered seems unusually high. "
					"Please double-check your input and make sure you've entered your **current** age accurately."
				),
				"channel-message" : (
					f"[INFO: Age Too High] [Info] User {interaction.user.mention} entered an abnormally high age ({age}). "
					f"Date of birth indicates {years}. User may retry with correct information."
				)
			},
			"below_minimum_age" : {
				"user-message"    : (
					"You appear to be below the minimum age required to join this server. "
					"Unfortunately, you cannot proceed with verification at this time."
				),
				"channel-message" : (
					f"[INFO: Below Minimum Age] [Info] User {interaction.user.mention} appears to be below the server’s minimum age requirement. "
					f"User entered {age}, with date of birth indicating {years}. Verification process stopped."
				)
			},

			"no_match"          : {
				"user-message"    : f"It seems that the age you've given does not match the date of birth you've provided. A staff member will reach out to you shortly.",
				"channel-message" : f"[ID CHECK: Age Mismatch] User {interaction.user.mention}\'s age does not match, please reach out to the user. User gave {age} but dob indicates {years} in {server}"
			},
			"dob_mismatch"      : {
				"user-message"    : f"It seems that the date of birth you've provided does not match a previously given date of birth. A staff member will reach out to you shortly.",
				"channel-message" : f"[ID CHECK: Age Mismatch] User {interaction.user.mention}\'s date of birth does not match. Given: {dob} (mm/dd/yyyy) Recorded: {date_of_birth} (mm/dd/yyyy) in {server}"
			},
			"id_check"          : {
				"channel-message" : f"{interaction.user.mention} is on the ID list added by {server} with the reason:\n{id_check_reason}"
			}
		}
		view = None
		m_key = message
		message = messages.get(message, {
			"user-message"    : f"There was an issue with the age and date of birth you provided. Please try again.",
			"channel-message" : f"Could not fetch idcheck message with key: {m_key}"
		})
		if m_key in ['underage', 'mismatch', 'age_too_high', 'below_minimum_age'] :
			await send_response(interaction,
			                    message.get("user-message",
			                                "There was an issue with the age and date of birth you provided. Please try again."),
			                    ephemeral=True)
			if id_check :
				# Only "underage" gets here with id_check on; the other cases may simply retry. Before the staff
				# message, so a missing channel can't leave the member off the list.
				JoinHistoryTransactions().update(interaction.user.id, interaction.guild.id, JoinHistoryStatus.IDCHECK)
				await IdCheck.add_check(interaction.user, interaction.guild, message["channel-message"])
			lobbymod = interaction.guild.get_channel_or_thread(
				ConfigData().get_key_int_or_zero(interaction.guild.id, "approval_channel"))
			await IdCheck.post_debug(lobbymod, interaction.user, age, dob, message.get('channel-message', "Message not found."))
			await IdCheck.auto_kick(interaction.user, m_key, interaction.guild, channel)

			return
		if verify_button :
			from views.buttons.idverifybutton import IdVerifyButton
			view = IdVerifyButton()
		# create the embed
		embed = discord.Embed(title="ID Check Required",
		                      description=message.get('channel-message', 'No message set for this ID check.'))
		embed.add_field(name="Staff Notice",
		                value="Please contact the user to complete their ID check. They must submit a valid ID. Do not share or store the ID outside of authorized verification staff. Any abuse results in immediate blacklisting. If the issue may be a typo, you may allow a retry by removing them from the ID check list.", )
		embed.set_footer(text=f"{interaction.user.id}")
		IdCheck.add_pending_removal_notice(embed, interaction.user.id)
		if id_check and message.get("channel-message", None) :
			# Before the staff message, so a channel the bot can't post in doesn't keep the member off the list.
			JoinHistoryTransactions().update(interaction.user.id, interaction.guild.id, JoinHistoryStatus.IDCHECK)
			await IdCheck.add_check(interaction.user, interaction.guild,
			                        message.get("channel-message", f"No message set for {message}"))
		await notify_agecheck(interaction.client, interaction.guild, interaction.user, embed)
		try :
			id_check_message = await send_message(channel,
			                   f"{owner_ping(interaction.guild)} -# Lobby Debug] Age: {age} dob {dob} userid: {interaction.user.mention}",
			                   embed=embed,
			                   view=view)
			# Tracked for GDPR removal: the content carries the raw date of birth.
			LoggedMessageTransactions().track(id_check_message, interaction.user.id, LoggedMessageType.ID_CHECK)
			await send_response(interaction, interaction.user.mention + " " + message.get("user-message",
			                                                                              "Thank you for submitting your age and date of birth, a staff member will contact you soon because of a discrepancy.")
			                    ,
			                    ephemeral=True)
		except (discord.Forbidden, NoPermissionException, NoChannelException) :
			# send_message raises NoPermissionException, not Forbidden. The member can't fix this, so staff get the notice.
			await PermissionNotice.notify(interaction.guild, channel=channel, purpose="post ID check requests")
			await send_response(interaction, IdCheck.STAFF_UNREACHABLE_MESSAGE, ephemeral=True)

		await IdCheck.auto_kick(interaction.user, m_key, interaction.guild, channel)

	@staticmethod
	async def post_debug(lobbymod, user: discord.abc.User, age, dob, text: str) -> None :
		"""Tells staff about an attempt the member may retry. Never raises: the member has been answered already."""
		if lobbymod is None :
			logging.info(f"No approval channel to report the attempt of {user.id} in.")
			return
		try :
			debug_message = await lobbymod.send(f"Lobby Debug] Age: {age} dob {dob} userid: {user.mention}\n{text}")
		except discord.HTTPException as e :
			logging.info(f"Could not report the attempt of {user.id} in {lobbymod.guild.id}: {e}")
			await PermissionNotice.notify(lobbymod.guild, channel=lobbymod, purpose="post age verification notices")
			return
		# Tracked for GDPR removal: the content carries the raw date of birth.
		LoggedMessageTransactions().track(debug_message, user.id, LoggedMessageType.APPROVAL)

	@staticmethod
	@abstractmethod
	async def send_check_api(bot, user, guild, channel, message, age, dob, date_of_birth=None, years=None,
	                         id_check=False, verify_button=True, id_check_reason=None, server=None) :
		messages: dict = {
			"underage"          : {
				"user-message"    : f"Unfortunately, you are too young to join our server. If you are 17, you may wait in the lobby until you are old enough to join.",
				"channel-message" : f"[ID CHECK: underage] User {user.mention}\'s gave an age below 18 and was added to the ID list in {server}",
			},
			"mismatch"          : {
				"user-message"    : f"It seems that the age you've given does not match the date of birth you've provided. Please try again. As a reminder, you must use your CURRENT age.",
				"channel-message" : f"[INFO: Age Mismatch] [Info] User {user.mention}\'s age does not match. User gave {age} (mm/dd/yyyy) but dob indicates {years}. User may retry."
			},
			"age_too_high"      : {
				"user-message"    : (
					"The age you've entered seems unusually high. "
					"Please double-check your input and make sure you've entered your **current** age accurately."
				),
				"channel-message" : (
					f"[INFO: Age Too High] [Info] User {user.mention} entered an abnormally high age ({age}). "
					f"Date of birth indicates {years}. User may retry with correct information."
				)
			},
			"below_minimum_age" : {
				"user-message"    : (
					"You appear to be below the minimum age required to join this server. "
					"Unfortunately, you cannot proceed with verification at this time."
				),
				"channel-message" : (
					f"[INFO: Below Minimum Age] [Info] User {user.mention} appears to be below the server’s minimum age requirement. "
					f"User entered {age}, with date of birth indicating {years}. Verification process stopped."
				)
			},
			"no_match"          : {
				"user-message"    : f"It seems that the age you've given does not match the date of birth you've provided. A staff member will reach out to you shortly.",
				"channel-message" : f"[ID CHECK: Age Mismatch] User {user.mention}\'s age does not match, please reach out to the user. User gave {age} (mm/dd/yyyy) but dob indicates {years} in {server}"
			},
			"dob_mismatch"      : {
				"user-message"    : f"It seems that the date of birth you've provided does not match a previously given date of birth. A staff member will reach out to you shortly.",
				"channel-message" : f"[ID CHECK: Age Mismatch] User {user.mention}\'s date of birth does not match. Given: {dob} (mm/dd/yyyy) Recorded: {date_of_birth} (mm/dd/yyyy) in {server}"
			},
			"id_check"          : {
				"channel-message" : f"{user.mention} is on the ID list added by {server} with the reason:\n{id_check_reason}"
			}
		}
		m_key = message
		message = messages.get(message, message)
		view = None

		# For the discrepancy cases that previously used send_response, DM the user and log to lobby mod channel.
		if m_key in ['mismatch', 'age_too_high', 'below_minimum_age'] :
			# Closed DMs are the member's setting; staff still have to hear about the attempt.
			await send_dm(user, message.get("user-message",
			                                "There was an issue with the age and date of birth you provided. Please try again."))
			lobbymod = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, "approval_channel"))
			await IdCheck.post_debug(lobbymod, user, age, dob, message.get('channel-message'))
			await IdCheck.auto_kick(user, m_key, guild, channel)
			return

		if verify_button :
			from views.buttons.idverifybutton import IdVerifyButton
			view = IdVerifyButton()

		embed = discord.Embed(title="ID Check Required",
		                      description=message.get('channel-message', 'No message set for this ID check.'))
		embed.add_field(name="Staff Notice",
		                value="Please contact the user to complete their ID check. They must submit a valid ID. Do not share or store the ID outside of authorized verification staff. Any abuse results in immediate blacklisting. If the issue may be a typo, you may allow a retry by removing them from the ID check list.")
		embed.set_footer(text=f"{user.id}")
		IdCheck.add_pending_removal_notice(embed, user.id)
		if id_check and message.get("channel-message", None) :
			# Before the staff message, like send_check.
			JoinHistoryTransactions().update(user.id, guild.id, JoinHistoryStatus.IDCHECK)
			await IdCheck.add_check(user, guild, message.get("channel-message", f"No message set for {message}"))
		await notify_agecheck(bot, guild, user, embed)

		try :
			id_check_message = await send_message(channel,
			                   f"{owner_ping(guild)} -# Lobby Debug] Age: {age} dob {dob} userid: {user.mention}",
			                   embed=embed,
			                   view=view)
			# Tracked for GDPR removal: the content carries the raw date of birth.
			LoggedMessageTransactions().track(id_check_message, user.id, LoggedMessageType.ID_CHECK)
			await send_dm(user, user.mention + " " + message.get("user-message",
			                                                     "Thank you for submitting your age and date of birth, a staff member will contact you soon because of a discrepancy."))
		except (discord.Forbidden, NoPermissionException, NoChannelException) :
			await PermissionNotice.notify(guild, channel=channel, purpose="post ID check requests")
			# The member may have DMs closed; that is their setting, not a server problem.
			await send_dm(user, IdCheck.STAFF_UNREACHABLE_MESSAGE)

		await IdCheck.auto_kick(user, m_key, guild, channel)

	@staticmethod
	async def stop_below_minimum_age(interaction: discord.Interaction, dob: str, age: int) -> bool :
		"""Stops an ID verified member who is younger than this server's minimum age. True when they were stopped."""
		minimum_age = AgeRoleTransactions().get_minimum_age(interaction.guild.id)
		if not minimum_age or age >= minimum_age :
			return False
		channel = interaction.guild.get_channel_or_thread(
			ConfigData().get_key_int_or_zero(interaction.guild.id, "verification_failure_log"))
		await IdCheck.send_check(interaction, channel, "below_minimum_age", age, dob, years=age,
		                         server=interaction.guild.name)
		return True

	@staticmethod
	@abstractmethod
	async def add_check(user, guild, message) :
		reason = f"{datetime.datetime.now(datetime.timezone.utc).strftime('%m/%d/%Y')}: {message}"
		if VerificationTransactions().set_idcheck_to_true(user.id, reason, server=guild.name) :
			await notify_added_to_id_list(user, guild.name, reason)

	@staticmethod
	@abstractmethod
	def add_pending_removal_notice(embed: discord.Embed, user_id: int) -> discord.Embed :
		"""Flags a pending GDPR removal on a staff embed, if the user has one.

		Staff about to chase someone for an ID should know that person has asked to be erased,
		and that verifying them cancels that request.
		"""
		removal_date = pending_removal_date(user_id)
		if removal_date is None :
			return embed
		embed.add_field(
			name="⚠️ Pending Data Removal",
			value=f"This user has requested removal of their data under GDPR. It is scheduled to be "
			      f"permanently removed on or shortly after {removal_date}. Verifying them will cancel "
			      f"that request.",
			inline=False)
		return embed

	@staticmethod
	@abstractmethod
	async def remove_idmessage(user: discord.User | discord.Member, idcheck: IdVerification) :
		try :
			dm_channel = user.dm_channel or await user.create_dm()
			message_to_delete = await dm_channel.fetch_message(idcheck.idmessage)
			await message_to_delete.delete()
		except discord.NotFound :
			# Already gone (withdrawn, or deleted by hand): the record must still stop pointing at it.
			pass
		except Exception as e :
			logging.debug(f"Could not remove ID message for {user.id}: {e}")
			return
		VerificationTransactions().remove_idmessage(user.id)


	@staticmethod
	@abstractmethod
	async def auto_kick(member: discord.Member, discrepancy, guild: discord.Guild, channel) :
		"""Kicks the member when the toggle for this discrepancy is on.

		Neither message quotes the staff notice: for a date of birth mismatch that names the recorded date, which
		would tell whoever is using the account what to enter next time."""
		kick_message = None
		staff_message = None
		if discrepancy in ['underage', 'below_minimum_age'] :
			config_state = ConfigData().get_toggle(guild.id, "autokick_underaged_users")
			if not config_state :
				logging.info(f'{guild.name} Autokick disabled, skipping autokick.')
				return
			logging.info('Autokick enabled')
			minimum_age = AgeRoleTransactions().get_minimum_age(guild.id)

			kick_message = (
				f"You have been removed from the server because you do not meet the minimum age requirement. You may rejoin once you meet the minimum age required of {minimum_age or 18}."
			)
			staff_message = f"{member.name} doesn't meet the minimum age requirement and has been kicked."

		# Already being on the ID list isn't a discrepancy; those members are asked for their ID instead.
		elif discrepancy != 'id_check' and ConfigData().get_toggle(guild.id, "AUTOKICK_ON_DISCREPANCY"):
			kick_message = (
				"You've been removed from the server because the age and date of birth "
				"you provided during verification did not match. If you believe this was "
				"a genuine mistake, you're welcome to contact server staff to appeal."
			)
			staff_message = f"{member.name} had a discrepancy and has been automatically kicked!"

		# We only kick if a kick reason is set.
		if not kick_message:
			return
		# Checked before the DM, so the member isn't told they were removed when the kick can't happen.
		if missing := check_missing_guild_permissions(guild, ["kick_members"]) :
			await PermissionNotice.notify(guild, missing=missing, purpose="auto-kick members who fail age verification")
			return
		await send_dm(member, kick_message)
		try :
			await member.kick(reason=kick_message)
		except discord.Forbidden :
			# Has the permission, so the member's top role is at or above the bot's.
			await PermissionNotice.notify(guild, missing=["kick_members"],
			                              purpose=f"auto-kick {member.name}, whose highest role is above AgeVerifier's")
			return
		logging.info(f"[Autokick] Kicked {member}({member.id}) from {guild.name}({guild.id}) for discrepancy: {discrepancy}")
		if channel is None :
			return
		try :
			await channel.send(f"[Autokick] {staff_message}")
		except discord.HTTPException as e :
			logging.info(f"Could not report the autokick of {member.id} in {guild.id}: {e}")

	@staticmethod
	@abstractmethod
	async def send_id_log(guild: discord.Guild, user: discord.User | discord.Member, message: str, bot) :
		idlog = await ConfigData().get_channel(guild, "verification_failure_log")
		if not idlog:
			logging.warning("ID log channel not set.")
			return
		embed = discord.Embed(title="ID Check Required",
		                      description=message)
		embed.add_field(name="Staff Notice",
		                value="Please contact the user to complete their ID check. They must submit a valid ID. Do not share or store the ID outside of authorized verification staff. Any abuse results in immediate blacklisting. If the issue may be a typo, you may allow a retry by removing them from the ID check list.", )
		embed.set_footer(text=f"{user.id}")
		IdCheck.add_pending_removal_notice(embed, user.id)

		await notify_agecheck(bot, guild, user, embed)
		from views.buttons.idverifybutton import IdVerifyButton
		view = IdVerifyButton()

		id_log_message = await send_message(idlog,
		                   f"{f'{owner_ping(guild)}\n' if owner_ping(guild) else ''}"
		                   f"-# Custom idcheck for {user.mention}",
		                   embed=embed,
		                   view=view)
		LoggedMessageTransactions().track(id_log_message, user.id, LoggedMessageType.ID_CHECK)


	@staticmethod
	@abstractmethod
	async def send_id_check(interaction: discord.Interaction, user: discord.User | discord.Member, idcheck: IdVerification) -> bool :
		"""DMs the member the ID request and tells staff how that went. True when it was delivered."""
		try:
			embed = discord.Embed(title="ID Verification", description=create_message(interaction, min_age=AgeRoleTransactions().get_minimum_age(interaction.guild.id), member=user))
			embed.set_footer(text=f"{interaction.guild.id}")
			embed.add_field(name="ID Check", value=idcheck.reason or "No reason given", inline=False)
			await user.create_dm()
			await send_message(user, embed=embed, view=IdSubmitButton())
			await send_response(interaction, "Successfully sent ID verification request!", ephemeral=True)
			return True

		except (discord.Forbidden, discord.NotFound, NoPermissionException):
			await send_response(interaction, "Could not DM user.", ephemeral=True)
		except Exception as e :
			await send_response(interaction, f"Could not DM user due to an error: {e}", ephemeral=True)
		return False


