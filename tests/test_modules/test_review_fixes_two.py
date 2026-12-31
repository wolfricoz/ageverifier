"""Regressions for the second review round of 2026-12-31, one class per bug or group of related bugs."""
import logging
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord_py_utilities.exceptions import NoPermissionException
from sqlalchemy import text

import api.ages as ages
import classes.idcheck as idcheck_module
import classes.idverify as idverify_module
import modules.Config as config_module
import modules.Lobby as lobby_module
import modules.Notes as notes_module
import modules.Tasks as tasks_module
import modules.gdpr as gdpr_module
import modules.logs as logs_module
from classes import charts, helpers, invitecleanup, lobbyprocess
from classes.AgeCalculations import AgeCalculations
from classes.configsetup import ConfigSetup
from classes.encryption import Encryption
from classes.lobby import Clean, JoinRequirements as join_module
from classes.support import RetentionPolicy
from classes.support.loops import keep_running
from classes.support.queue import describe_task
from classes.verification import reminders
from databases.Generators.guildgenerator import guildgenerator
from databases.Generators.uidgenerator import uidgenerator
from databases.current import clear_bot_database, create_bot_database
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.exceptions.CommitError import CommitError
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from databases.transactions.HistoryTransactions import JoinHistoryTransactions
from databases.transactions.UserTransactions import ANONYMOUS_USER_ID, UserTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions
from views.buttons import IDConfirm as confirm_module

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime.now(tz=UTC)


def http_error(cls, status=403) :
	return cls(MagicMock(status=status), "error")


def invite(code, uses=0, max_uses=0, inviter="maker") :
	return SimpleNamespace(code=code, uses=uses, max_uses=max_uses, inviter=SimpleNamespace(name=inviter) if inviter else None)


class PatchCase(unittest.IsolatedAsyncioTestCase) :
	def patch(self, target, name, *args, **kwargs) :
		patcher = patch.object(target, name, *args, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()


class DatabaseCase(PatchCase) :
	def setUp(self) :
		create_bot_database()
		self.addCleanup(clear_bot_database)

	def run_sql(self, query, **params) :
		with DatabaseTransactions().createsession() as session :
			session.execute(text(query), params)
			session.commit()


class TestIdConfirm(PatchCase) :
	async def confirm(self, verified) :
		self.patch(confirm_module, "verify", new=AsyncMock(return_value=verified))
		self.patch(confirm_module, "VerificationTransactions")
		self.patch(confirm_module, "Queue")
		self.patch(confirm_module, "send_response", new=AsyncMock())
		dm = self.patch(confirm_module, "send_dm", new=AsyncMock())
		remove = self.patch(confirm_module.IdCheck, "remove_idmessage", new=AsyncMock())
		card = MagicMock()
		view = confirm_module.IDConfirm("01/01/2000", MagicMock(id=5), card)
		await view.confirm.callback(MagicMock())
		return dm, remove, card

	async def test_a_refusal_keeps_the_id_and_the_review(self) :
		dm, remove, card = await self.confirm(False)
		dm.assert_not_awaited()
		remove.assert_not_awaited()
		card.delete.assert_not_called()

	async def test_a_verification_cleans_up(self) :
		dm, remove, card = await self.confirm(True)
		dm.assert_awaited_once()
		remove.assert_awaited_once()
		card.delete.assert_called_once()

	async def test_verify_says_whether_it_did(self) :
		self.patch(idverify_module, "check_staff_status", new=AsyncMock(return_value=False))
		reply = self.patch(idverify_module, "_reply", new=AsyncMock())
		store = self.patch(idverify_module, "VerificationTransactions").return_value
		for name in ("notify_verified", "notify_audit") :
			self.patch(idverify_module, name, new=AsyncMock())
		self.patch(idverify_module, "LobbyProcess", new=MagicMock(log=AsyncMock(), approve_user=AsyncMock()))
		tracked = self.patch(idverify_module, "LoggedMessageTransactions").return_value.track
		interaction = MagicMock()
		interaction.channel.send = AsyncMock()

		interaction.user.guild_permissions.administrator = False
		self.assertFalse(await idverify_module.verify(MagicMock(), interaction, "01/01/2000"))
		reply.assert_awaited_once()
		store.idverify_update.assert_not_called()

		interaction.user.guild_permissions.administrator = True
		self.assertTrue(await idverify_module.verify(MagicMock(), interaction, "01/01/2000"))
		# The channel message carries the date of birth, so a GDPR removal has to find it.
		tracked.assert_called_once()


class TestBackgroundTasks(PatchCase) :
	async def test_an_error_does_not_reach_the_loop(self) :
		@keep_running
		async def broken() :
			raise CommitError()

		@keep_running
		async def offline() :
			raise OSError()

		with self.assertLogs(level="ERROR") :
			await broken()
		# discord.py retries these by itself.
		with self.assertRaises(OSError) :
			await offline()

	def test_every_loop_survives_an_error(self) :
		source = (ROOT / "modules" / "Tasks.py").read_text(encoding="utf-8")
		guarded = ("verification_reminders", "weekly_report", "expire_id_images", "release_quarantines", "post_topgg_stats")
		for name, loop in vars(tasks_module.Tasks).items() :
			if isinstance(loop, discord.ext.tasks.Loop) and name not in guarded :
				with self.subTest(loop=name) :
					self.assertIn(f"@keep_running\n\tasync def {name}(", source)

	async def test_one_bad_record_does_not_stop_the_purge(self) :
		users = self.patch(tasks_module, "UserTransactions").return_value
		users.get_all_soft_deleted.return_value = [1, 2, 3]
		users.permanent_delete.side_effect = [RuntimeError("boom"), False, True]
		erase = self.patch(tasks_module, "erase_website_account", new=AsyncMock())
		with self.assertLogs(level="ERROR") :
			await tasks_module.Tasks.clean_deleted_users(SimpleNamespace(purge_record=tasks_module.Tasks.purge_record))
		self.assertEqual(users.permanent_delete.call_count, 3)
		erase.assert_awaited_once_with(3)

	async def test_a_server_the_bot_cannot_read_does_not_end_the_sync(self) :
		servers = self.patch(tasks_module, "ServerTransactions").return_value
		servers.get_all.return_value = [1]
		self.patch(tasks_module, "Queue")
		self.patch(tasks_module, "Servers")
		access = self.patch(tasks_module, "AccessControl")
		bot = MagicMock(guilds=[], fetch_guild=AsyncMock(side_effect=http_error(discord.Forbidden)))
		bot.get_guild.return_value = None
		await tasks_module.Tasks.check_active_servers.coro(SimpleNamespace(bot=bot))
		servers.update.assert_called_once_with(1, active=False, reload=False)
		access.return_value.reload.assert_called_once()

	async def test_the_invite_refresh_keeps_the_other_servers(self) :
		self.patch(tasks_module, "record_invite_usage", new=AsyncMock())
		seen = {}
		bot = MagicMock(invites={1 : ["old"], 2 : ["old"]})

		async def fetch() :
			seen.update(bot.invites)
			return ["new"]

		bot.guilds = [MagicMock(id=1, invites=fetch)]
		await tasks_module.Tasks.refresh_invites.coro(SimpleNamespace(bot=bot))
		self.assertEqual(seen, {1 : ["old"], 2 : ["old"]})
		self.assertEqual(bot.invites[1], ["new"])


class TestRetention(DatabaseCase) :
	def test_the_anonymous_history_never_expires(self) :
		users = UserTransactions()
		old = uidgenerator().create()
		users.add_user_empty(old)
		users.add_user_empty(ANONYMOUS_USER_ID)
		self.run_sql("update users set entry = now() - interval '400 days' where uid in (:old, :anonymous)",
		             old=old, anonymous=ANONYMOUS_USER_ID)
		self.assertEqual([row[0] for row in users.get_all_expired()], [old])

	def test_history_is_moved_to_that_user(self) :
		uid, gid = uidgenerator().create(), guildgenerator().create().guild
		JoinHistoryTransactions().add(uid, gid, JoinHistoryStatus.SUCCESS, created_at=datetime.now() - timedelta(days=100))
		RetentionPolicy.enforce_data_retention_policy()
		self.assertEqual(len(JoinHistoryTransactions().get_all_for_user(ANONYMOUS_USER_ID)), 1)

	def test_a_refused_delete_is_reported(self) :
		uid = uidgenerator().create()
		UserTransactions().add_user_empty(uid)
		self.patch(UserTransactions, "commit", side_effect=CommitError())
		with self.assertLogs(level="ERROR") :
			self.assertFalse(UserTransactions().permanent_delete(uid, "test"))


class TestJoinHistoryQueries(DatabaseCase) :
	def test_previous_verifications(self) :
		uid = uidgenerator().create()
		named, by_id = (guildgenerator().create().guild for _ in range(2))
		self.run_sql("update servers set name = 'Named' where guild = :gid", gid=named)
		self.run_sql("update servers set name = 'By ID' where guild = :gid", gid=by_id)
		for gid, status in ((named, JoinHistoryStatus.SUCCESS), (named, JoinHistoryStatus.SUCCESS),
		                    (by_id, JoinHistoryStatus.VERIFIED)) :
			JoinHistoryTransactions().add(uid, gid, status)
		names = [row["name"] for row in JoinHistoryTransactions().fetch_previous_verifications(uid)]
		self.assertEqual(sorted(names), ["By ID", "Named"])

	def test_ages_count_a_member_once_and_skip_removed_ones(self) :
		gid = guildgenerator().create().guild
		member, removed = uidgenerator().create(), uidgenerator().create()
		for uid in (member, removed) :
			UserTransactions().add_user_full(uid, "01/01/2000", "Server")
			for _ in range(2) :
				JoinHistoryTransactions().add(uid, gid, JoinHistoryStatus.SUCCESS)
		UserTransactions().soft_delete(removed, "Server")
		self.assertEqual([row["uid"] for row in JoinHistoryTransactions().age_graph_data(gid)], [member])

	def test_the_verified_dob_stays_encrypted_and_out_of_the_log(self) :
		uid = uidgenerator().create()
		with self.assertLogs(level="INFO") as logs :
			VerificationTransactions().update_verification(uid, reason="secret reason", verifieddob="01/02/2000")
		stored = VerificationTransactions().get_id_info(uid).verifieddob
		self.assertNotIn("2000", stored)
		self.assertEqual(Encryption().decrypt(stored), "01/02/2000")
		self.assertNotIn("secret reason", "".join(logs.output))
		self.assertNotIn("01/02/2000", "".join(logs.output))


class TestRaidPurge(PatchCase) :
	async def test_only_new_members_still_waiting_are_listed(self) :
		def member(uid, days_ago=0, staff=False) :
			result = MagicMock(spec=discord.Member, id=uid, joined_at=datetime.now(tz=UTC) - timedelta(days=days_ago))
			result.name = f"member{uid}"
			result.guild_permissions.manage_messages = staff
			return result

		raider, old, staff, verified = member(1), member(2, days_ago=30), member(3, staff=True), member(4)
		welcome = MagicMock(author=MagicMock(bot=True), mentions=[raider, old, staff, verified], delete=AsyncMock())
		button = MagicMock(author=MagicMock(bot=True), mentions=[], delete=AsyncMock())

		async def history(**kwargs) :
			for message in (welcome, button) :
				yield message

		interaction = MagicMock()
		interaction.guild.get_channel_or_thread.return_value = MagicMock(history=history)
		interaction.followup.send = AsyncMock()
		self.patch(lobby_module, "ConfigData")
		self.patch(lobby_module, "check_missing_channel_permissions", return_value=[])
		self.patch(lobby_module, "check_missing_guild_permissions", return_value=[])
		self.patch(lobby_module, "waiting_in_lobby", side_effect=lambda who : who is not verified)
		send = self.patch(lobby_module, "send_response", new=AsyncMock())
		await lobby_module.Lobby.raid_purge.callback(MagicMock(), interaction, 1, True)
		answer = send.await_args.args[1]
		self.assertIn("1 member ", answer)
		self.assertIn("member1", answer)


class TestLogRetention(unittest.TestCase) :
	FORMATS = ("log.txt.%Y-%m-%d", "log.txt.%m-%d-%Y", "log-%m-%d-%Y.txt")

	def setUp(self) :
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		self.folder = Path(folder.name)

	def add(self, days_ago) :
		names = [(datetime.now() - timedelta(days=days_ago)).strftime(name) for name in self.FORMATS]
		for name in names :
			(self.folder / name).touch()
		return names

	def left(self) :
		return {path.name for path in self.folder.iterdir()}

	def test_old_files_go_under_every_name_the_bot_used(self) :
		kept = {*self.add(1), *self.add(7), "log.txt", "log.txt.99-99-2020", "log.txt.01-01-2020.bak", "notes-01-01-2020.txt"}
		for name in kept :
			(self.folder / name).touch()
		self.add(8)
		self.add(200)
		self.assertEqual(logs_module.delete_old_logs(str(self.folder), 7), 6)
		self.assertEqual(self.left(), kept)

	def test_a_file_that_cannot_be_deleted_does_not_keep_the_others(self) :
		self.add(30)
		remove = os.remove
		with patch.object(logs_module.os, "remove", side_effect=[PermissionError("in use"), None, None]) as removes :
			self.assertEqual(logs_module.delete_old_logs(str(self.folder), 7), 2)
		self.assertEqual(removes.call_count, 3)
		self.assertIs(os.remove, remove)

	def test_the_midnight_rollover_deletes_too(self) :
		self.add(30)
		handler = logs_module.DailyLogHandler(str(self.folder / "log.txt"))
		self.addCleanup(handler.close)
		handler.emit(logging.LogRecord("bot", logging.INFO, "", 0, "a line", None, None))
		handler.doRollover()
		handler.close()
		# Yesterday's file, named by Python, is one that the cleanup recognises.
		rotated = self.left() - {"log.txt"}
		self.assertEqual(len(rotated), 1)
		self.assertIsNotNone(logs_module.log_file_date(rotated.pop()))


class TestExpireCheck(PatchCase) :
	def test_only_the_developer_can_start_it(self) :
		command = tasks_module.Tasks.expirecheck
		self.assertEqual(len(command.checks), 1)
		with patch.dict(os.environ, {"DEVELOPER" : "5"}) :
			for user_id, allowed in ((5, True), (6, False)) :
				admin = SimpleNamespace(user=SimpleNamespace(id=user_id), permissions=discord.Permissions.all())
				self.assertIs(command.checks[0](admin), allowed)


class TestAutoSetupLobby(PatchCase) :
	def channel(self, name, public) :
		channel = MagicMock(set_permissions=AsyncMock(), edit=AsyncMock())
		channel.name = name
		channel.permissions_for.return_value.view_channel = public
		return channel

	async def create(self, *existing) :
		guild = MagicMock(text_channels=list(existing))
		category = MagicMock(create_text_channel=AsyncMock(return_value=self.channel("new", False)))
		setup = ConfigSetup()
		return setup, category.create_text_channel, await setup.create_lobby(guild, category)

	async def test_a_private_lobby_is_left_alone(self) :
		private = self.channel("lobby", False)
		setup, create, lobby = await self.create(private)
		private.set_permissions.assert_not_awaited()
		private.edit.assert_not_awaited()
		self.assertEqual(create.await_args.kwargs["name"], "verification-lobby")
		self.assertIsNot(lobby, private)
		lobby.set_permissions.assert_awaited_once()
		self.assertIn("private", setup.lobby_note)

	async def test_running_setup_again_uses_the_lobby_it_made(self) :
		made = self.channel("verification-lobby", True)
		_, create, lobby = await self.create(self.channel("lobby", False), made)
		self.assertIs(lobby, made)
		create.assert_not_awaited()

	async def test_a_public_lobby_is_used_as_it_is(self) :
		public = self.channel("lobby", True)
		_, create, lobby = await self.create(public)
		self.assertIs(lobby, public)
		create.assert_not_awaited()
		public.set_permissions.assert_not_awaited()

	async def test_without_one_a_public_lobby_is_made(self) :
		setup, create, lobby = await self.create()
		self.assertEqual(create.await_args.kwargs["name"], "lobby")
		self.assertIs(lobby.set_permissions.await_args.kwargs["read_messages"], True)
		self.assertIsNone(setup.lobby_note)


class TestRemovalWithoutDateOfBirth(DatabaseCase) :
	async def removal(self, uid) :
		send = self.patch(gdpr_module, "send_response", new=AsyncMock())
		await gdpr_module.gdpr.removal.callback(MagicMock(), SimpleNamespace(user=SimpleNamespace(id=uid)))
		return send.await_args

	async def test_a_record_without_one_can_be_removed(self) :
		uid = uidgenerator().create()
		UserTransactions().add_user_empty(uid)
		self.assertIsInstance((await self.removal(uid)).kwargs["view"], gdpr_module.GDPRRemoval)

	async def test_nobody_on_record_has_nothing_to_remove(self) :
		answer = await self.removal(uidgenerator().create())
		self.assertNotIn("view", answer.kwargs)
		self.assertIn("nothing to remove", answer.args[1])


class TestInviteTracking(PatchCase) :
	def used(self, before, after) :
		return [found.code for found in helpers.find_used_invites(before, after)]

	def test_finding_the_invite(self) :
		self.assertEqual(self.used([invite("a", 1), invite("b", 1)], [invite("a", 1), invite("b", 2)]), ["b"])
		# One that is gone from the list used to end the search.
		self.assertEqual(self.used([invite("gone", 3), invite("b", 1)], [invite("b", 2)]), ["b"])
		self.assertEqual(self.used([invite("a", 1)], [invite("a", 1), invite("new", 1)]), ["new"])
		self.assertEqual(self.used([invite("last", 4, max_uses=5), invite("a", 1)], [invite("a", 1)]), ["last"])
		self.assertEqual(self.used([invite("deleted", 1, max_uses=5)], []), [])

	def test_an_unknown_earlier_list_is_not_guessed_from(self) :
		self.assertEqual(self.used(None, [invite("a", 10)]), [])

	async def test_the_join_is_logged_without_an_inviter(self) :
		self.patch(helpers, "ConfigData").return_value.get_channel_id.return_value = 9
		self.patch(helpers, "UserTransactions")
		send = self.patch(helpers, "send_message", new=AsyncMock())
		after = [invite("a", 2, inviter=None)]
		member = MagicMock(guild=MagicMock(id=1, invites=AsyncMock(return_value=after)), public_flags=[])
		bot = MagicMock(invites={1 : [invite("a", 1, inviter=None)]})
		await helpers.invite_info(bot, member)
		fields = {field.name : field.value for field in send.await_args.kwargs["embed"].fields}
		self.assertEqual((fields["Invite Code"], fields["Code created by"]), ("a", "unknown"))
		self.assertIs(bot.invites[1], after)

	def test_an_invite_used_since_the_refresh_is_kept(self) :
		found = MagicMock(uses=5, created_at=NOW - timedelta(days=90), inviter=None)
		usage = SimpleNamespace(keep=False, uses=4, last_used=NOW - timedelta(days=60), first_seen=NOW - timedelta(days=90))
		pick = lambda : invitecleanup.select_unused([found], {found.code : usage}, 30, NOW, bot_user_id=1, own_code=None,
		                                            exempt_role_ids=set(), creators={})
		self.assertEqual(pick(), [])
		usage.uses = 5
		self.assertEqual(len(pick()), 1)


class TestJoining(PatchCase) :
	async def test_a_deleted_join_role_does_not_stop_the_others(self) :
		self.patch(helpers, "ConfigData").return_value.get_key_or_none.return_value = ["1", "2"]
		member = MagicMock(add_roles=AsyncMock())
		member.guild.get_role.side_effect = {2 : "role"}.get
		self.assertTrue(await helpers.add_join_roles(member))
		member.add_roles.assert_awaited_once_with("role")

	async def test_a_bot_only_gets_the_join_roles(self) :
		roles = self.patch(helpers, "add_join_roles", new=AsyncMock())
		history = self.patch(helpers, "JoinHistoryTransactions")
		await helpers.welcome_user(MagicMock(bot=True))
		roles.assert_awaited_once()
		history.return_value.add.assert_not_called()

	def test_a_bot_never_waits_in_the_lobby(self) :
		self.assertFalse(Clean.waiting_in_lobby(MagicMock(bot=True)))

	def test_a_verified_member_gets_no_reminder_without_lobby_roles(self) :
		config = self.patch(Clean, "ConfigData").return_value
		config.get_key_or_none.return_value = None
		verified = self.patch(Clean, "AgeVerificationTransactions").return_value.verified_in
		member = MagicMock(bot=False, roles=[])
		verified.return_value = True
		self.assertFalse(reminders.still_in_lobby(member))
		verified.return_value = False
		self.assertTrue(reminders.still_in_lobby(member))

	async def requirement(self, channel, missing=(), kick_error=None) :
		config = self.patch(join_module, "ConfigData").return_value
		config.get_channel = AsyncMock(return_value=channel)
		config.get_key.return_value = "KICK"
		config.get_toggle.return_value = False
		self.patch(join_module, "AccessControl")
		self.patch(join_module, "ServerTransactions")
		self.patch(join_module, "Queue")
		self.patch(join_module, "send_message", new=MagicMock())
		dm = self.patch(join_module, "send_dm", new=AsyncMock())
		self.patch(join_module, "check_missing_guild_permissions", return_value=list(missing))
		self.notify = self.patch(join_module.PermissionNotice, "notify", new=AsyncMock())
		embed = self.patch(join_module.JoinRequirements, "create_embed")
		member = MagicMock(kick=AsyncMock(side_effect=kick_error))
		checker = join_module.JoinRequirements(MagicMock(), member)
		self.patch(checker, "refresh_member", new=AsyncMock())

		async def fail() :
			checker.status, checker.reason = True, "too new"

		self.patch(checker, "check_account_age", new=fail)
		await checker.evaluate()
		return member, dm, embed

	async def test_a_failed_requirement_kicks_without_an_approval_channel(self) :
		member, dm, embed = await self.requirement(None)
		member.kick.assert_awaited_once()
		embed.assert_not_called()

	async def test_staff_only_read_kicked_when_it_happened(self) :
		member, dm, embed = await self.requirement(MagicMock(), missing=["kick_members"])
		dm.assert_not_awaited()
		member.kick.assert_not_awaited()
		embed.assert_called_once_with("LOG")

	async def test_a_refused_kick_is_logged_as_such(self) :
		member, dm, embed = await self.requirement(MagicMock(), kick_error=http_error(discord.Forbidden))
		self.notify.assert_awaited_once()
		embed.assert_called_once_with("LOG")


class TestIdCheckFlow(PatchCase) :
	def setUp(self) :
		self.config = self.patch(idcheck_module, "ConfigData").return_value
		self.toggles = set()
		self.config.get_toggle.side_effect = lambda guild_id, key, *args : key.lower() in self.toggles
		for name in ("JoinHistoryTransactions", "LoggedMessageTransactions", "AgeRoleTransactions") :
			self.patch(idcheck_module, name)
		self.patch(idcheck_module, "check_missing_guild_permissions", return_value=[])
		self.patch(idcheck_module, "notify_agecheck", new=AsyncMock())
		self.patch(idcheck_module, "send_response", new=AsyncMock())
		self.notify = self.patch(idcheck_module.PermissionNotice, "notify", new=AsyncMock())
		self.post = self.patch(idcheck_module, "send_message", new=AsyncMock())
		self.dm = self.patch(idcheck_module, "send_dm", new=AsyncMock(return_value=False))
		self.add = self.patch(idcheck_module.IdCheck, "add_check", new=AsyncMock())
		self.patch(idcheck_module.IdCheck, "add_pending_removal_notice")
		self.member = MagicMock(id=5, kick=AsyncMock())
		self.guild = MagicMock(id=1, owner=None, owner_id=77)
		self.guild.get_channel_or_thread.return_value.send = AsyncMock()

	def test_the_owner_is_pinged_by_id(self) :
		self.assertEqual(idcheck_module.owner_ping(self.guild), "")
		self.toggles.add("ping_owner_on_failure")
		self.assertEqual(idcheck_module.owner_ping(self.guild), "<@77>")

	async def test_a_failed_post_still_adds_the_member_to_the_list(self) :
		self.post.side_effect = NoPermissionException(["send_messages"])
		interaction = MagicMock(user=self.member, guild=self.guild)
		await idcheck_module.IdCheck.send_check(interaction, MagicMock(), "dob_mismatch", 25, "01/01/2000", id_check=True)
		self.add.assert_awaited_once()
		self.notify.assert_awaited_once()

	async def test_closed_dms_do_not_hide_a_website_attempt_from_staff(self) :
		await idcheck_module.IdCheck.send_check_api(MagicMock(), self.member, self.guild, MagicMock(), "mismatch", 25, "01/01/2000")
		self.guild.get_channel_or_thread.return_value.send.assert_awaited_once()
		self.member.kick.assert_not_awaited()

	async def test_a_website_mismatch_is_kicked_when_that_is_on(self) :
		self.toggles.add("autokick_on_discrepancy")
		await idcheck_module.IdCheck.send_check_api(MagicMock(), self.member, self.guild, MagicMock(send=AsyncMock()), "mismatch", 25, "01/01/2000")
		self.member.kick.assert_awaited_once()

	async def test_no_approval_channel_is_not_an_error(self) :
		self.guild.get_channel_or_thread.return_value = None
		interaction = MagicMock(user=self.member, guild=self.guild)
		await idcheck_module.IdCheck.send_check(interaction, None, "mismatch", 25, "01/01/2000")

	async def test_who_is_kicked(self) :
		self.toggles.add("autokick_on_discrepancy")
		# Underage has its own toggle, and being on the ID list is no discrepancy.
		for discrepancy, kicked in (("underage", False), ("id_check", False), ("dob_mismatch", True)) :
			with self.subTest(discrepancy=discrepancy) :
				self.member.kick.reset_mock()
				await idcheck_module.IdCheck.auto_kick(self.member, discrepancy, self.guild, None)
				self.assertEqual(self.member.kick.await_count, int(kicked))

	def test_an_old_date_format_is_no_mismatch(self) :
		record = SimpleNamespace(date_of_birth=Encryption().encrypt("3-11-2002"))
		self.assertTrue(AgeCalculations.check_date_of_birth(record, "03/11/2002"))
		self.assertFalse(AgeCalculations.check_date_of_birth(record, "03/12/2002"))


class TestWebsiteId(PatchCase) :
	async def submit(self, channel) :
		self.patch(ages, "Auth").return_value.verify = AsyncMock()
		self.patch(ages, "fetch_guild", new=AsyncMock(return_value=MagicMock(id=1)))
		self.patch(ages, "fetch_member", new=AsyncMock(return_value=MagicMock(id=5, mention="<@5>", create_dm=AsyncMock())))
		config = self.patch(ages, "ConfigData").return_value
		config.get_channel = AsyncMock(return_value=channel)
		config.get_toggle.return_value = False
		self.patch(ages, "find_alts", return_value=[])
		self.patch(ages, "format_alts", return_value="")
		self.patch(ages, "WebsiteDataTransactions")
		self.patch(ages, "attach_withdraw_button", new=AsyncMock())
		self.patch(ages.PermissionNotice, "notify", new=AsyncMock())
		self.records = self.patch(ages, "VerificationTransactions").return_value
		self.records.get_id_info.return_value = None
		self.image = MagicMock(id=8, delete=AsyncMock())
		self.dm = self.patch(ages, "send_message", new=AsyncMock(return_value=self.image))
		upload = MagicMock(filename="id.jpg", size=1, read=AsyncMock(return_value=b"x"))
		return await ages.verify_age(MagicMock(), 1, 5, upload, MagicMock(guid=None))

	async def test_without_an_approval_channel_the_id_goes_nowhere(self) :
		self.assertFalse((await self.submit(None))["success"])
		self.dm.assert_not_awaited()

	async def test_an_id_staff_never_got_is_deleted(self) :
		result = await self.submit(MagicMock(send=AsyncMock(side_effect=http_error(discord.Forbidden))))
		self.assertFalse(result["success"])
		self.image.delete.assert_awaited_once()
		self.records.remove_idmessage.assert_called_once_with(5)

	async def test_a_submission_goes_through(self) :
		self.assertTrue((await self.submit(MagicMock(send=AsyncMock())))["success"])
		self.image.delete.assert_not_awaited()


class TestLobbyLog(PatchCase) :
	async def test_a_verification_counts_without_a_log_channel(self) :
		self.patch(lobbyprocess, "ConfigData").return_value.get_channel_id.return_value = None
		update = self.patch(lobbyprocess, "JoinHistoryTransactions").return_value.update
		await lobbyprocess.LobbyProcess.log(MagicMock(id=5), MagicMock(id=1), 25, "01/01/2000", "staff", True)
		self.assertEqual(update.call_args.args[:3], (5, 1, JoinHistoryStatus.SUCCESS))

	async def test_a_deleted_role_does_not_stop_the_others(self) :
		self.patch(lobbyprocess, "ConfigTransactions")
		kept = SimpleNamespace(id=2)
		guild = MagicMock(id=1, owner=None, roles=[kept])
		self.assertEqual(await lobbyprocess.LobbyProcess.get_roles(guild, ["1", "2"], "verification_remove_role"), [kept])

	async def test_a_date_of_birth_is_not_logged_in_another_channel(self) :
		self.patch(lobbyprocess, "ConfigData").return_value.get_channel_id.return_value = None
		self.patch(lobbyprocess, "check_whitelist", return_value=True)
		self.patch(lobbyprocess, "LoggedMessageTransactions")
		self.patch(lobbyprocess, "Queue")
		self.patch(lobbyprocess, "notify_audit", new=MagicMock())
		send = self.patch(lobbyprocess, "send_message", new=AsyncMock())
		interaction = MagicMock()
		await lobbyprocess.LobbyProcess.age_log(5, "01/01/2000", interaction)
		send.assert_awaited_once()
		self.assertIs(send.await_args.args[0], interaction.channel)
		self.assertIn("not logged", send.await_args.args[1])


class TestCleanup(PatchCase) :
	async def clean(self, **options) :
		bot = MagicMock()
		bot.user = MagicMock(spec=discord.Member, bot=True)
		people = {}
		for uid in (1, 2) :
			# Two people with the same name.
			people[uid] = MagicMock(spec=discord.Member, id=uid, global_name="same", bot=False,
			                        joined_at=NOW - timedelta(days=60))
			people[uid].guild_permissions.manage_messages = False
		messages = [MagicMock(author=bot.user, mentions=[people[uid]]) for uid in (1, 1, 2)]

		async def history(**kwargs) :
			for message in messages :
				yield message

		self.channel = MagicMock(history=history, send=AsyncMock())
		guild = MagicMock(id=1, get_member=people.get)
		guild.get_channel_or_thread.return_value = self.channel
		self.patch(Clean, "DEBUG", None)
		self.patch(Clean, "ConfigData").return_value.get_key_int_or_zero.return_value = 0
		self.patch(Clean, "ServerTransactions").return_value.get.return_value = None
		self.patch(Clean, "Queue")
		self.patch(Clean, "waiting_in_lobby", return_value=True)
		self.patch(Clean, "check_missing_channel_permissions", return_value=[])
		self.patch(Clean, "check_missing_guild_permissions", return_value=[])
		await Clean.clean_lobby(bot, guild, 14, **options)
		return people

	async def test_everyone_is_kicked_once(self) :
		people = await self.clean()
		for member in people.values() :
			member.kick.assert_called_once()
			member.send.assert_called_once()
			self.assertIn("14 days", member.send.call_args.args[0])
			self.assertNotIn("None", member.send.call_args.args[0])
		self.assertIn("cleaned up 2 users and 3 messages", self.channel.send.await_args.args[0])

	async def test_the_report_leaves_out_what_was_switched_off(self) :
		await self.clean(kick=False)
		self.assertIn("cleaned up 0 users and 3 messages", self.channel.send.await_args.args[0])


class TestCommands(PatchCase) :
	async def test_long_notes_still_fit(self) :
		notes = [SimpleNamespace(id=i, text="x" * 500, author=1, created_at=NOW) for i in range(25)]
		store = self.patch(notes_module, "MemberNoteTransactions").return_value
		store.count_for_member.return_value = 25
		store.get_for_member.return_value = notes
		send = self.patch(notes_module, "send_response", new=AsyncMock())
		user = MagicMock(id=5, mention="<@5>")
		user.name = "member"
		await notes_module.Notes.list.callback(MagicMock(), MagicMock(), user)
		embed = send.await_args.kwargs["embed"]
		self.assertLessEqual(len(embed), 6000)
		self.assertIn(f"+{25 - len(embed.fields)} older", embed.footer.text)

	async def test_switching_off_the_join_message_explains_itself(self) :
		for name in ("ConfigTransactions", "Queue", "ConfigUtils") :
			self.patch(config_module, name)
		send = self.patch(config_module, "send_response", new=AsyncMock())
		await config_module.Config.toggles.callback(MagicMock(), MagicMock(), MagicMock(value="SEND_JOIN_MESSAGE"),
		                                            MagicMock(value="disabled"))
		self.assertIn("/lobby button", send.await_args.args[1])

	def test_charts_do_not_share_a_file(self) :
		self.patch(charts.plt, "savefig")
		first, second = (charts.JoinHistoryCharts([], 30).getPieChart().filename for _ in range(2))
		self.assertNotEqual(first, second)
		self.assertEqual(charts.plt.get_fignums(), [])

	def test_a_failed_task_does_not_log_the_date_of_birth(self) :
		async def task(user_id, dob, reason, message) :
			"""Never runs."""

		coroutine = task(5, "01/02/2000", "secret", "born 01/02/2000")
		described = describe_task(coroutine, include_args=True)
		coroutine.close()
		self.assertIn("user_id=5", described)
		self.assertNotIn("2000", described)
		self.assertNotIn("secret", described)


if __name__ == '__main__' :
	unittest.main()
