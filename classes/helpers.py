import logging
from datetime import datetime

import discord
from discord_py_utilities.messages import send_message
from discord_py_utilities.permissions import check_missing_channel_permissions, find_first_accessible_text_channel

from classes.messagedestination import get_destination, lobby_link, send_dm
from classes.permissions_notice import PermissionNotice
from classes.templating import dm_footer, fit, member_context, render, stored_message
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.transactions.ConfigData import ConfigData
from databases.transactions.HistoryTransactions import JoinHistoryTransactions
from databases.transactions.UserTransactions import UserTransactions
from resources.data.config_variables import DISCORD_MESSAGE_LIMIT, MessageDestination
from views.buttons.verifybutton import GDPR_DISCLOSURE, VerifyButton


async def has_onboarding(guild: discord.Guild) -> bool :
	# return 'GUILD_ONBOARDING' in guild.features
	return False


async def welcome_user(member) :
	if member.bot is True :
		# A bot can't verify: it gets the join roles, but no verify message and no place in the join statistics.
		await add_join_roles(member)
		return
	logging.info("Welcoming user " + str(member.id) + " to " + str(member.guild.id))
	JoinHistoryTransactions().add(member.id, member.guild.id, JoinHistoryStatus.NEW)
	warning = ""
	lobby = ConfigData().get_key_int_or_zero(member.guild.id, "server_join_channel")
	channel = member.guild.get_channel_or_thread(lobby)
	lobby_channel = channel
	if channel is None:
		warning = "WARNING: Lobby channel not set, please configure your lobby with `/config channels`"
		channel = find_first_accessible_text_channel(member.guild)
	await add_join_roles(member)
	if not ConfigData().get_toggle(member.guild.id, "send_join_message", default="ENABLED") :
		return
	template = stored_message(member.guild.id, "server_join_message")
	destination = get_destination(member.guild.id, "server_join_message")
	if destination != MessageDestination.CHANNEL :
		footer = dm_footer(member.guild)
		if lobby_channel is not None :
			footer += "\n-# Verification starts in the lobby: use the button below to go there."
		dm_text = fit(render(template, member_context(member, member.guild, dm=True)),
		              DISCORD_MESSAGE_LIMIT - len(footer)) + footer
		delivered = await send_dm(member, dm_text, view=lobby_link(lobby_channel))
		if delivered and destination == MessageDestination.DM :
			return
		if not delivered :
			# Closed DMs: post in the lobby as usual, or the member never sees how to verify.
			logging.info(f"Could not DM the join message to {member.id} in {member.guild.id}, posting it in the lobby")
	if channel is None :
		channel = find_first_accessible_text_channel(member.guild)
		if channel is None :
			logging.info("Lobby channel not found, and no accessible text channel found to send welcome message.")
			return
		warning = f"Lobby channel not found, sending to {channel.mention} instead."

	missing = check_missing_channel_permissions(channel, ["view_channel", "send_messages", "embed_links"])
	if missing :
		# Without these the lobby has no verify button, so nobody can start verification.
		await PermissionNotice.notify(member.guild, channel=channel, missing=missing,
		                              purpose="post the welcome message and verify button in the lobby")
		return
	# The verify button would repeat on every part of a split message, so the text is trimmed to fit one.
	suffix = f"\n{warning}\n{GDPR_DISCLOSURE}"
	text = fit(render(template, member_context(member, member.guild)), DISCORD_MESSAGE_LIMIT - len(suffix)) + suffix
	await send_message(channel, text, view=VerifyButton(member.guild.id), error_mode="ignore")


async def add_join_roles(member) -> bool:
	try :
		roles = [member.guild.get_role(int(role)) for role in
		         ConfigData().get_key_or_none(member.guild.id, "server_join_role") or []]
		# A role deleted in Discord is None, and one None in the list would stop all the others.
		roles = [role for role in roles if role is not None]
		if not roles :
			return False
		await member.add_roles(*roles)
		return True
	except discord.Forbidden :
		# Manage Roles is off, or a join role sits above AgeVerifier's; the notice's hierarchy step covers the second.
		await PermissionNotice.notify(member.guild, missing=["manage_roles"],
		                              purpose="give new members the roles set as server_join_role")
		return False
	except Exception as e :
		logging.warning(f"Could not give {member.id} the join roles in {member.guild.id}: {e}")
		return False


def find_used_invites(before: list[discord.Invite] | None, after: list[discord.Invite]) -> list[discord.Invite] :
	"""The invites that gained a use between the two lists; more than one when members joined at the same time.
	Empty when that can't be told, such as when the earlier list isn't known."""
	if before is None :
		return []
	uses = {invite.code : invite.uses or 0 for invite in before if invite is not None}
	used = [invite for invite in after if (invite.uses or 0) > uses.get(invite.code, 0)]
	if used :
		return used
	# Discord deletes an invite on its last use, so that one is only in the earlier list.
	current = {invite.code for invite in after}
	spent = [invite for invite in before if invite is not None and invite.code not in current
	         and invite.max_uses and (invite.uses or 0) + 1 >= invite.max_uses]
	return spent if len(spent) == 1 else []


async def create_embed(title, fields) :
	embed = discord.Embed(title=title)
	for key, value in fields.items() :
		embed.add_field(name=key, value=value, inline=False)
	return embed


async def invite_info(bot, member: discord.Member) :
	infochannel = ConfigData().get_channel_id(member.guild.id, 'invite_log')
	if infochannel is None :
		logging.info(f"{member.guild.name} doesn't have invite info setup")
		return
	used_invites = []
	try :
		invites_after_join = await member.guild.invites()
		used_invites = find_used_invites(bot.invites.get(member.guild.id), invites_after_join)
		bot.invites[member.guild.id] = invites_after_join
	except discord.Forbidden :
		await PermissionNotice.notify(member.guild, missing=["manage_guild"],
		                              purpose="read invite data for invite logging")
		return
	except discord.HTTPException as e :
		# Rate limited, say: the join is still worth logging without its invite.
		logging.info(f"Could not fetch invites for {member.guild.name}: {e}")
	userdata = UserTransactions().get_user(member.id)
	fields = {
		"user id"            : member.id,
		"Invite Code"        : "No invite found",
		"Code created by"    : "No invite found",
		"Account created at" : member.created_at.strftime("%m/%d/%Y"),
		"Member joined at"   : datetime.now().strftime("%m/%d/%Y"),
		"account flags"      : ", ".join([flag[0] for flag in member.public_flags if flag[1] is True]),
		"in database?"       : "Yes" if userdata else "No"
	}
	if used_invites :
		fields["Invite Code"] = " or ".join(invite.code for invite in used_invites)[:1024]
		fields["Code created by"] = " or ".join(
			invite.inviter.name if invite.inviter else "unknown" for invite in used_invites)[:1024]
	embed = await create_embed(
		title=f"{member.name} joined {member.guild.name}",
		fields=fields
	)
	try :
		embed.set_image(url=member.avatar.url)
	except :
		pass
	channel = bot.get_channel(infochannel)
	if channel is None :
		logging.info(f"{member.guild.name}'s invite_log channel {infochannel} no longer exists")
		return
	await send_message(channel, embed=embed, error_mode="ignore")


async def fetch_member(guild: discord.Guild, user_id:int) -> discord.Member | None:
	member = guild.get_member(user_id)
	if member is None :
		try :
			member = await guild.fetch_member(user_id)
		except Exception as e :
			logging.error(e, exc_info=True)
			return None
	return member