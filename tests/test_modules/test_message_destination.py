import asyncio
import importlib.util
import os
import unittest
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import sqlalchemy as sa

import classes.helpers as helpers
import listeners.LobbyListeners as lobby_listeners
import modules.Config as config_module
from classes import lobbyprocess, messagedestination, templating
from classes.verification import reminders
from databases.current import clear_bot_database, create_bot_database, engine
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ConfigTransactions import ConfigTransactions
from resources.data import IDVerificationMessage
from resources.data.config_variables import DEFAULT_MESSAGES, DISCORD_MESSAGE_LIMIT, MAX_ID_INSTRUCTIONS_LENGTH, \
	MessageDestination

GUILD_ID = 321
# The repo's alembic folder isn't a package (and the name is taken by the alembic library), so load the file itself.
_spec = importlib.util.spec_from_file_location(
	"message_templates_migration",
	os.path.join(os.path.dirname(__file__), "..", "..", "alembic", "versions", "a7c3e9f1d2b4_message_templates.py"))
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)


def fake_config(values: dict, toggles: set = frozenset()) :
	"""A ConfigData stand-in: values by upper-case key, and the toggles that read as enabled."""
	config = MagicMock()
	config.get_key_or_none.side_effect = lambda guild_id, key : values.get(key.upper())
	config.get_key.side_effect = lambda guild_id, key, default=None : values.get(key.upper(), default)
	config.get_toggle.side_effect = lambda guild_id, key, *args, default="DISABLED" : key.upper() in toggles or default == "ENABLED"
	config.get_key_int_or_zero.return_value = 5
	return config


@contextmanager
def using_config(config) :
	"""Every module that reads the config, including templating's lazy imports, gets the stand-in."""
	with ExitStack() as stack :
		for target in (helpers, lobbyprocess, lobby_listeners, messagedestination, IDVerificationMessage) :
			stack.enter_context(patch.object(target, "ConfigData", return_value=config))
		stack.enter_context(patch("databases.transactions.ConfigData.ConfigData", return_value=config))
		yield


def fake_guild(name="Test Server") :
	guild = MagicMock(id=GUILD_ID, member_count=42)
	guild.name = name
	lobby = MagicMock(jump_url="https://discord.com/channels/321/5", mention="<#5>")
	lobby.name = "lobby"
	guild.get_channel_or_thread.return_value = lobby
	return guild, lobby


def fake_member(guild) :
	member = MagicMock(id=7, mention="<@7>", guild=guild)
	member.name = "newbie"
	return member


class TestRender(unittest.TestCase) :
	def test_fills_in_known_placeholders(self) :
		self.assertEqual(templating.render("Hi {user}, welcome to {server}!", {"user" : "<@1>", "server" : "Cats"}),
		                 "Hi <@1>, welcome to Cats!")

	def test_leaves_unknown_and_unsafe_braces_alone(self) :
		text = "{rules} {0.__class__} { user } {"
		self.assertEqual(templating.render(text, {"user" : "x"}), text)

	def test_only_calls_lazy_values_that_are_used(self) :
		expensive = MagicMock(return_value="18")
		self.assertEqual(templating.render("{user}", {"user" : "a", "min_age" : expensive}), "a")
		expensive.assert_not_called()
		self.assertEqual(templating.render("{min_age} {min_age}", {"min_age" : expensive}), "18 18")
		expensive.assert_called_once()

	def test_member_context_uses_names_in_dms(self) :
		guild, lobby = fake_guild()
		member = fake_member(guild)
		with using_config(fake_config({})) :
			self.assertEqual(templating.render("{lobby}", templating.member_context(member, guild)), "<#5>")
			self.assertEqual(templating.render("{lobby} {user_name} {member_count}",
			                                   templating.member_context(member, guild, dm=True)), "#lobby newbie 42")

	def test_fit_trims_with_an_ellipsis(self) :
		self.assertEqual(templating.fit("abcdef", 4), "abc…")
		self.assertEqual(templating.fit("abc", 4), "abc")

	def test_stored_message_falls_back_to_the_default(self) :
		with using_config(fake_config({"SERVER_LEAVE_MESSAGE" : "  "})) :
			self.assertEqual(templating.stored_message(GUILD_ID, "server_leave_message"),
			                 DEFAULT_MESSAGES["server_leave_message"])


class TestGetDestination(unittest.TestCase) :
	def destination(self, stored) :
		with using_config(fake_config({"SERVER_JOIN_MESSAGE_DESTINATION" : stored})) :
			return messagedestination.get_destination(GUILD_ID, "server_join_message")

	def test_defaults_to_the_channel(self) :
		self.assertEqual(self.destination(None), MessageDestination.CHANNEL)

	def test_reads_dm_and_both_in_any_case(self) :
		self.assertEqual(self.destination("dm"), MessageDestination.DM)
		self.assertEqual(self.destination(" Both "), MessageDestination.BOTH)

	def test_anything_else_is_the_channel(self) :
		self.assertEqual(self.destination("SOMEWHERE"), MessageDestination.CHANNEL)
		self.assertEqual(self.destination(["DM"]), MessageDestination.CHANNEL)


class TestSendDm(unittest.TestCase) :
	def test_reports_a_closed_dm(self) :
		# send_message returns None when error_mode="ignore" swallows Forbidden.
		with patch.object(messagedestination, "send_message", AsyncMock(return_value=None)) :
			self.assertFalse(asyncio.run(messagedestination.send_dm(MagicMock(), "hi")))

	def test_reports_a_delivered_dm(self) :
		with patch.object(messagedestination, "send_message", AsyncMock(return_value=MagicMock())) :
			self.assertTrue(asyncio.run(messagedestination.send_dm(MagicMock(), "hi")))


class TestJoinMessage(unittest.TestCase) :
	def run_welcome(self, destination, dm_delivered=True, message="Welcome {user}! Read the rules in {lobby}.") :
		guild, lobby = fake_guild()
		member = fake_member(guild)
		config = fake_config({"SEND_JOIN_MESSAGE" : "enabled", "SERVER_JOIN_MESSAGE" : message,
		                      "SERVER_JOIN_MESSAGE_DESTINATION" : destination})
		send, dm = AsyncMock(), AsyncMock(return_value=dm_delivered)
		with using_config(config), \
				patch.object(helpers, "JoinHistoryTransactions"), \
				patch.object(helpers, "add_join_roles", AsyncMock()), \
				patch.object(helpers, "check_missing_channel_permissions", return_value=[]), \
				patch.object(helpers, "send_message", send), \
				patch.object(helpers, "send_dm", dm) :
			asyncio.run(helpers.welcome_user(member))
		return send, dm, lobby

	def test_channel_mode_posts_the_rendered_message_in_the_lobby(self) :
		send, dm, lobby = self.run_welcome(None)
		dm.assert_not_awaited()
		self.assertIs(send.await_args.args[0], lobby)
		# No fixed opening any more: the stored text is the whole message.
		self.assertTrue(send.await_args.args[1].startswith("Welcome <@7>! Read the rules in <#5>."))

	def test_dm_mode_links_to_the_lobby_instead_of_posting(self) :
		send, dm, lobby = self.run_welcome("DM")
		send.assert_not_awaited()
		text = dm.await_args.args[1]
		self.assertIn("Read the rules in #lobby.", text)
		self.assertIn("Sent from **Test Server**", text)
		self.assertEqual(dm.await_args.kwargs["view"].children[0].url, lobby.jump_url)

	def test_closed_dms_fall_back_to_the_lobby(self) :
		send, dm, lobby = self.run_welcome("DM", dm_delivered=False)
		dm.assert_awaited_once()
		self.assertIs(send.await_args.args[0], lobby)

	def test_both_sends_a_dm_and_posts_in_the_lobby(self) :
		send, dm, lobby = self.run_welcome("BOTH")
		dm.assert_awaited_once()
		self.assertIs(send.await_args.args[0], lobby)

	def test_a_long_message_fits_in_one_message_with_the_privacy_notice(self) :
		send, dm, lobby = self.run_welcome(None, message="{server}" * 400)
		text = send.await_args.args[1]
		self.assertLessEqual(len(text), DISCORD_MESSAGE_LIMIT)
		self.assertIn("GDPR AND INFORMATION USE DISCLOSURE", text)


class TestVerificationCompletedMessage(unittest.TestCase) :
	def run_welcome(self, destination, toggles=frozenset({"SEND_VERIFICATION_COMPLETED_MESSAGE"}), message=None) :
		guild, channel = fake_guild()
		user = fake_member(guild)
		config = fake_config({"VERIFICATION_COMPLETED_MESSAGE" : message,
		                      "VERIFICATION_COMPLETED_MESSAGE_DESTINATION" : destination}, toggles)
		config.get_channel_id.return_value = 55
		send, dm = AsyncMock(), AsyncMock(return_value=True)
		with using_config(config), \
				patch.object(lobbyprocess, "send_message", send), \
				patch.object(lobbyprocess, "send_dm", dm) :
			asyncio.run(lobbyprocess.LobbyProcess.welcome(user, guild))
		return send, dm

	def test_channel_mode_posts_in_the_channel(self) :
		send, dm = self.run_welcome(None, message="Welcome to {server} {user}! Enjoy.")
		dm.assert_not_awaited()
		self.assertEqual(send.await_args.args[1], "Welcome to Test Server <@7>! Enjoy.")

	def test_an_unset_message_uses_the_default(self) :
		send, dm = self.run_welcome(None)
		self.assertEqual(send.await_args.args[1], "Welcome to Test Server <@7>!")

	def test_dm_mode_sends_only_a_dm(self) :
		send, dm = self.run_welcome("DM")
		send.assert_not_awaited()
		self.assertIn("Sent from **Test Server**", dm.await_args.args[1])

	def test_both_sends_both(self) :
		send, dm = self.run_welcome("BOTH")
		send.assert_awaited_once()
		dm.assert_awaited_once()

	def test_nothing_is_sent_while_the_message_is_off(self) :
		send, dm = self.run_welcome("BOTH", toggles=set())
		send.assert_not_awaited()
		dm.assert_not_awaited()


class TestLeaveMessage(unittest.TestCase) :
	def run_leave(self, destination, dm_delivered=True) :
		guild, _ = fake_guild()
		member = fake_member(guild)
		member.name = "leaver"
		channel = MagicMock()
		config = fake_config({"SERVER_LEAVE_MESSAGE" : "Bye {user_name}!", "SERVER_LEAVE_MESSAGE_DESTINATION" : destination},
		                     {"SEND_LEAVE_MESSAGE"})
		config.get_channel = AsyncMock(return_value=channel)
		send, dm = AsyncMock(), AsyncMock(return_value=dm_delivered)
		with using_config(config), \
				patch.object(lobby_listeners, "send_message", send), \
				patch.object(lobby_listeners, "send_dm", dm) :
			asyncio.run(lobby_listeners.LobbyListeners(MagicMock()).on_member_remove(member))
		return send, dm, channel

	def test_channel_mode_puts_the_message_in_the_leave_log(self) :
		send, dm, channel = self.run_leave(None)
		dm.assert_not_awaited()
		self.assertEqual(send.await_args.args, (channel, "leaver (7) has left! Bye leaver!"))

	def test_dm_mode_sends_the_message_to_the_member_and_still_logs(self) :
		send, dm, channel = self.run_leave("DM")
		self.assertTrue(dm.await_args.args[1].startswith("Bye leaver!"))
		log = send.await_args.args[1]
		self.assertNotIn("Bye", log)
		self.assertIn("sent to them by DM", log)

	def test_both_logs_the_message_and_sends_it(self) :
		send, dm, channel = self.run_leave("BOTH")
		self.assertIn("Bye leaver!", send.await_args.args[1])
		self.assertIn("sent to them by DM", send.await_args.args[1])

	def test_dm_mode_logs_an_undelivered_dm(self) :
		send, dm, channel = self.run_leave("DM", dm_delivered=False)
		self.assertIn("couldn't be sent", send.await_args.args[1])


class TestIdVerificationMessage(unittest.TestCase) :
	def message(self, values, member=None) :
		guild, _ = fake_guild("Cats and Dogs")
		interaction = MagicMock(guild=guild, user=fake_member(guild))
		with using_config(fake_config(values)) :
			return IDVerificationMessage.create_message(interaction, min_age=18, member=member)

	def test_no_section_without_instructions(self) :
		self.assertNotIn("Instructions from", self.message({}))
		self.assertNotIn("Instructions from", self.message({"ID_VERIFICATION_MESSAGE" : "   "}))

	def test_adds_the_servers_instructions_before_the_privacy_promise(self) :
		text = self.message({"ID_VERIFICATION_MESSAGE" : "Hold your ID next to your face, {user_name}."})
		self.assertIn("### Instructions from Cats and Dogs\nHold your ID next to your face, newbie.", text)
		self.assertLess(text.index("Hold your ID"), text.index("maximum of 7 days"))

	def test_placeholders_name_the_member_staff_asked_not_the_staff_member(self) :
		guild, _ = fake_guild()
		target = MagicMock(mention="<@99>")
		target.name = "target"
		text = self.message({"ID_VERIFICATION_MESSAGE" : "Hi {user_name}"}, member=target)
		self.assertIn("Hi target", text)

	def test_long_instructions_are_trimmed_to_fit_the_embed(self) :
		text = self.message({"ID_VERIFICATION_MESSAGE" : "x" * (MAX_ID_INSTRUCTIONS_LENGTH + 500)})
		self.assertIn("x" * (MAX_ID_INSTRUCTIONS_LENGTH - 1) + "…", text)
		self.assertLessEqual(len(text), 4096)

	def test_note_code_defaults_to_the_first_word_and_year(self) :
		year = templating.datetime.now().strftime("%Y")
		self.assertIn(f"`Cats{year}`", self.message({}))

	def test_note_code_can_be_changed_and_stays_inline(self) :
		self.assertIn("`ID-CATS 2026 x`", self.message({"ID_NOTE_CODE" : "ID-CATS\n2026 `x`"}))
		year = templating.datetime.now().strftime("%Y")
		self.assertIn(f"`{year}-Cats`", self.message({"ID_NOTE_CODE" : "{year}-{server_word}"}))


class TestOtherEditableMessages(unittest.TestCase) :
	def test_reminder_uses_the_servers_text(self) :
		guild, _ = fake_guild()
		member = fake_member(guild)
		member.send = AsyncMock()
		with using_config(fake_config({"VERIFICATION_REMINDER_MESSAGE" : "Hey {user_name}, finish up!"})) :
			asyncio.run(reminders.send_reminder(member, "https://example.test/link"))
		text = member.send.await_args.args[0]
		self.assertTrue(text.startswith("Hey newbie, finish up!"))
		self.assertIn("Sent from **Test Server**", text)

	def test_reminder_default_names_the_server(self) :
		guild, _ = fake_guild()
		member = fake_member(guild)
		member.send = AsyncMock()
		with using_config(fake_config({})) :
			asyncio.run(reminders.send_reminder(member, "https://example.test/link"))
		self.assertIn("**Test Server** but didn't finish", member.send.await_args.args[0])

	def test_denial_reasons_take_every_placeholder(self) :
		from classes.denialreasons import fill_placeholders
		guild, _ = fake_guild()
		member = fake_member(guild)
		with using_config(fake_config({})) :
			self.assertEqual(fill_placeholders("{user} {user_name} {server} {lobby}", member, guild),
			                 "<@7> newbie Test Server #lobby")


class TestMessageDestinationCommand(unittest.TestCase) :
	"""Runs against the test database, so the stored row and the cache are both checked."""

	def setUp(self) :
		from databases.Generators.guildgenerator import guildgenerator
		create_bot_database()
		self.guild = guildgenerator().create().guild
		ConfigData().load_guild(self.guild)

	def tearDown(self) :
		clear_bot_database()

	def run_command(self, message, destination) :
		interaction = MagicMock()
		interaction.guild.id = self.guild
		respond = AsyncMock()
		with patch.object(config_module, "send_response", respond), patch.object(config_module, "Queue"), \
				patch.object(config_module, "ConfigUtils") :
			asyncio.run(config_module.Config.message_destination.callback(
				MagicMock(), interaction, SimpleNamespace(value=message), SimpleNamespace(value=destination)))
		return respond.await_args.args[1]

	def test_dm_is_stored_and_read_back(self) :
		reply = self.run_command("verification_completed_message", MessageDestination.DM)
		self.assertIn("DMs", reply)
		self.assertEqual(messagedestination.get_destination(self.guild, "verification_completed_message"),
		                 MessageDestination.DM)

	def test_both_is_stored_and_read_back(self) :
		reply = self.run_command("server_leave_message", MessageDestination.BOTH)
		self.assertIn("its channel and the member's DMs", reply)
		self.assertTrue(messagedestination.sends_to_dm(self.guild, "server_leave_message"))
		self.assertTrue(messagedestination.sends_to_channel(self.guild, "server_leave_message"))

	def test_channel_removes_the_row(self) :
		self.run_command("server_leave_message", MessageDestination.DM)
		self.run_command("server_leave_message", MessageDestination.CHANNEL)
		self.assertFalse(ConfigTransactions().config_unique_get(self.guild, "SERVER_LEAVE_MESSAGE_DESTINATION"))
		self.assertFalse(messagedestination.sends_to_dm(self.guild, "server_leave_message"))

	def test_join_dm_reminds_staff_to_post_a_verify_button(self) :
		self.assertIn("/lobby button", self.run_command("server_join_message", MessageDestination.DM))


class TestConfigUniqueRemove(unittest.TestCase) :
	def setUp(self) :
		from databases.Generators.guildgenerator import guildgenerator
		create_bot_database()
		self.guild = guildgenerator().create().guild

	def tearDown(self) :
		clear_bot_database()

	def test_a_lower_case_key_removes_the_stored_row_and_the_cached_value(self) :
		# /config messages remove passes the choice value, which is lower case.
		ConfigTransactions().config_unique_add(self.guild, "server_join_message", "Hello")
		self.assertEqual(ConfigData().get_key_or_none(self.guild, "server_join_message"), "Hello")

		self.assertIsNone(ConfigTransactions().config_unique_remove(self.guild, "server_join_message"))

		self.assertFalse(ConfigTransactions().config_unique_get(self.guild, "SERVER_JOIN_MESSAGE"))
		self.assertIsNone(ConfigData().get_key_or_none(self.guild, "server_join_message"))


class TestMessageTemplatesMigration(unittest.TestCase) :
	"""Runs the migration's data change on the test database."""

	def setUp(self) :
		from databases.Generators.guildgenerator import guildgenerator
		create_bot_database()
		self.guilds = [guildgenerator().create().guild for _ in range(3)]

	def tearDown(self) :
		clear_bot_database()

	def rows(self, conn, guild) -> dict :
		table = migration.config
		return dict(conn.execute(sa.select(table.c.key, table.c.value).where(table.c.guild == guild)).all())

	def seed(self, conn, guild, values: dict) :
		table = migration.config
		conn.execute(table.delete().where(table.c.guild == guild))
		for key, value in values.items() :
			conn.execute(table.insert().values(guild=guild, key=key, value=value))

	def test_upgrade_and_downgrade(self) :
		both, dm_only, untouched = self.guilds
		with engine.begin() as conn :
			self.seed(conn, both, {"SERVER_JOIN_MESSAGE" : "Read the rules.", "DM_VERIFICATION_COMPLETED_MESSAGE" : "ENABLED",
			                       "SEND_VERIFICATION_COMPLETED_MESSAGE" : "ENABLED"})
			self.seed(conn, dm_only, {"VERIFICATION_COMPLETED_MESSAGE" : "Have fun!",
			                          "DM_VERIFICATION_COMPLETED_MESSAGE" : "ENABLED",
			                          "SEND_VERIFICATION_COMPLETED_MESSAGE" : "DISABLED"})
			self.seed(conn, untouched, {"DM_VERIFICATION_COMPLETED_MESSAGE" : "DISABLED"})

			migration.upgrade_messages(conn)

			self.assertEqual(self.rows(conn, both), {"SERVER_JOIN_MESSAGE" : "Welcome {user}! Read the rules.",
			                                         "SEND_VERIFICATION_COMPLETED_MESSAGE" : "ENABLED",
			                                         "VERIFICATION_COMPLETED_MESSAGE_DESTINATION" : "BOTH"})
			self.assertEqual(self.rows(conn, dm_only), {"VERIFICATION_COMPLETED_MESSAGE" : "Welcome to {server} {user}! Have fun!",
			                                            "SEND_VERIFICATION_COMPLETED_MESSAGE" : "ENABLED",
			                                            "VERIFICATION_COMPLETED_MESSAGE_DESTINATION" : "DM"})
			self.assertEqual(self.rows(conn, untouched), {})

			migration.downgrade_messages(conn)

			self.assertEqual(self.rows(conn, both), {"SERVER_JOIN_MESSAGE" : "Read the rules.",
			                                         "SEND_VERIFICATION_COMPLETED_MESSAGE" : "ENABLED",
			                                         "DM_VERIFICATION_COMPLETED_MESSAGE" : "ENABLED"})
			self.assertEqual(self.rows(conn, dm_only), {"VERIFICATION_COMPLETED_MESSAGE" : "Have fun!",
			                                            "SEND_VERIFICATION_COMPLETED_MESSAGE" : "DISABLED",
			                                            "DM_VERIFICATION_COMPLETED_MESSAGE" : "ENABLED"})


if __name__ == "__main__" :
	unittest.main()
