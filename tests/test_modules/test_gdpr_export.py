"""/gdpr data sends everything AgeVerifier stores about a member, and a completed removal erases their website account."""
import asyncio
import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

import classes.dashboard.Users as dashboard_users
from classes.gdpr_export import build_export
from databases.Generators.uidgenerator import uidgenerator
from databases.current import (AgeVerifications, JoinHistory, MemberNotes, Servers, Users, Warnings,
                               clear_bot_database, create_bot_database)
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from databases.transactions.DobAccessLogTransactions import DobAccessLogTransactions
from databases.transactions.UserTransactions import UserTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions
from modules.Tasks import Tasks

DOB = "01/31/2000"
GUILD = 987654321012345678


class TestGdprExport(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		self.uid = uidgenerator().create()
		UserTransactions().add_user_full(self.uid, DOB, "Test server")
		with DatabaseTransactions().createsession() as session :
			session.add(Servers(guild=GUILD, name="The Quiet Server", active=True))
			session.flush()
			session.add(JoinHistory(uid=self.uid, gid=GUILD, status=JoinHistoryStatus.SUCCESS))
			session.add(AgeVerifications(uid=self.uid, guild=GUILD, guild_name="The Quiet Server"))
			session.add(MemberNotes(uid=self.uid, guild=GUILD, author=1, text="Private staff remark"))
			session.add(Warnings(uid=self.uid, reason="Private warning text", type="WATCH"))
			user = session.get(Users, self.uid)
			user.ip_hash = "a" * 64
			user.ip_recorded_at = datetime.now(tz=timezone.utc)
			session.commit()
		VerificationTransactions().add_idcheck(self.uid, "Said they were 15", True, "Test server")
		DobAccessLogTransactions().record(self.uid, self.uid, "api /age/get")

	def tearDown(self) :
		clear_bot_database()

	def test_unknown_member_has_no_export(self) :
		self.assertIsNone(build_export(uidgenerator().create()))

	def test_export_covers_every_table(self) :
		export = build_export(self.uid)
		self.assertIn(f"Date of birth: {DOB}", export)
		self.assertIn("On the ID check list: Yes", export)
		self.assertIn("Reason given by staff: Said they were 15", export)
		self.assertIn(f"The Quiet Server ({GUILD}): SUCCESS", export)
		self.assertIn(f"IP address hash: {'a' * 64}", export)
		self.assertIn(f"api /age/get, shown to {self.uid}", export)
		self.assertIn("Moderation notes: 1", export)
		self.assertIn("watchlist entries: 1", export)

	def test_staff_written_text_is_counted_not_copied(self) :
		export = build_export(self.uid)
		self.assertNotIn("Private staff remark", export)
		self.assertNotIn("Private warning text", export)


class _Response :
	def __init__(self, status, body) :
		self.status, self._body = status, body

	async def json(self) :
		return self._body

	async def __aenter__(self) :
		return self

	async def __aexit__(self, *args) :
		return False


class _Session :
	def __init__(self, response, calls) :
		self.response, self.calls = response, calls

	def delete(self, url, **kwargs) :
		self.calls.append((url, kwargs))
		return self.response

	async def __aenter__(self) :
		return self

	async def __aexit__(self, *args) :
		return False


class TestEraseWebsiteAccount(unittest.TestCase) :

	def erase(self, response=None, error=None) :
		calls = []

		def session_factory(*args, **kwargs) :
			if error :
				raise error
			return _Session(response, calls)

		with mock.patch.dict(os.environ, {"DASHBOARD_URL" : "https://dash.example/", "DASHBOARD_KEY" : "key"}), \
				mock.patch.object(dashboard_users.aiohttp, "ClientSession", session_factory) :
			return asyncio.run(dashboard_users.erase_website_account(123)), calls

	def test_deletes_through_the_dashboard_api(self) :
		result, calls = self.erase(_Response(200, {"found" : True, "deleted" : True}))
		self.assertTrue(result)
		self.assertEqual(calls[0][0], "https://dash.example/api/users/123")
		self.assertEqual(calls[0][1]["headers"]["Authorization"], "Bearer key")

	def test_refusals_and_outages_never_raise(self) :
		self.assertIsNone(self.erase(_Response(403, {}))[0])
		self.assertIsNone(self.erase(error=OSError("down"))[0])

	def test_missing_settings_are_skipped(self) :
		with mock.patch.dict(os.environ, {"DASHBOARD_URL" : ""}) :
			self.assertIsNone(asyncio.run(dashboard_users.erase_website_account(123)))


class TestCompletedRemoval(unittest.TestCase) :

	def test_the_website_account_goes_with_each_purged_member(self) :
		tasks = SimpleNamespace(purge_record=mock.AsyncMock())
		with mock.patch("modules.Tasks.UserTransactions") as transactions, \
				mock.patch("modules.Tasks.erase_website_account", new=mock.AsyncMock()) as erase :
			transactions.return_value.get_all_soft_deleted.return_value = [11, 22]
			asyncio.run(Tasks.clean_deleted_users(tasks))
		self.assertEqual([call.args[0] for call in erase.await_args_list], [11, 22])


if __name__ == "__main__" :
	unittest.main()
