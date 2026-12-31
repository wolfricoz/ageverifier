"""Invite cleanup: use tracking, which invites count as unused, and the deletes and tasks around it."""
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import discord

from classes import invitecleanup
from classes.invitecleanup import NEVER_USED, NO_RECENT_USES, describe_all, select_unused
from databases.Generators.guildgenerator import guildgenerator
from databases.Generators.uidgenerator import uidgenerator
from databases.current import clear_bot_database, create_bot_database
from databases.transactions.ConfigData import ConfigData
from databases.transactions.InviteUsageTransactions import InviteUsageTransactions
from databases.transactions.ServerTransactions import ServerTransactions
from modules import Tasks as tasks_module

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
BOT_ID = 1
STAFF_ROLE = 50


def http_error(cls, status, message) :
	response = mock.MagicMock(status=status, reason=message)
	return cls(response, message)


def make_invite(code, uses=0, age_days=60, inviter_id=100, channel_id=10) :
	invite = mock.MagicMock(spec=discord.Invite)
	invite.code = code
	invite.uses = uses
	invite.created_at = NOW - timedelta(days=age_days)
	invite.inviter = SimpleNamespace(id=inviter_id, name=f"user{inviter_id}") if inviter_id else None
	invite.channel = SimpleNamespace(id=channel_id)
	invite.delete = mock.AsyncMock()
	return invite


def member(*role_ids) :
	return SimpleNamespace(roles=[SimpleNamespace(id=role_id) for role_id in role_ids])


def row(first_seen_days_ago, last_used_days_ago=None, keep=False, uses=100) :
	return SimpleNamespace(first_seen=NOW - timedelta(days=first_seen_days_ago),
	                       last_used=NOW - timedelta(days=last_used_days_ago) if last_used_days_ago is not None else None,
	                       keep=keep, uses=uses)


class TestInviteUsageTransactions(unittest.TestCase) :

	def setUp(self) -> None :
		create_bot_database()
		self.db = InviteUsageTransactions()
		self.gid = guildgenerator().create().guild

	def tearDown(self) -> None :
		clear_bot_database()

	def test_a_new_invite_gets_a_row_without_a_last_used_time(self) :
		self.db.sync({self.gid : [("abc", 3)]}, now=NOW)
		recorded = self.db.get_for_guild(self.gid)["abc"]
		self.assertEqual(recorded.uses, 3)
		self.assertEqual(recorded.first_seen, NOW)
		self.assertIsNone(recorded.last_used)

	def test_last_used_moves_only_when_the_count_goes_up(self) :
		self.db.sync({self.gid : [("abc", 3)]}, now=NOW)
		self.db.sync({self.gid : [("abc", 3)]}, now=NOW + timedelta(hours=1))
		self.assertIsNone(self.db.get_for_guild(self.gid)["abc"].last_used)
		self.db.sync({self.gid : [("abc", 4)]}, now=NOW + timedelta(hours=2))
		recorded = self.db.get_for_guild(self.gid)["abc"]
		self.assertEqual(recorded.uses, 4)
		self.assertEqual(recorded.last_used, NOW + timedelta(hours=2))

	def test_a_gone_invite_loses_its_row_and_other_guilds_are_untouched(self) :
		other = guildgenerator().create().guild
		self.db.sync({self.gid : [("abc", 0), ("def", 0)], other : [("ghi", 0)]}, now=NOW)
		self.db.sync({self.gid : [("abc", 0)]}, now=NOW)
		self.assertEqual(set(self.db.get_for_guild(self.gid)), {"abc"})
		self.assertEqual(set(self.db.get_for_guild(other)), {"ghi"})

	def test_a_guild_without_a_servers_row_does_not_fail_the_batch(self) :
		unknown = uidgenerator().create()
		self.db.sync({unknown : [("zzz", 1)], self.gid : [("abc", 1)]}, now=NOW)
		self.assertEqual(set(self.db.get_for_guild(self.gid)), {"abc"})
		self.assertEqual(self.db.get_for_guild(unknown), {})

	def test_keep_survives_the_refresh_and_can_be_undone(self) :
		self.db.set_keep(self.gid, "abc", True, uses=5)
		self.db.sync({self.gid : [("abc", 5)]}, now=NOW)
		recorded = self.db.get_for_guild(self.gid)["abc"]
		self.assertTrue(recorded.keep)
		self.assertIsNone(recorded.last_used)
		self.db.set_keep(self.gid, "abc", False)
		self.assertFalse(self.db.get_for_guild(self.gid)["abc"].keep)

	def test_keep_creates_a_missing_server_row(self) :
		gid = uidgenerator().create()
		self.db.set_keep(gid, "abc", True)
		self.assertIsNotNone(ServerTransactions().get(gid))

	def test_remove_deletes_only_the_given_codes(self) :
		self.db.sync({self.gid : [("abc", 0), ("def", 0)]}, now=NOW)
		self.db.remove(self.gid, ["abc"])
		self.assertEqual(set(self.db.get_for_guild(self.gid)), {"def"})

	def test_the_server_row_takes_its_invite_rows_with_it(self) :
		self.db.sync({self.gid : [("abc", 0)]}, now=NOW)
		ServerTransactions().delete(self.gid)
		self.assertEqual(self.db.get_for_guild(self.gid), {})


class TestSelectUnused(unittest.TestCase) :

	def select(self, invites, usage=None, creators=None, own_code=None, only_left=False, days=30) :
		if creators is None :
			creators = {invite.inviter.id : member() for invite in invites if invite.inviter}
		return select_unused(invites, usage or {}, days, NOW, bot_user_id=BOT_ID, own_code=own_code,
		                     exempt_role_ids={STAFF_ROLE}, creators=creators, only_left=only_left)

	def codes(self, candidates) :
		return [candidate.invite.code for candidate in candidates]

	def test_a_never_used_invite_older_than_the_threshold_is_unused(self) :
		result = self.select([make_invite("old", age_days=31), make_invite("new", age_days=29)])
		self.assertEqual(self.codes(result), ["old"])
		self.assertEqual(result[0].reason, NEVER_USED)

	def test_a_used_invite_needs_tracking_to_count_as_unused(self) :
		self.assertEqual(self.select([make_invite("used", uses=4)]), [])

	def test_a_used_invite_without_new_uses_for_the_threshold_is_unused(self) :
		invites = [make_invite("quiet", uses=4), make_invite("busy", uses=4), make_invite("watched_briefly", uses=4)]
		usage = {"quiet" : row(40), "busy" : row(40, last_used_days_ago=2), "watched_briefly" : row(10)}
		result = self.select(invites, usage)
		self.assertEqual(self.codes(result), ["quiet"])
		self.assertEqual(result[0].reason, NO_RECENT_USES)

	def test_a_use_long_ago_still_counts_as_unused(self) :
		result = self.select([make_invite("stale", uses=4)], {"stale" : row(90, last_used_days_ago=45)})
		self.assertEqual(self.codes(result), ["stale"])

	def test_protected_invites_are_never_selected(self) :
		invites = [make_invite("own"), make_invite("kept"), make_invite("bots", inviter_id=BOT_ID),
		           make_invite("staff", inviter_id=200), make_invite("plain", inviter_id=300)]
		creators = {BOT_ID : member(), 200 : member(STAFF_ROLE), 300 : member(7)}
		result = self.select(invites, {"kept" : row(90, keep=True)}, creators, own_code="own")
		self.assertEqual(self.codes(result), ["plain"])

	def test_permanent_invites_are_not_exempt(self) :
		invite = make_invite("permanent")
		invite.max_age = 0
		self.assertEqual(self.codes(self.select([invite])), ["permanent"])

	def test_creators_who_left_are_flagged_and_can_be_filtered_on(self) :
		invites = [make_invite("left", inviter_id=200), make_invite("stayed", inviter_id=300)]
		creators = {200 : None, 300 : member()}
		result = self.select(invites, creators=creators)
		self.assertEqual({c.invite.code : c.creator_left for c in result}, {"left" : True, "stayed" : False})
		self.assertEqual(self.codes(self.select(invites, creators=creators, only_left=True)), ["left"])

	def test_an_invite_without_a_creator_is_still_cleaned_up(self) :
		self.assertEqual(self.codes(self.select([make_invite("system", inviter_id=None)])), ["system"])

	def test_the_preview_lists_a_limited_number(self) :
		candidates = self.select([make_invite(f"c{i}") for i in range(20)])
		text = describe_all(candidates, 30, limit=15)
		self.assertEqual(text.count("\n- "), 14)
		self.assertIn("…and 5 more", text)
		self.assertIn("never used", text)


class TestCleanupActions(unittest.IsolatedAsyncioTestCase) :

	async def test_creators_missing_from_the_cache_are_fetched(self) :
		guild = mock.MagicMock()
		guild.get_member.return_value = None
		staff = member(STAFF_ROLE)
		guild.fetch_member = mock.AsyncMock(side_effect=[staff, http_error(discord.NotFound, 404, "Unknown Member")])
		invites = [make_invite("a", inviter_id=200), make_invite("b", inviter_id=300), make_invite("c", inviter_id=200)]
		creators = await invitecleanup.resolve_creators(guild, invites)
		self.assertEqual(creators, {200 : staff, 300 : None})
		self.assertEqual(guild.fetch_member.await_count, 2)

	async def test_delete_counts_already_gone_invites_and_reports_failures(self) :
		ok, gone, broken = make_invite("ok"), make_invite("gone"), make_invite("broken")
		gone.delete.side_effect = http_error(discord.NotFound, 404, "Unknown Invite")
		broken.delete.side_effect = http_error(discord.HTTPException, 500, "Server error")
		candidates = [invitecleanup.Candidate(invite, NEVER_USED) for invite in (ok, gone, broken)]
		with mock.patch.object(invitecleanup, "InviteUsageTransactions") as usage :
			deleted, failed = await invitecleanup.delete_invites(mock.MagicMock(id=5), candidates, "staff")
		self.assertEqual([c.invite.code for c in deleted], ["ok", "gone"])
		self.assertEqual([c.invite.code for c in failed], ["broken"])
		usage.return_value.remove.assert_called_once_with(5, ["ok", "gone"])
		self.assertIn("staff", ok.delete.call_args.kwargs["reason"])

	async def test_scheduled_cleanup_without_manage_server_sends_the_permission_notice(self) :
		guild = mock.MagicMock()
		with mock.patch.object(invitecleanup, "find_unused", mock.AsyncMock(side_effect=http_error(discord.Forbidden, 403, "Missing Permissions"))), \
				mock.patch.object(invitecleanup.PermissionNotice, "notify", mock.AsyncMock()) as notify :
			await invitecleanup.scheduled_cleanup(guild, 30)
		notify.assert_awaited_once()
		self.assertEqual(notify.call_args.kwargs["missing"], ["manage_guild"])

	async def test_scheduled_cleanup_logs_nothing_when_nothing_is_unused(self) :
		with mock.patch.object(invitecleanup, "find_unused", mock.AsyncMock(return_value=[])), \
				mock.patch.object(invitecleanup, "log_cleanup", mock.AsyncMock()) as log :
			await invitecleanup.scheduled_cleanup(mock.MagicMock(), 30)
		log.assert_not_awaited()

	async def test_recording_usage_never_raises(self) :
		with mock.patch.object(invitecleanup, "InviteUsageTransactions") as usage :
			usage.return_value.sync.side_effect = RuntimeError("database down")
			await invitecleanup.record_invite_usage({1 : [make_invite("a", uses=2)]})
		usage.return_value.sync.assert_called_once_with({1 : [("a", 2)]})


class TestInviteTasks(unittest.IsolatedAsyncioTestCase) :

	async def test_the_refresh_records_invite_usage(self) :
		guild = mock.MagicMock(id=2, invites=mock.AsyncMock(return_value=["invite"]))
		cog = mock.MagicMock()
		cog.bot.guilds = [guild]
		with mock.patch.object(tasks_module, "record_invite_usage", mock.AsyncMock()) as record :
			await tasks_module.Tasks.refresh_invites.coro(cog)
		record.assert_awaited_once_with({2 : ["invite"]})

	async def test_scheduled_cleanup_runs_only_for_premium_servers_that_turned_it_on(self) :
		cog = mock.MagicMock()
		cog.bot.get_guild.side_effect = lambda guild_id : None if guild_id == 4 else mock.MagicMock(id=guild_id)
		days = {1 : 30, 2 : 0, 4 : 30}
		with mock.patch.object(tasks_module, "AccessControl") as access, \
				mock.patch.object(tasks_module, "ConfigData") as config, \
				mock.patch.object(tasks_module, "Queue") as queue, \
				mock.patch.object(tasks_module, "scheduled_cleanup", mock.MagicMock()) as cleanup :
			access.return_value.premium_guilds = [1, 2, 4]
			config.return_value.get_key_int_or_zero.side_effect = lambda guild_id, key : days[guild_id]
			await tasks_module.Tasks.cleanup_invites.coro(cog)
		self.assertEqual([c.args[0].id for c in cleanup.call_args_list], [1])
		self.assertEqual(cleanup.call_args.args[1], 30)
		queue.return_value.add.assert_called_once()


class TestInviteExemptRoleConfig(unittest.TestCase) :

	def test_exempt_roles_are_cached_as_a_list_of_ids(self) :
		rows = [SimpleNamespace(key="INVITE_EXEMPT_ROLE", value="11"), SimpleNamespace(key="INVITE_EXEMPT_ROLE", value="12")]
		self.assertEqual(ConfigData._build_guild(1, rows, [])["INVITE_EXEMPT_ROLE"], [11, 12])
