"""
Premium sync between the dashboard and the bot.

The dashboard pushes premium dates to PUT /premium/update, and the bot pulls them hourly from the
dashboard's /api/server/create reply. Both paths go through ServerTransactions.set_premium_bulk and
refresh AccessControl's cache straight away.
"""
import asyncio
import unittest
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from api import premium as premium_api
from classes.access import AccessControl, apply_premium_dates
from classes.dashboard.Servers import Servers
from databases.Generators.guildgenerator import guildgenerator
from databases.current import clear_bot_database, create_bot_database
from databases.transactions.ServerTransactions import ServerTransactions, as_utc


def future(days: int = 30) -> datetime :
	return (datetime.now(tz=UTC) + timedelta(days=days)).replace(microsecond=0)


def past(days: int = 1) -> datetime :
	return (datetime.now(tz=UTC) - timedelta(days=days)).replace(microsecond=0)


class TestPremiumSync(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		self.guild = guildgenerator().create().guild
		AccessControl().add_premium_guilds_to_list()

	def tearDown(self) :
		clear_bot_database()
		AccessControl().add_premium_guilds_to_list()

	def test_bulk_write_reports_only_changed_guilds(self) :
		expiry = future()
		self.assertEqual(ServerTransactions().set_premium_bulk({self.guild : expiry}), [self.guild])
		self.assertEqual(as_utc(ServerTransactions().get(self.guild).premium), expiry)
		# The hourly sync sends the same date again; nothing should be written.
		self.assertEqual(ServerTransactions().set_premium_bulk({self.guild : expiry}), [])

	def test_same_moment_in_another_timezone_is_not_a_change(self) :
		expiry = future()
		ServerTransactions().set_premium_bulk({self.guild : expiry})
		same_moment = expiry.astimezone(timezone(timedelta(hours=5)))
		self.assertEqual(ServerTransactions().set_premium_bulk({self.guild : same_moment}), [])

	def test_unknown_guilds_are_skipped(self) :
		self.assertEqual(ServerTransactions().set_premium_bulk({1234 : future()}), [])

	def test_premium_applies_without_waiting_for_a_reload(self) :
		self.assertFalse(AccessControl().is_premium(self.guild))
		asyncio.run(apply_premium_dates({self.guild : future()}))
		self.assertTrue(AccessControl().is_premium(self.guild))
		self.assertIn(self.guild, AccessControl().premium_guilds)

	def test_a_past_date_ends_premium(self) :
		# How the dashboard revokes premium after a refund or an immediate cancellation.
		asyncio.run(apply_premium_dates({self.guild : future()}))
		asyncio.run(apply_premium_dates({self.guild : past()}))
		self.assertFalse(AccessControl().is_premium(self.guild))
		self.assertNotIn(self.guild, AccessControl().premium_guilds)

	def test_premium_ends_at_expiry_even_before_the_next_reload(self) :
		access = AccessControl()
		access._premium_until = {self.guild : datetime.now(tz=UTC) + timedelta(milliseconds=1)}
		later = datetime.now(tz=UTC) + timedelta(seconds=1)
		with patch("classes.access.datetime") as mocked :
			mocked.now.return_value = later
			self.assertFalse(access.is_premium(self.guild))
			self.assertEqual(access.premium_guilds, [])

	def test_push_endpoint_stores_dates_and_applies_them(self) :
		data = [premium_api.ServerUpdate(serverId=self.guild, premium=future())]
		with patch.object(premium_api.Auth, "verify", AsyncMock(return_value=True)) :
			result = asyncio.run(premium_api.update_premium(MagicMock(), data))
		self.assertEqual(result["changed"], 1)
		self.assertTrue(AccessControl().is_premium(self.guild))

	def test_hourly_pull_parses_the_dashboard_dates(self) :
		expiry = future()
		# Laravel serializes datetimes like this: microseconds and a Z suffix.
		reply = [
			{"id" : self.guild, "premium" : expiry.strftime("%Y-%m-%dT%H:%M:%S.000000Z")},
			{"id" : 0, "premium" : expiry.isoformat()},
			{"id" : 42, "premium" : "not a date"},
		]
		response = MagicMock(status=200)
		response.json = AsyncMock(return_value=reply)
		session = MagicMock()
		session.post.return_value.__aenter__ = AsyncMock(return_value=response)
		session.post.return_value.__aexit__ = AsyncMock(return_value=False)
		client = MagicMock()
		client.__aenter__ = AsyncMock(return_value=session)
		client.__aexit__ = AsyncMock(return_value=False)

		with patch("classes.dashboard.Servers.aiohttp.ClientSession", return_value=client) :
			asyncio.run(Servers().update_servers([ServerTransactions().get(self.guild)]))

		self.assertEqual(as_utc(ServerTransactions().get(self.guild).premium), expiry)
		self.assertTrue(AccessControl().is_premium(self.guild))


class TestAsUtc(unittest.TestCase) :

	def test_converts_instead_of_relabelling(self) :
		value = datetime(2030, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=1)))
		self.assertEqual(as_utc(value), datetime(2030, 1, 1, 11, 0, tzinfo=UTC))

	def test_naive_is_taken_as_utc(self) :
		self.assertEqual(as_utc(datetime(2030, 1, 1, 12, 0)), datetime(2030, 1, 1, 12, 0, tzinfo=UTC))


if __name__ == "__main__" :
	unittest.main()
