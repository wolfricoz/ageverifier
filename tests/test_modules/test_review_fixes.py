"""Regressions for the bugs found in the review of 2026-12-31, one class per bug or group of related bugs."""
import ast
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord_py_utilities.exceptions import NoPermissionException
from fastapi import HTTPException

import api.ages as ages
import classes.idcheck as idcheck_module
import modules.DevTools as devtools
import modules.Lobby as lobby_module
import modules.Reverify as reverify_module
import modules.Tasks as tasks_module
import modules.idcheck as idcheck_command
import modules.whitelist as whitelist_command
from classes import ageroles, blacklist, configsetup, lobbyprocess, responses
from classes import whitelist as whitelist_file
from classes.lobby import JoinRequirements as join_module
from databases.Generators.uidgenerator import uidgenerator
from databases.current import clear_bot_database, create_bot_database
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.transactions.AgeVerificationTransactions import AgeVerificationTransactions
from databases.transactions.UserTransactions import UserTransactions
from classes.encryption import Encryption
from views.buttons import approvalbuttons, gdprremoval, idreviewbuttons, idsubmitbutton, reverifybutton, verifybutton
from views.modals import inputmodal

ROOT = Path(__file__).resolve().parents[2]


def http_error(cls, status=404) :
	return cls(MagicMock(status=status), "error")


class PatchCase(unittest.IsolatedAsyncioTestCase) :
	def patch(self, target, name, *args, **kwargs) :
		patcher = patch.object(target, name, *args, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()


class TestIdRouteNeedsTheKey(PatchCase) :
	async def test_a_request_without_the_key_is_refused(self) :
		fetch = self.patch(ages, "fetch_guild", new=AsyncMock())
		upload = MagicMock(filename="id.jpg", size=1)
		with self.assertRaises(HTTPException) as refused :
			await ages.verify_age(MagicMock(headers={}), 1, 2, upload, MagicMock(guid=None))
		self.assertEqual(refused.exception.status_code, 401)
		fetch.assert_not_awaited()

	def test_every_age_route_checks_the_key(self) :
		tree = ast.parse((ROOT / "api" / "ages.py").read_text(encoding="utf-8"))
		for node in tree.body :
			if isinstance(node, ast.AsyncFunctionDef) and any("router." in ast.unparse(d) for d in node.decorator_list) :
				with self.subTest(route=node.name) :
					self.assertIn("Auth(request).verify()", ast.unparse(node))


class TestClosedModal(PatchCase) :
	async def test_returns_none_unless_submitted(self) :
		interaction = MagicMock()
		interaction.response.send_modal = AsyncMock()
		self.patch(inputmodal.InputModal, "wait", new=AsyncMock(return_value=True))
		self.assertIsNone(await inputmodal.send_modal(interaction, "Thanks"))

	async def test_returns_the_text_when_submitted(self) :
		self.patch(inputmodal, "send_response", new=AsyncMock())
		interaction = MagicMock()

		async def submit(modal) :
			modal.reason._value = "blurry"
			await modal.on_submit(MagicMock())

		interaction.response.send_modal = AsyncMock(side_effect=submit)
		self.patch(inputmodal.InputModal, "wait", new=AsyncMock(return_value=False))
		self.assertEqual(await inputmodal.send_modal(interaction, "Thanks"), "blurry")

	async def test_flag_for_id_check_stops(self) :
		self.patch(approvalbuttons, "send_modal", new=AsyncMock(return_value=None))
		records = self.patch(approvalbuttons, "VerificationTransactions")
		view = approvalbuttons.ApprovalButtons()
		self.patch(view, "load_data", new=AsyncMock(return_value=(MagicMock(id=5), "01/01/2000", 25)))
		await view.manual_id.callback(MagicMock(message=MagicMock(edit=AsyncMock())))
		records.return_value.set_idcheck_to_true.assert_not_called()

	async def test_idcheck_send_stops(self) :
		self.patch(idcheck_command, "send_modal", new=AsyncMock(return_value=None))
		self.patch(idcheck_command, "AccessControl").return_value.is_premium.return_value = True
		records = self.patch(idcheck_command, "VerificationTransactions")
		records.return_value.get_id_info.return_value = None
		check = self.patch(idcheck_command, "IdCheck")
		await idcheck_command.idcheck.send.callback(MagicMock(), MagicMock(), MagicMock())
		records.return_value.update_check.assert_not_called()
		check.send_id_check.assert_not_called()

	async def test_announce_stops(self) :
		self.patch(devtools, "send_modal", new=AsyncMock(return_value=None))
		invite = self.patch(devtools, "create_invite", new=AsyncMock())
		cog = MagicMock()
		with patch.dict(os.environ, {"DEVELOPER" : "7", "SUPPORTGUILD" : "1"}) :
			await devtools.DevTools.announce.callback(cog, MagicMock(user=MagicMock(id=7)))
		invite.assert_not_awaited()


class TestDeclineId(PatchCase) :
	async def decline(self, reason, has_record=True) :
		member = MagicMock(id=5)
		self.patch(idreviewbuttons, "send_modal", new=AsyncMock(return_value=reason))
		self.patch(idreviewbuttons, "send_response", new=AsyncMock())
		records = self.patch(idreviewbuttons, "VerificationTransactions")
		if not has_record :
			records.return_value.get_id_info.return_value = None
		remove = self.patch(idcheck_module.IdCheck, "remove_idmessage", new=AsyncMock())
		dm = self.patch(idreviewbuttons, "send_dm", new=AsyncMock())
		view = idreviewbuttons.IdReviewButton()
		self.patch(view, "load_data", new=AsyncMock(return_value=member))
		message = MagicMock(delete=AsyncMock())
		await view.decline.callback(MagicMock(message=message))
		return dm, remove, message

	async def test_the_member_gets_the_reason(self) :
		dm, remove, message = await self.decline("The note is missing")
		self.assertTrue(dm.await_args.args[1].endswith("reason:\nThe note is missing"))
		remove.assert_awaited_once()

	async def test_a_member_without_an_id_record_can_be_declined(self) :
		dm, remove, message = await self.decline("The note is missing", has_record=False)
		dm.assert_awaited_once()
		remove.assert_not_awaited()
		message.delete.assert_awaited_once()

	async def test_a_closed_dialog_keeps_the_id(self) :
		dm, remove, message = await self.decline(None)
		dm.assert_not_awaited()
		remove.assert_not_awaited()
		message.delete.assert_not_awaited()


class TestLobbyPurgeDays(PatchCase) :
	async def test_less_than_a_day_is_refused(self) :
		send = self.patch(lobby_module, "send_response", new=AsyncMock())
		clean = self.patch(lobby_module, "clean_lobby", new=AsyncMock())
		confirm = self.patch(lobby_module, "confirmAction")
		for days in (0, -1) :
			await lobby_module.Lobby.lobby_purge.callback(MagicMock(), MagicMock(), MagicMock(value="full"), days)
		self.assertEqual(send.await_count, 2)
		confirm.assert_not_called()
		clean.assert_not_awaited()


class TestSendCheck(PatchCase) :
	def setUp(self) :
		for name in ("ConfigData", "LoggedMessageTransactions", "JoinHistoryTransactions") :
			self.patch(idcheck_module, name)
		self.respond = self.patch(idcheck_module, "send_response", new=AsyncMock())
		self.add = self.patch(idcheck_module.IdCheck, "add_check", new=AsyncMock())
		self.kick = self.patch(idcheck_module.IdCheck, "auto_kick", new=AsyncMock())
		self.interaction = MagicMock()
		self.interaction.guild.get_channel_or_thread.return_value.send = AsyncMock()

	async def test_underage_members_go_on_the_id_list(self) :
		await idcheck_module.IdCheck.send_check(self.interaction, MagicMock(), "underage", 15, "01/01/2011", id_check=True)
		self.add.assert_awaited_once()

	async def test_a_typo_does_not(self) :
		await idcheck_module.IdCheck.send_check(self.interaction, MagicMock(), "mismatch", 15, "01/01/2000")
		self.add.assert_not_awaited()

	async def test_minimum_age_for_id_verified_members(self) :
		ages_db = self.patch(idcheck_module, "AgeRoleTransactions")
		for minimum, stopped in ((21, True), (18, False), (None, False)) :
			with self.subTest(minimum=minimum) :
				self.respond.reset_mock()
				ages_db.return_value.get_minimum_age.return_value = minimum
				result = await idcheck_module.IdCheck.stop_below_minimum_age(self.interaction, "01/01/2008", 18)
				self.assertEqual(result, stopped)
				self.assertEqual(self.respond.await_count, int(stopped))


class TestIdVerifiedButtons(PatchCase) :
	async def test_too_young_for_this_server_is_not_approved(self) :
		self.patch(idcheck_module.IdCheck, "stop_below_minimum_age", new=AsyncMock(return_value=True))
		for module, view in ((verifybutton, verifybutton.VerifyButton), (reverifybutton, reverifybutton.ReVerifyButton)) :
			with self.subTest(view=view.__name__) :
				self.patch(module, "missing_verification_settings", return_value=[])
				self.patch(module, "ConfigData")
				self.patch(module, "VerificationTransactions")
				approve = self.patch(module.LobbyProcess, "approve_user", new=AsyncMock())
				button = MagicMock()
				button.get_user_data.return_value = ("01/01/2008", 18)
				interaction = MagicMock()
				self.assertTrue(await view.id_verified_check(button, interaction))
				approve.assert_not_awaited()


class TestReverifyCreate(unittest.TestCase) :
	def test_needs_manage_server(self) :
		permissions = discord.Permissions(send_messages=True)
		interaction = MagicMock(permissions=permissions)
		with self.assertRaises(discord.app_commands.MissingPermissions) :
			for check in reverify_module.Reverify.create.checks :
				if "has_permissions" in check.__qualname__ :
					check(interaction)


class TestAgeRoles(PatchCase) :
	async def change(self, **kwargs) :
		outgrown, current = MagicMock(id=1), MagicMock(id=2)
		outgrown.name, current.name = "18-20", "21+"
		values = {"VERIFICATION_ADD_ROLE" : {1 : {"MIN" : 18, "MAX" : 20}, 3 : {"MIN" : 21, "MAX" : 99},
		                                     2 : {"MIN" : 21, "MAX" : 99}}}
		config = self.patch(ageroles, "ConfigData").return_value
		config.get_key.side_effect = lambda guild_id, key, default=None : values.get(key, default)
		self.patch(ageroles, "Queue")
		self.patch(ageroles, "send_message", new=MagicMock())
		guild = MagicMock(get_role=lambda role_id : {1 : outgrown, 2 : current}.get(role_id))
		user = MagicMock(spec=discord.Member, roles=[outgrown], add_roles=AsyncMock(), remove_roles=AsyncMock())
		await ageroles.change_age_roles(guild, user, 25, **kwargs)
		return user, outgrown, current

	async def test_outgrown_roles_go_and_deleted_roles_are_skipped(self) :
		for reverify in (False, True) :
			with self.subTest(reverify=reverify) :
				user, outgrown, current = await self.change(remove=True, reverify=reverify)
				user.add_roles.assert_awaited_once_with(current, reason="Verification Successful!")
				user.remove_roles.assert_awaited_once_with(outgrown)

	async def test_nothing_is_removed_without_remove(self) :
		user, *_ = await self.change()
		user.remove_roles.assert_not_awaited()


class TestAgeRoleTask(PatchCase) :
	async def update(self, guilds, values) :
		config = self.patch(tasks_module, "ConfigData").return_value
		config.get_key_or_none.side_effect = lambda guild_id, key : values.get((guild_id, key))
		self.patch(tasks_module, "UserTransactions")
		self.patch(tasks_module, "Encryption").return_value.decrypt.return_value = "01/01/2000"
		self.patch(tasks_module, "Queue")
		notice = self.patch(tasks_module, "send_message", new=MagicMock())
		change = self.patch(tasks_module, "change_age_roles", new=MagicMock())
		cog = MagicMock()
		cog.bot.guilds = guilds
		cog.update_age_roles.current_loop = 1
		await tasks_module.Tasks.update_age_roles.coro(cog)
		return notice, [call.args[1] for call in change.call_args_list]

	async def test_servers_are_independent_and_the_lobby_is_skipped(self) :
		waiting, verified = MagicMock(roles=[MagicMock(id=77)]), MagicMock(roles=[MagicMock(id=5)])
		off, no_roles, ready = MagicMock(id=1), MagicMock(id=2), MagicMock(id=3, members=[waiting, verified])
		notice, changed = await self.update([off, no_roles, ready], {
			(2, "auto_update_age_roles") : "ENABLED",
			(3, "auto_update_age_roles") : "ENABLED",
			(3, "verification_remove_role") : [77],
		})
		self.assertEqual(changed, [verified])
		# Only the server that switched it on hears that it lacks roles.
		notice.assert_called_once()


class TestWhitelist(PatchCase) :
	def test_remove(self) :
		previous = os.getcwd()
		with tempfile.TemporaryDirectory() as folder :
			os.chdir(folder)
			try :
				Path("whitelist.json").write_text(json.dumps({"whitelist" : [5, 7]}))
				whitelist_file.remove_from_whitelist(5)
				whitelist_file.remove_from_whitelist(6)
				self.assertEqual(json.loads(Path("whitelist.json").read_text()), {"whitelist" : [7]})
			finally :
				os.chdir(previous)

	async def apply(self, reason) :
		self.patch(whitelist_command, "AccessControl").return_value.is_premium.return_value = True
		self.patch(whitelist_command, "send_modal", new=AsyncMock(return_value=reason))
		self.patch(whitelist_command, "send_response", new=AsyncMock())
		self.patch(whitelist_command, "ConfigData").return_value.get_channel = AsyncMock()
		send = self.patch(whitelist_command, "send_message", new=AsyncMock())
		guild = MagicMock(member_count=500, created_at=discord.utils.snowflake_time(1 << 50),
		                  mfa_level=discord.MFALevel.require_2fa, features=["COMMUNITY"])
		guild.name, guild.owner.name = "Server", "owner"
		with patch.dict(os.environ, {"SUPPORTGUILD" : "1"}) :
			await whitelist_command.whitelist.apply.callback(MagicMock(), MagicMock(guild=guild))
		return send

	async def test_apply_posts_the_reason(self) :
		send = await self.apply("We are an 18+ server")
		self.assertEqual(send.await_args.kwargs["embed"].description, "We are an 18+ server")

	async def test_apply_stops_on_a_closed_dialog(self) :
		(await self.apply(None)).assert_not_awaited()


class TestJoinRequirements(PatchCase) :
	def setUp(self) :
		self.patch(join_module, "ConfigData").return_value.get_toggle.return_value = True
		self.sleep = self.patch(join_module.asyncio, "sleep", new=AsyncMock())

	def checker(self, *statuses) :
		"""statuses are the cached member's (desktop, mobile, web) at each look."""
		cached = []
		for desktop, mobile, web in statuses :
			online = any(s != discord.Status.offline for s in (desktop, mobile, web))
			cached.append(SimpleNamespace(status=discord.Status.online if online else discord.Status.offline,
			                              desktop_status=desktop, mobile_status=mobile, web_status=web))
		guild = MagicMock(id=1)
		guild.get_member.side_effect = cached + [cached[-1]] * 10
		# What fetch_member gives: always offline.
		offline = discord.Status.offline
		member = MagicMock(id=5, guild=guild, status=offline, desktop_status=offline, mobile_status=offline, web_status=offline)
		return join_module.JoinRequirements(MagicMock(), member)

	async def test_an_online_member_passes_also_when_the_presence_is_late(self) :
		online, offline = discord.Status.online, discord.Status.offline
		checker = self.checker((offline, offline, offline), (online, offline, offline))
		self.assertFalse(await checker.check_require_active_presence())
		self.assertFalse(await checker.check_filter_web_only_accounts())
		self.sleep.assert_awaited_once()

	async def test_an_offline_member_fails(self) :
		offline = discord.Status.offline
		self.assertTrue(await self.checker((offline, offline, offline)).check_require_active_presence())

	async def test_web_only_is_seen(self) :
		online, offline = discord.Status.online, discord.Status.offline
		self.assertTrue(await self.checker((offline, offline, online)).check_filter_web_only_accounts())

	async def test_mutual_guilds_ignores_this_server(self) :
		offline = discord.Status.offline
		for others, failed in (([], True), ([MagicMock(id=2)], False)) :
			checker = self.checker((offline, offline, offline))
			checker.member.mutual_guilds = [checker.member.guild, *others]
			self.assertEqual(await checker.check_mutual_guilds(), failed)


class TestUserLeftStoresDob(PatchCase) :
	def setUp(self) :
		create_bot_database()
		self.uid = uidgenerator().create()
		self.gid = uidgenerator().create()

	def tearDown(self) :
		clear_bot_database()

	async def press(self) :
		self.patch(approvalbuttons, "ConfigData")
		self.patch(approvalbuttons.asyncio, "sleep", new=AsyncMock())
		self.log = self.patch(approvalbuttons.LobbyProcess, "age_log", new=AsyncMock())
		self.respond = self.patch(approvalbuttons, "send_response", new=AsyncMock())
		view = approvalbuttons.ApprovalButtons()
		self.patch(view, "load_data", new=AsyncMock(return_value=(MagicMock(id=self.uid, mention="@m"), "01/01/2000", 25)))
		guild = MagicMock(id=self.gid)
		guild.name = "Server"
		await view.add_to_db.callback(MagicMock(guild=guild, message=AsyncMock()))

	async def test_the_date_of_birth_is_stored(self) :
		await self.press()
		self.assertEqual(Encryption().decrypt(UserTransactions().get_user(self.uid).date_of_birth), "01/01/2000")
		self.assertTrue(AgeVerificationTransactions().verified_in(self.uid, self.gid))

	async def test_a_pending_removal_is_not_undone(self) :
		UserTransactions().add_user_full(self.uid, "02/02/1999", "Other")
		UserTransactions().soft_delete(self.uid, "Deleted By User (GDPR)")
		await self.press()
		self.log.assert_not_awaited()
		self.assertIsNotNone(UserTransactions().get_user(self.uid, deleted=True).deleted_at)


class TestSendResponse(PatchCase) :
	def interaction(self, answered=False, expired=False, guild=True) :
		interaction = MagicMock(guild=MagicMock(id=1) if guild else None)
		error = discord.InteractionResponded(MagicMock()) if answered else http_error(discord.NotFound) if expired else None
		interaction.response.send_message = AsyncMock(side_effect=error)
		interaction.followup.send = AsyncMock(side_effect=http_error(discord.NotFound) if expired else None)
		interaction.channel.send = AsyncMock()
		return interaction

	async def test_a_second_private_reply_is_a_private_followup(self) :
		interaction = self.interaction(answered=True)
		await responses.send_response(interaction, "dob: 01/01/2000", ephemeral=True)
		self.assertTrue(interaction.followup.send.await_args.kwargs["ephemeral"])
		interaction.channel.send.assert_not_awaited()

	async def test_only_public_or_dm_replies_fall_back_to_the_channel(self) :
		for ephemeral, guild, posted in ((True, True, False), (False, True, True), (True, False, True)) :
			with self.subTest(ephemeral=ephemeral, guild=guild) :
				interaction = self.interaction(expired=True, guild=guild)
				await responses.send_response(interaction, "hello", ephemeral=ephemeral)
				self.assertEqual(interaction.channel.send.await_count, int(posted))

	async def test_a_long_reply_is_split(self) :
		interaction = self.interaction()
		interaction.response.send_message.side_effect = [None, discord.InteractionResponded(MagicMock())]
		await responses.send_response(interaction, "a" * 2500, ephemeral=True, view="view")
		self.assertIs(interaction.response.send_message.await_args_list[0].kwargs["view"], discord.utils.MISSING)
		self.assertEqual(interaction.followup.send.await_args.args[0], "a" * 500)
		self.assertEqual(interaction.followup.send.await_args.kwargs["view"], "view")

	def test_nothing_uses_the_library_version(self) :
		for folder in ("api", "classes", "listeners", "modules", "views") :
			for path in (ROOT / folder).rglob("*.py") :
				for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) :
					if isinstance(node, ast.ImportFrom) and node.module == "discord_py_utilities.messages" :
						self.assertNotIn("send_response", [name.name for name in node.names], path)


class TestRemovalNotices(PatchCase) :
	async def test_one_failing_server_does_not_stop_the_rest(self) :
		config = self.patch(gdprremoval, "ConfigData").return_value
		config.get_key_int.return_value = 9
		self.patch(gdprremoval, "UserTransactions")
		self.patch(gdprremoval, "pending_removal_date")
		self.patch(gdprremoval, "send_response", new=AsyncMock())
		guilds = [MagicMock(id=i) for i in (1, 2, 3)]
		sent = []

		async def send(target, embed=None) :
			if target in (guilds[0].get_channel_or_thread.return_value, guilds[0].owner) :
				raise NoPermissionException("no permission")
			if target is guilds[1].get_channel_or_thread.return_value :
				raise http_error(discord.HTTPException, 500)
			sent.append(target)

		self.patch(gdprremoval, "send_message", new=send)
		view = gdprremoval.GDPRRemoval()
		self.patch(view, "disable_buttons", new=AsyncMock())
		self.patch(view, "delete_tracked_messages", new=AsyncMock(return_value=1))
		self.patch(view, "notice_guilds", return_value=guilds)
		await view.confirm.callback(MagicMock())
		self.assertEqual(sent, [guilds[1].owner, guilds[2].get_channel_or_thread.return_value])


class TestStaffChannels(unittest.IsolatedAsyncioTestCase) :
	async def create(self, existing=None) :
		guild = MagicMock(text_channels=[existing] if existing else [])
		category = MagicMock()
		category.create_text_channel = AsyncMock(return_value=MagicMock(edit=AsyncMock()))
		channel = await configsetup.ConfigSetup().create_staff_channel(guild, category, "lobby-log", "log")
		return guild, category, channel

	async def test_a_new_channel_is_hidden_whatever_the_category_allows(self) :
		guild, category, _ = await self.create()
		overwrites = category.create_text_channel.await_args.kwargs["overwrites"]
		self.assertIs(overwrites[guild.default_role].view_channel, False)
		self.assertIs(overwrites[guild.me].view_channel, True)

	async def test_an_existing_channel_is_hidden_only_when_public(self) :
		for public in (True, False) :
			with self.subTest(public=public) :
				existing = MagicMock(edit=AsyncMock(), set_permissions=AsyncMock())
				existing.name = "lobby-log"
				existing.permissions_for.return_value.view_channel = public
				guild, category, channel = await self.create(existing)
				self.assertIs(channel, existing)
				category.create_text_channel.assert_not_awaited()
				hidden = [c for c in existing.set_permissions.await_args_list if c.args[0] is guild.default_role]
				self.assertEqual([c.kwargs for c in hidden], [{"view_channel" : False}] if public else [])


class TestGuildJoin(unittest.TestCase) :
	def test_the_server_is_registered_once(self) :
		# A second add(guild.id, active=True) blanked the name and member count. Importing main would load the bot.
		tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
		join = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "on_guild_join")
		self.assertEqual(ast.unparse(join).count("ServerTransactions().add("), 1)


class TestLogInThread(PatchCase) :
	def thread(self, private, parent_members=()) :
		thread = MagicMock(spec=discord.Thread)
		thread.is_private.return_value = private
		thread.parent = MagicMock(members=list(parent_members))
		thread.fetch_members = AsyncMock(return_value=[SimpleNamespace(id=1), SimpleNamespace(id=2)])
		people = {1 : SimpleNamespace(id=1, bot=False)}
		thread.guild = MagicMock(get_member=people.get)
		return thread

	async def test_viewers(self) :
		parent = [SimpleNamespace(id=i, bot=False) for i in range(3)]
		self.assertEqual(await lobbyprocess.LobbyProcess.channel_viewers(self.thread(False, parent)), parent)
		private = await lobbyprocess.LobbyProcess.channel_viewers(self.thread(True, parent))
		self.assertEqual([member.id for member in private], [1])

	async def test_a_verification_is_logged(self) :
		self.patch(lobbyprocess, "ConfigData")
		self.patch(lobbyprocess, "check_whitelist", return_value=False)
		self.patch(lobbyprocess, "LoggedMessageTransactions")
		history = self.patch(lobbyprocess, "JoinHistoryTransactions")
		send = self.patch(lobbyprocess, "send_message", new=AsyncMock())
		guild = MagicMock()
		guild.get_channel_or_thread.return_value = self.thread(True)
		await lobbyprocess.LobbyProcess.log(MagicMock(), guild, 25, "01/01/2000", "staff", True)
		send.assert_awaited_once()
		stored, linked = history.return_value.update.call_args_list
		self.assertEqual(stored.args[2], JoinHistoryStatus.SUCCESS)
		self.assertIs(linked.kwargs["message_id"], send.return_value.id)


class TestMissingOwner(PatchCase) :
	async def test_the_blacklist_check_uses_the_owner_id(self) :
		configer = self.patch(blacklist, "Configer")
		configer.is_blacklisted = AsyncMock(return_value=False)
		configer.is_user_blacklisted = AsyncMock(return_value=False)
		self.assertFalse(await blacklist.blacklist_check(MagicMock(owner=None, owner_id=42), MagicMock()))
		configer.is_user_blacklisted.assert_awaited_once_with(42)

	async def test_a_failing_check_does_not_stop_the_sync(self) :
		self.patch(tasks_module, "blacklist_check", new=AsyncMock(side_effect=[RuntimeError("boom"), False]))
		servers = self.patch(tasks_module, "ServerTransactions").return_value
		servers.get_all.return_value = [1, 2]
		cog = MagicMock()
		cog.bot.guilds = [MagicMock(id=1), MagicMock(id=2)]
		try :
			await tasks_module.Tasks.check_active_servers.coro(cog)
		except TypeError :
			pass  # What comes after the servers awaits parts of the mocked cog.
		self.assertEqual([call.args[0] for call in servers.update.call_args_list][:2], [1, 2])


class TestReviewAfterRestart(PatchCase) :
	async def test_the_review_says_whether_it_is_a_reverification(self) :
		view = idreviewbuttons.IdReviewButton()  # As main.py registers it: one view for every review.
		self.patch(view, "load_data", new=AsyncMock(return_value=MagicMock(id=5)))
		plain, reverify = discord.Embed(), discord.Embed().add_field(name="Reverify", value="true")
		for embed, expected in ((reverify, True), (plain, False)) :
			with self.subTest(reverify=expected) :
				interaction = MagicMock(message=MagicMock(embeds=[embed]))
				interaction.response.send_modal = AsyncMock()
				await view.idconfirm.callback(interaction)
				self.assertEqual(interaction.response.send_modal.await_args.args[0].reverify, expected)


class TestIdSubmitDestination(PatchCase) :
	async def test_the_id_goes_to_the_channel_for_who_asked(self) :
		upload = MagicMock(attachments=[MagicMock(size=10, to_file=AsyncMock())])
		self.patch(idsubmitbutton, "await_message", new=AsyncMock(return_value=upload))
		for name in ("send_response", "send_message", "attach_withdraw_button") :
			self.patch(idsubmitbutton, name, new=AsyncMock())
		self.patch(idsubmitbutton, "VerificationTransactions").return_value.get_id_info.return_value = None
		channels = {"approval_channel" : MagicMock(send=AsyncMock()), "verification_failure_log" : MagicMock(send=AsyncMock())}
		self.patch(idsubmitbutton, "ConfigData").return_value.get_key_int_or_zero.side_effect = lambda _, key : key
		view = idsubmitbutton.IdSubmitButton()
		own, staff = discord.Embed(), discord.Embed().add_field(name="ID Check", value="reason")
		for embed, used, unused in ((own, "approval_channel", "verification_failure_log"),
		                            (staff, "verification_failure_log", "approval_channel")) :
			with self.subTest(channel=used) :
				for channel in channels.values() :
					channel.send.reset_mock()
				interaction = MagicMock(message=MagicMock(embeds=[embed.set_footer(text="1")], edit=AsyncMock()))
				interaction.response.defer = AsyncMock()
				guild = interaction.client.get_guild.return_value
				guild.members = [interaction.user]
				guild.get_channel_or_thread.side_effect = channels.get
				await view.idverify.callback(interaction)
				channels[used].send.assert_awaited_once()
				channels[unused].send.assert_not_awaited()

	def test_the_message_says_who_asked_after_a_restart(self) :
		view = idsubmitbutton.IdSubmitButton()
		own, staff = discord.Embed(), discord.Embed().add_field(name="ID Check", value="reason")
		self.assertTrue(view.requested_by_member(MagicMock(embeds=[own])))
		self.assertFalse(view.requested_by_member(MagicMock(embeds=[staff])))


if __name__ == '__main__' :
	unittest.main()
