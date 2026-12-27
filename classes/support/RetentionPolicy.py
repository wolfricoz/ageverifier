import logging

import discord

from databases.transactions.ButtonTransactions import LobbyDataTransactions
from databases.transactions.ConfigData import ConfigData
from databases.transactions.DobAccessLogTransactions import DobAccessLogTransactions
from databases.transactions.HistoryTransactions import JoinHistoryTransactions
from databases.transactions.LoggedMessageTransactions import LoggedMessageTransactions
from databases.transactions.PremiumOfferTransactions import PremiumOfferTransactions
from databases.transactions.UserTransactions import UserTransactions
from databases.transactions.WebsiteDataTransactions import WebsiteDataTransactions
from resources.data.config_variables import OFFER_RETENTION_DAYS
from resources.data.config_variables import DOB_ACCESS_LOG_RETENTION_DAYS, LOBBY_LOG_DELETES_PER_RUN, \
	LOBBY_LOG_RETENTION_DAYS

# The channels a lobby-log message can sit in; used for messages from before logged_messages existed.
LOBBY_LOG_CHANNEL_KEYS = ("age_log", "reverify_age_log")


def enforce_data_retention_policy() :
	UserTransactions().add_user_empty(1)
	user = UserTransactions().get_user(1)
	logging.info("loaded anonimous user")
	# We anonymize the join history transactions to keep our statistics without linking it to users
	result = JoinHistoryTransactions().anonymize_data(user.uid)
	logging.info(f"Anonymized {result.rowcount} Join History Transactions")
	# We don't make statistics of this table, so we clean it up for space.
	result = WebsiteDataTransactions().clean_table()
	logging.info(f"Deleted {result.rowcount} Website Data Transactions")
	# We don't make statistics of this table, so we clean it up for space. This one grows fast otherwise.
	result = LobbyDataTransactions().clean_table()
	logging.info(f"Deleted {result.rowcount} Lobby Data Transactions")
	logging.info(f"Deleted {PremiumOfferTransactions().clean_table(OFFER_RETENTION_DAYS)} old premium offers")
	# The privacy policy promises IP and device hashes go 30 days after they were last seen. This sweep
	# existed since the hashes were introduced but was never scheduled, so they lived as long as the row.
	UserTransactions().clear_expired_ips()
	pruned = DobAccessLogTransactions().prune(DOB_ACCESS_LOG_RETENTION_DAYS)
	logging.info(f"Deleted {pruned} date of birth access records")


async def delete_old_lobby_logs(bot: discord.Client, days: int = LOBBY_LOG_RETENTION_DAYS,
                                limit: int = LOBBY_LOG_DELETES_PER_RUN) -> int :
	"""Deletes lobby-log messages older than `days` and clears their link in join_history.

	Returns how many join history rows were cleared. The link is cleared whether or not the message
	could be deleted: a message that is already gone, or that the bot can no longer reach (left the
	server, lost access), is the server's own record from then on, and the row must stop pointing at it.
	"""
	rows = JoinHistoryTransactions().get_expired_log_links(days, limit)
	deleted = 0
	for row in rows :
		if await _delete_lobby_log(bot, row.gid, row.message_id) :
			deleted += 1
		LoggedMessageTransactions().delete_message(row.message_id)
	cleared = JoinHistoryTransactions().clear_message_ids([row.id for row in rows])
	logging.info(f"Lobby logs past {days} days: deleted {deleted} message(s), cleared {cleared} join history link(s).")
	return cleared


async def _delete_lobby_log(bot: discord.Client, guild_id: int, message_id: int) -> bool :
	"""Deletes one lobby-log message; True if it was deleted, False if it could not be reached."""
	guild = bot.get_guild(guild_id)
	if guild is None :
		return False
	tracked = LoggedMessageTransactions().get_by_message(message_id)
	if tracked is not None :
		channel_ids = [tracked.channel]
	else :
		channel_ids = [ConfigData().get_key_int_or_zero(guild.id, key) for key in LOBBY_LOG_CHANNEL_KEYS]
	for channel_id in channel_ids :
		channel = guild.get_channel_or_thread(channel_id) if channel_id else None
		if channel is None :
			continue
		try :
			await channel.get_partial_message(message_id).delete()
			return True
		except discord.NotFound :
			# Not in this channel, or already deleted; try the next candidate.
			continue
		except discord.HTTPException as e :
			logging.info(f"Could not delete lobby log {message_id} in {guild.id}: {e}")
			return False
	return False
