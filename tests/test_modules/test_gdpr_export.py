"""/gdpr data sends everything AgeVerifier stores about a member, and a completed removal erases their website account."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

import classes.dashboard.Users as dashboard_users
import classes.gdpr_export as gdpr_export
import modules.gdpr as gdpr_module
from classes.gdpr_export import build_export
from databases.Generators.uidgenerator import uidgenerator
from databases.current import (AgeVerifications, JoinHistory, MemberNotes, Servers, Staff, Users, Warnings,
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


IP_HASH = "b" * 64
DEVICE_HASH = "c" * 64
INVITE = "https://discord.gg/example"


class TestGdprDataIsComplete(unittest.TestCase) :
	"""The network, device and alt-match parts of /gdpr data, and the DM staying under Discord's limit."""

	def setUp(self) :
		create_bot_database()
		self.uid = uidgenerator().create()
		UserTransactions().add_user_full(self.uid, DOB, "Test server")

	def tearDown(self) :
		clear_bot_database()

	def set_hashes(self, uid, ip_hash=None, fingerprint=None, deleted=False) :
		with DatabaseTransactions().createsession() as session :
			user = session.get(Users, uid)
			user.ip_hash, user.device_fingerprint = ip_hash, fingerprint
			user.ip_recorded_at = datetime.now(tz=timezone.utc) if ip_hash else None
			user.fingerprint_recorded_at = datetime.now(tz=timezone.utc) if fingerprint else None
			if deleted :
				user.deleted_at = datetime.now()
			session.commit()

	def other_user(self, **hashes) -> int :
		uid = uidgenerator().create()
		UserTransactions().add_user_full(uid, DOB, "Other server")
		self.set_hashes(uid, **hashes)
		return uid

	def summary(self) -> str :
		return gdpr_export.build_summary(self.uid, f"<@{self.uid}>", INVITE)

	def test_without_ip_or_device_data(self) :
		summary, export = self.summary(), build_export(self.uid)
		self.assertIn("IP address: none stored", summary)
		self.assertIn("Device data: none stored", summary)
		self.assertIn("Accounts linked to yours by IP address or device: None", summary)
		self.assertIn("IP address hash: - (recorded -)", export)
		self.assertIn("Browser fingerprint hash: - (recorded -)", export)
		self.assertIn("as yours: None", export)

	def test_with_ip_and_device_data(self) :
		self.set_hashes(self.uid, ip_hash=IP_HASH, fingerprint=DEVICE_HASH)
		summary, export = self.summary(), build_export(self.uid)
		self.assertIn("IP address: stored only as a one-way hash, the address itself is not kept", summary)
		self.assertIn("Device data: a one-way hash of your browser fingerprint, used to spot alternate accounts", summary)
		self.assertIn(f"IP address hash: {IP_HASH}", export)
		self.assertIn(f"Browser fingerprint hash: {DEVICE_HASH}", export)
		self.assertIn("the originals are not kept", export)

	def test_alt_matches_are_counted_without_naming_the_other_accounts(self) :
		self.set_hashes(self.uid, ip_hash=IP_HASH, fingerprint=DEVICE_HASH)
		others = [
			self.other_user(ip_hash=IP_HASH),
			self.other_user(fingerprint=DEVICE_HASH),
			self.other_user(ip_hash=IP_HASH, fingerprint=DEVICE_HASH),
			# Not matches: pending removal (hidden from staff too), and an unrelated account.
			self.other_user(ip_hash=IP_HASH, deleted=True),
			self.other_user(ip_hash="d" * 64, fingerprint="e" * 64),
		]
		expected = "3 other accounts (by IP address only: 1, by device only: 1, by both: 1)"
		summary, export = self.summary(), build_export(self.uid)
		self.assertIn(expected, summary)
		self.assertIn(expected, export)
		self.assertIn("no account names are shared", summary)
		for other in others :
			self.assertNotIn(str(other), summary)
			self.assertNotIn(str(other), export)

	def test_blacklist_staff_role_and_owned_servers(self) :
		with DatabaseTransactions().createsession() as session :
			session.add(Servers(guild=GUILD, name="Owned Server", active=True, owner="owner-name", owner_id=self.uid))
			session.add(Staff(uid=self.uid, role="dev"))
			session.commit()
		with tempfile.TemporaryDirectory() as folder :
			path = os.path.join(folder, "config.json")
			with open(path, "w") as file :
				json.dump({"user_blacklist" : [self.uid]}, file)
			with mock.patch.object(gdpr_export, "config_path", path) :
				export = build_export(self.uid)
			with mock.patch.object(gdpr_export, "config_path", os.path.join(folder, "missing.json")) :
				unreadable = build_export(self.uid)
		self.assertIn("On AgeVerifier's user blacklist: Yes", export)
		self.assertIn("On AgeVerifier's user blacklist: Unknown", unreadable)
		self.assertIn("AgeVerifier staff role: dev", export)
		self.assertIn(f"Owned Server ({GUILD}), owner name on record: owner-name", export)

	def add_verifications(self, count: int) -> list[str] :
		names = [f"A server with a fairly long name, number {n:03}" for n in range(count)]
		with DatabaseTransactions().createsession() as session :
			for n, name in enumerate(names) :
				session.add(AgeVerifications(uid=self.uid, guild=GUILD + n, guild_name=name))
			session.commit()
		return names

	def test_long_output_stays_under_the_dm_limit_and_the_file_has_it_all(self) :
		names = self.add_verifications(80)
		self.set_hashes(self.uid, ip_hash=IP_HASH, fingerprint=DEVICE_HASH)
		self.other_user(ip_hash=IP_HASH, fingerprint=DEVICE_HASH)
		summary, export = self.summary(), build_export(self.uid)
		self.assertLessEqual(len(summary), gdpr_export.DISCORD_MESSAGE_LIMIT)
		self.assertIn("and more (80 in total)", summary)
		for name in names :
			self.assertIn(name, export)
		self.assertGreater(len(export), gdpr_export.DISCORD_MESSAGE_LIMIT)

	def test_server_list_is_dropped_when_the_dm_would_still_be_too_long(self) :
		self.add_verifications(80)
		with mock.patch.object(gdpr_export, "VERIFIED_IN_LIMIT", 100_000) :
			summary = self.summary()
		self.assertLessEqual(len(summary), gdpr_export.DISCORD_MESSAGE_LIMIT)
		self.assertIn("Verified in: 80 servers, listed in the attached file", summary)

	def test_command_dms_the_summary_with_the_full_file(self) :
		self.add_verifications(80)
		self.set_hashes(self.uid, ip_hash=IP_HASH)
		other = self.other_user(ip_hash=IP_HASH)
		interaction = mock.MagicMock()
		interaction.user.id, interaction.user.mention = self.uid, f"<@{self.uid}>"
		interaction.user.send = mock.AsyncMock()
		interaction.response.defer = mock.AsyncMock()
		cog = mock.MagicMock()
		cog.bot.get_guild.return_value = None
		with mock.patch("modules.gdpr.send_response", new=mock.AsyncMock()) :
			asyncio.run(gdpr_module.gdpr.data.callback(cog, interaction))
		interaction.user.send.assert_awaited_once()
		content = interaction.user.send.await_args.args[0]
		attachment = interaction.user.send.await_args.kwargs["file"]
		self.assertLessEqual(len(content), gdpr_export.DISCORD_MESSAGE_LIMIT)
		self.assertIn("1 other account (by IP address only: 1", content)
		self.assertEqual(attachment.filename, f"ageverifier-data-{self.uid}.txt")
		text = attachment.fp.read().decode()
		self.assertIn("== Accounts linked to yours ==", text)
		self.assertNotIn(str(other), content + text)

	def test_command_with_no_data(self) :
		interaction = mock.MagicMock()
		interaction.user.id = uidgenerator().create()
		interaction.user.send = mock.AsyncMock()
		interaction.response.defer = mock.AsyncMock()
		cog = mock.MagicMock()
		cog.bot.get_guild.return_value = None
		with mock.patch("modules.gdpr.send_response", new=mock.AsyncMock()) as answer :
			asyncio.run(gdpr_module.gdpr.data.callback(cog, interaction))
		self.assertIn("No data found for you.", answer.await_args.args[1])
		self.assertTrue(answer.await_args.kwargs["ephemeral"])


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
