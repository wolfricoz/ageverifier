"""Retention promises from the privacy policy: IP and device hashes after 30 days, lobby-log links after a year."""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone

import discord
from sqlalchemy import update

from classes.support.RetentionPolicy import delete_old_lobby_logs, enforce_data_retention_policy
from databases.Generators.guildgenerator import guildgenerator
from databases.Generators.uidgenerator import uidgenerator
from databases.current import JoinHistory, LoggedMessage, Users, clear_bot_database, create_bot_database
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.enums.loggedmessagetype import LoggedMessageType
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from databases.transactions.HistoryTransactions import JoinHistoryTransactions
from databases.transactions.LoggedMessageTransactions import LoggedMessageTransactions
from databases.transactions.UserTransactions import UserTransactions


def _set(model, where, **values) :
	with DatabaseTransactions().createsession() as session :
		session.execute(update(model).where(where).values(**values))
		session.commit()


class TestIpHashRetention(unittest.TestCase) :
	"""The sweep existed but was never scheduled; the daily policy must now run it."""

	def setUp(self) :
		create_bot_database()
		self.old = uidgenerator().create()
		self.fresh = uidgenerator().create()
		for uid in (self.old, self.fresh) :
			UserTransactions().add_user_empty(uid)
			UserTransactions().update_user(uid, ip_address="203.0.113.7", device_fingerprint="a" * 64)
		long_ago = datetime.now(tz=timezone.utc) - timedelta(days=31)
		_set(Users, Users.uid == self.old, ip_recorded_at=long_ago, fingerprint_recorded_at=long_ago)

	def tearDown(self) :
		clear_bot_database()

	def test_daily_policy_clears_hashes_older_than_30_days(self) :
		enforce_data_retention_policy()
		old = UserTransactions().get_user(self.old)
		self.assertIsNone(old.ip_hash)
		self.assertIsNone(old.ip_prefix_24)
		self.assertIsNone(old.ip_prefix_16)
		self.assertIsNone(old.device_fingerprint)
		self.assertIsNone(old.ip_recorded_at)

	def test_daily_policy_keeps_recent_hashes(self) :
		enforce_data_retention_policy()
		fresh = UserTransactions().get_user(self.fresh)
		self.assertIsNotNone(fresh.ip_hash)
		self.assertIsNotNone(fresh.device_fingerprint)


class FakeMessage :
	def __init__(self, deleted: list, message_id: int, exists: bool) :
		self.deleted, self.id, self.exists = deleted, message_id, exists

	async def delete(self) :
		if not self.exists :
			raise discord.NotFound(type("R", (), {"status" : 404, "reason" : "Not Found"})(), "Unknown Message")
		self.deleted.append(self.id)


class FakeChannel :
	def __init__(self, deleted: list, existing: set) :
		self.deleted, self.existing = deleted, existing

	def get_partial_message(self, message_id) :
		return FakeMessage(self.deleted, message_id, message_id in self.existing)


class FakeGuild :
	def __init__(self, guild_id, channel) :
		self.id, self.channel = guild_id, channel

	def get_channel_or_thread(self, channel_id) :
		return self.channel


class FakeBot :
	def __init__(self, guilds: dict) :
		self.guilds = guilds

	def get_guild(self, guild_id) :
		return self.guilds.get(guild_id)


class TestLobbyLogRetention(unittest.TestCase) :
	"""After a year the lobby-log message goes and the join history row stops pointing at it."""

	def setUp(self) :
		create_bot_database()
		self.guild_id = guildgenerator().create().guild
		self.uid = uidgenerator().create()
		UserTransactions().add_user_empty(self.uid)
		history = JoinHistoryTransactions()
		self.old = history.add(self.uid, self.guild_id, status=JoinHistoryStatus.SUCCESS, message_id=111)
		other = uidgenerator().create()
		UserTransactions().add_user_empty(other)
		self.recent = history.add(other, self.guild_id, status=JoinHistoryStatus.SUCCESS, message_id=222)
		_set(JoinHistory, JoinHistory.id == self.old.id, created_date=datetime.now() - timedelta(days=400))

	def tearDown(self) :
		clear_bot_database()

	def message_id(self, row_id) :
		with DatabaseTransactions().createsession() as session :
			return session.get(JoinHistory, row_id).message_id

	def test_only_rows_past_the_period_are_returned(self) :
		rows = JoinHistoryTransactions().get_expired_log_links(365, 100)
		self.assertEqual([row.id for row in rows], [self.old.id])

	def test_deletes_the_message_and_clears_the_link(self) :
		# Lobby logs are tracked when posted; the tracked row says which channel to delete from.
		with DatabaseTransactions().createsession() as session :
			session.add(LoggedMessage(uid=self.uid, guild=self.guild_id, channel=999, message=111,
			                          type=LoggedMessageType.LOBBY_LOG))
			session.commit()
		deleted = []
		bot = FakeBot({self.guild_id : FakeGuild(self.guild_id, FakeChannel(deleted, {111}))})
		cleared = asyncio.run(delete_old_lobby_logs(bot))
		self.assertEqual(cleared, 1)
		self.assertEqual(deleted, [111])
		self.assertIsNone(self.message_id(self.old.id))
		self.assertEqual(self.message_id(self.recent.id), 222)
		self.assertIsNone(LoggedMessageTransactions().get_by_message(111))

	def test_clears_the_link_even_when_the_server_is_gone(self) :
		cleared = asyncio.run(delete_old_lobby_logs(FakeBot({})))
		self.assertEqual(cleared, 1)
		self.assertIsNone(self.message_id(self.old.id))

	def test_clears_the_link_when_the_message_is_already_deleted(self) :
		deleted = []
		bot = FakeBot({self.guild_id : FakeGuild(self.guild_id, FakeChannel(deleted, set()))})
		asyncio.run(delete_old_lobby_logs(bot))
		self.assertEqual(deleted, [])
		self.assertIsNone(self.message_id(self.old.id))

	def test_respects_the_per_run_cap(self) :
		self.assertEqual(asyncio.run(delete_old_lobby_logs(FakeBot({}), limit=0)), 0)
		self.assertEqual(self.message_id(self.old.id), 111)


if __name__ == "__main__" :
	unittest.main()
