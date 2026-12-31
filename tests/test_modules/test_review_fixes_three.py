"""Regressions for the third review round of 2026-12-31: updating, fresh installs, setup and the help menu."""
import importlib.util
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import sqlalchemy as sa
from alembic.config import Config as AlembicConfig
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy_utils import create_database, database_exists, drop_database

import classes.configsetup as configsetup
import modules.Config as config_module
from classes.configsetup import ConfigSetup
from databases.current import DB, create_bot_database, engine
from resources.data.config_variables import MAX_MESSAGE_LENGTH, REQUIRED_CHANNEL_KEYS, REQUIRED_ROLE_KEYS
from views.v2 import HelpLayout as help_module, OnboardingLayout as onboarding_module, links

ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = "https://github.com/wolfricoz/ageverifier"


def find_bash() -> str | None :
	"""Git's own bash on Windows, where the bash on PATH can be WSL's."""
	git = shutil.which("git")
	if os.name != "nt" or git is None :
		return shutil.which("bash") if git else None
	return next((str(parent / "bin" / "bash.exe") for parent in Path(git).parents
	             if (parent / "bin" / "bash.exe").exists()), None)


BASH = find_bash()


@unittest.skipIf(BASH is None, "needs git and bash")
class TestUpdateScript(unittest.TestCase) :
	"""Runs update.sh on throwaway repositories; every program it starts apart from git is a stand-in."""

	def setUp(self) :
		folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
		self.addCleanup(folder.cleanup)
		self.folder = Path(folder.name)
		self.upstream, self.server = self.folder / "upstream", self.folder / "server"
		self.env = os.environ | {
			"GIT_CONFIG_GLOBAL" : os.devnull, "GIT_CONFIG_NOSYSTEM" : "1", "GIT_CONFIG_COUNT" : "3",
			# The script's own address leads to the local repository, so nothing goes over the network.
			"GIT_CONFIG_KEY_0" : f"url.{self.upstream.as_posix()}.insteadOf", "GIT_CONFIG_VALUE_0" : UPSTREAM,
			"GIT_CONFIG_KEY_1" : "user.name", "GIT_CONFIG_VALUE_1" : "test",
			"GIT_CONFIG_KEY_2" : "user.email", "GIT_CONFIG_VALUE_2" : "test@example.com",
		}
		self.upstream.mkdir()
		self.git(self.upstream, "init", "-q", "-b", "master")
		script = (ROOT / "update.sh").read_bytes().replace(b"\r\n", b"\n")
		(self.upstream / "update.sh").write_bytes(script)
		(self.upstream / ".gitignore").write_text("venv\n.update-pending\nran.log\n")
		self.commit(self.upstream, "one")
		self.git(self.folder, "clone", "-q", str(self.upstream), str(self.server))
		(self.server / "venv" / "bin").mkdir(parents=True)
		(self.server / "venv" / "bin" / "activate").write_bytes(
			b"for name in pip python alembic sudo; do eval \"$name() { echo $name >> ran.log; }\"; done\n")

	def git(self, where, *arguments) -> str :
		return subprocess.run(["git", *arguments], cwd=where, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

	def commit(self, where, text) :
		(where / "bot.py").write_text(text + "\n")
		self.git(where, "add", "-A")
		self.git(where, "commit", "-qm", text)

	def update(self) -> subprocess.CompletedProcess :
		return subprocess.run([BASH, "update.sh"], cwd=self.server, env=self.env, capture_output=True, text=True, timeout=60)

	def assert_nothing_changed(self, done, text, head) :
		self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
		self.assertFalse((self.server / "ran.log").exists(), "nothing may be installed, migrated or restarted")
		self.assertFalse((self.server / ".update-pending").exists())
		self.assertEqual((self.server / "bot.py").read_text(), text + "\n")
		self.assertEqual(self.git(self.server, "rev-parse", "HEAD"), head)

	def test_an_update_restarts_the_bot(self) :
		self.commit(self.upstream, "two")
		done = self.update()
		self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
		self.assertEqual((self.server / "ran.log").read_text().split(), ["pip", "python", "alembic", "sudo"])
		self.assertEqual((self.server / "bot.py").read_text(), "two\n")

	def test_no_update_restarts_nothing(self) :
		done = self.update()
		self.assertEqual(done.returncode, 0)
		self.assertIn("No updates found", done.stdout)
		self.assertFalse((self.server / "ran.log").exists())

	def test_a_failed_download_is_not_called_up_to_date(self) :
		head = self.git(self.server, "rev-parse", "HEAD")
		self.env["GIT_CONFIG_KEY_0"] = f"url.{(self.folder / 'gone').as_posix()}.insteadOf"
		done = self.update()
		self.assert_nothing_changed(done, "one", head)
		self.assertNotIn("No updates found", done.stdout)

	def test_a_clash_with_a_local_commit_goes_back(self) :
		self.commit(self.server, "mine")
		head = self.git(self.server, "rev-parse", "HEAD")
		self.commit(self.upstream, "two")
		self.assert_nothing_changed(self.update(), "mine", head)

	def test_a_clash_with_a_local_edit_goes_back_and_keeps_the_edit(self) :
		head = self.git(self.server, "rev-parse", "HEAD")
		(self.server / "bot.py").write_text("edited\n")
		self.commit(self.upstream, "two")
		done = self.update()
		self.assert_nothing_changed(done, "edited", head)
		self.assertIn("bot.py", done.stdout)
		self.assertEqual(self.git(self.server, "stash", "list"), "")

	def test_a_rebase_someone_is_working_on_is_left_alone(self) :
		self.commit(self.server, "mine")
		self.commit(self.upstream, "two")
		subprocess.run(["git", "pull", "--rebase", UPSTREAM], cwd=self.server, env=self.env, capture_output=True)
		self.assertEqual(self.update().returncode, 1)
		self.assertTrue((self.server / ".git" / "rebase-merge").exists())


class TestFreshInstall(unittest.TestCase) :
	"""An empty database, once through the bot's start-up and once through the migrations."""

	def setUp(self) :
		self.name = f"rmrtest_{uuid.uuid4().hex[:8]}_test"
		self.url = f"{DB}/{self.name}"
		create_database(self.url)
		self.addCleanup(lambda : drop_database(self.url) if database_exists(self.url) else None)

	def run_python(self, *arguments) :
		done = subprocess.run([sys.executable, *arguments], cwd=ROOT, capture_output=True, text=True, timeout=60,
		                      env=os.environ | {"TEST" : "true", "TEST_DB_NAME" : self.name, "SENTRY_DSN" : "",
		                                        "PYTHONPATH" : str(ROOT)})
		self.assertEqual(done.returncode, 0, done.stderr[-2000 :])

	def assert_complete(self) :
		fresh = sa.create_engine(self.url, poolclass=sa.NullPool)
		with fresh.connect() as connection :
			self.assertEqual(connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalars().all(),
			                 ScriptDirectory(str(ROOT / "alembic")).get_heads())
			self.assertTrue(sa.inspect(connection).has_table("config"))

	def test_starting_the_bot(self) :
		self.run_python("-c", "import main")
		self.assert_complete()
		# The next update has nothing to migrate, and must not fail on it.
		self.run_python("-m", "alembic", "upgrade", "head")

	def test_migrating_first(self) :
		self.run_python("-m", "alembic", "upgrade", "head")
		self.assert_complete()


class TestMigrations(unittest.TestCase) :
	def test_there_is_one_head(self) :
		self.assertEqual(len(ScriptDirectory(str(ROOT / "alembic")).get_heads()), 1)

	def test_the_config_value_is_widened_but_never_shrunk(self) :
		create_bot_database()
		path = ROOT / "alembic" / "versions" / "f7a1c3e8b924_widen_config_value.py"
		spec = importlib.util.spec_from_file_location("widen_config_value", path)
		migration = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(migration)
		for before, after in (("VARCHAR(1980)", 10000), ("VARCHAR(20000)", 20000), ("TEXT", None)) :
			with self.subTest(before=before), engine.connect() as connection :
				connection.execute(sa.text(f"ALTER TABLE config ALTER COLUMN value TYPE {before}"))
				with Operations.context(MigrationContext.configure(connection)) :
					migration.upgrade()
				value = next(c for c in sa.inspect(connection).get_columns("config") if c["name"] == "value")
				self.assertEqual(getattr(value["type"], "length", None), after)
				connection.rollback()

	def test_migrating_inside_the_bot_keeps_its_logging(self) :
		from alembic import command
		create_bot_database()
		root, handler = logging.getLogger(), logging.NullHandler()
		root.addHandler(handler)
		self.addCleanup(root.removeHandler, handler)
		config = AlembicConfig(str(ROOT / "alembic.ini"))
		config.set_main_option("script_location", str(ROOT / "alembic"))
		config.attributes["configure_logging"] = False
		command.current(config)
		self.assertIn(handler, root.handlers)
		self.assertFalse(logging.getLogger("discord").disabled)
		self.assertIn('attributes["configure_logging"] = False', (ROOT / "modules" / "DevTools.py").read_text(encoding="utf-8"))


class PatchCase(unittest.IsolatedAsyncioTestCase) :
	def patch(self, target, name, *args, **kwargs) :
		patcher = patch.object(target, name, *args, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()


class TestConfigView(PatchCase) :
	async def test_each_server_gets_its_own_file(self) :
		self.patch(config_module, "ConfigData").return_value.get_key_or_none.side_effect = lambda guild, key : f"value-{guild}"
		sent = []
		for guild_id in (1, 2) :
			interaction = MagicMock()
			interaction.guild.id, interaction.guild.name = guild_id, f"Server {guild_id} 👋"
			interaction.response.defer = AsyncMock()
			interaction.followup.send = AsyncMock(side_effect=lambda text, file : sent.append(file))
			await config_module.Config.view.callback(MagicMock(), interaction)
		# Read only now, after both ran: that is when the shared file held the other server's settings.
		first, second = (file.fp.read().decode() for file in sent)
		self.assertIn("Server 1 👋", first)
		self.assertIn("value-1", first)
		self.assertNotIn("value-2", first)
		self.assertIn("value-2", second)
		self.assertEqual(sent[0].filename, "config.txt")


class TestManualSetupMessages(PatchCase) :
	async def test_a_message_that_is_too_long_is_asked_again(self) :
		stored = {}
		self.patch(configsetup, "ConfigTransactions").return_value.config_unique_add.side_effect = \
			lambda guild, key, value, overwrite : stored.update({key : value})
		self.patch(configsetup, "Queue")
		self.patch(configsetup, "ConfigUtils")
		setup = ConfigSetup()
		self.patch(setup, "choose_verification_method", new=AsyncMock(return_value=True))
		interaction = MagicMock()
		interaction.channel.send = AsyncMock(return_value=MagicMock(delete=AsyncMock()))
		interaction.response.is_done.return_value = True
		answers = [MagicMock(content=text, delete=AsyncMock()) for text in ("x" * (MAX_MESSAGE_LENGTH + 1), "short")]
		bot = MagicMock(wait_for=AsyncMock(side_effect=answers))
		self.assertTrue(await setup.manual(bot, interaction, {}, {}, {"server_join_message" : "the join message"}))
		self.assertEqual(stored, {"server_join_message" : "short"})
		self.assertIn(str(MAX_MESSAGE_LENGTH), interaction.channel.send.await_args_list[1].args[0])
		answers[0].delete.assert_not_awaited()


class LayoutCase(PatchCase) :
	def setUp(self) :
		self.server = self.patch(links, "ServerTransactions").return_value.get
		self.server.return_value = SimpleNamespace(invite="https://discord.gg/one")
		environment = patch.dict(os.environ, {"DASHBOARD_URL" : "https://dashboard.example.com", "PREFIX" : "!"})
		environment.start()
		self.addCleanup(environment.stop)

	@staticmethod
	def urls(view) :
		return [item.url for item in view.walk_children() if getattr(item, "url", None)]

	@staticmethod
	def text(view) :
		return next(item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay))


class TestLinks(LayoutCase) :
	async def test_a_link_without_an_address_is_left_out(self) :
		self.server.return_value = SimpleNamespace(invite="")
		for missing in ("", None) :
			with self.subTest(missing=missing), patch.dict(os.environ, {"DASHBOARD_URL" : missing or ""}) :
				if missing is None :
					os.environ.pop("DASHBOARD_URL")
				for view in (help_module.HelpLayout(), onboarding_module.OnboardingLayout()) :
					self.assertEqual(self.urls(view), [links.DOCUMENTATION_URL])

	async def test_the_support_invite_is_read_each_time(self) :
		self.assertIn("https://discord.gg/one", self.urls(onboarding_module.OnboardingLayout()))
		self.server.return_value = SimpleNamespace(invite="https://discord.gg/two")
		view = onboarding_module.OnboardingLayout()
		self.assertIn("https://discord.gg/two", self.urls(view))
		self.assertNotIn("https://discord.gg/one", self.urls(view))


class TestOnboarding(LayoutCase) :
	async def test_only_a_server_that_is_not_whitelisted_is_told_so(self) :
		self.patch(onboarding_module, "check_whitelist", side_effect=lambda guild_id : guild_id == 1)
		self.assertNotIn("not yet whitelisted", self.text(onboarding_module.OnboardingLayout(1)))
		self.assertIn("not yet whitelisted", self.text(onboarding_module.OnboardingLayout(2)))

	async def test_the_buttons_run_the_same_setup_as_the_command(self) :
		self.assertEqual(config_module.Config.__cog_name__, "config")
		config = MagicMock(start_setup=AsyncMock())
		interaction = MagicMock()
		interaction.client.get_cog = {"config" : config}.get
		view = onboarding_module.OnboardingLayout()
		for button, setup_type in ((view.onboarding_automatic_setup, "auto"), (view.onboarding_manual_setup, "manual")) :
			await button.callback(interaction)
			config.start_setup.assert_awaited_with(interaction, setup_type)

	async def test_without_manage_server_nothing_starts(self) :
		self.patch(onboarding_module, "send_response", new=AsyncMock())
		interaction = MagicMock()
		interaction.user.guild_permissions.manage_guild = False
		await onboarding_module.OnboardingLayout().onboarding_automatic_setup.callback(interaction)
		interaction.client.get_cog.assert_not_called()

	async def test_a_crash_is_reported_to_the_user(self) :
		self.patch(config_module, "defer_quietly", new=AsyncMock())
		config = config_module.Config(MagicMock())
		self.patch(config, "run_setup", new=AsyncMock(side_effect=RuntimeError("boom")))
		failed = self.patch(config, "setup_failed", new=AsyncMock())
		await config.start_setup(MagicMock(), "auto")
		failed.assert_awaited_once()


class TestHelp(LayoutCase) :
	def message(self, view) -> discord.Message :
		"""The view as Discord sends it back with a click, so nothing is left of the original object."""
		numbers = iter(range(1, 200))

		def numbered(component) :
			component["id"] = next(numbers)
			for child in component.get("components", []) :
				numbered(child)
			return component

		data = {"id" : 1, "type" : 0, "content" : "", "author" : {"id" : 2, "username" : "bot", "discriminator" : "0", "avatar" : None},
		        "embeds" : [], "attachments" : [], "mentions" : [], "mention_roles" : [], "mention_everyone" : False, "pinned" : False,
		        "tts" : False, "timestamp" : "2026-01-01T00:00:00+00:00", "edited_timestamp" : None, "flags" : 1 << 15,
		        "components" : [numbered(component) for component in json.loads(json.dumps(view.to_components()))]}
		return discord.Message(state=MagicMock(), channel=MagicMock(), data=data)

	async def click(self, view, custom_id, values=()) :
		"""Goes through discord.py's own routing for registered items, as after a restart."""
		from discord.ui.view import ViewStore
		factory = next(cls for cls in (help_module.HelpSelect, help_module.HelpPageButton)
		               if cls.__discord_ui_compiled_template__.fullmatch(custom_id))
		kind = 3 if factory is help_module.HelpSelect else 2
		interaction = MagicMock(message=self.message(view), data={"custom_id" : custom_id, "component_type" : kind, "values" : list(values)})
		interaction.response.edit_message = AsyncMock()
		await ViewStore(MagicMock()).schedule_dynamic_item_call(
			kind, factory, interaction, custom_id, factory.__discord_ui_compiled_template__.fullmatch(custom_id))
		return interaction.response.edit_message.await_args.kwargs["view"]

	@staticmethod
	def menu(view) :
		return next(item for item in view.walk_children() if isinstance(item, help_module.HelpSelect)).item

	async def test_the_menu_works_without_anything_in_memory(self) :
		second = await self.click(help_module.HelpLayout("Pick one"), "help:next:0")
		self.assertEqual(self.text(second), "Pick one")
		self.assertEqual(self.menu(second).custom_id, "help:select:1")
		name = self.menu(second).options[0].label
		chosen = await self.click(second, "help:select:1", [name])
		self.assertTrue(self.text(chosen).startswith(f"## {name}\n"))
		self.assertEqual(self.menu(chosen).custom_id, "help:select:1")
		back = await self.click(chosen, "help:previous:1")
		self.assertEqual(self.menu(back).custom_id, "help:select:0")

	async def test_every_command_fits_in_a_message(self) :
		docs = help_module.command_docs()
		listed = []
		for page in range(help_module.page_count(docs)) :
			listed += [option.label for option in self.menu(help_module.HelpLayout(page=page)).options]
		self.assertEqual(listed, list(docs))
		for name, text in docs.items() :
			self.assertLess(len(name) + len(text) + 50, 4000, name)
		self.assertLess(help_module.HelpLayout().content_length(), 4000)

	async def test_the_list_has_whitelist_apply_and_shows_the_prefix(self) :
		docs = help_module.command_docs()
		self.assertIn("/whitelist apply", docs)
		self.assertIn("!approve", docs)
		self.assertNotIn("approve", docs)
		# Helper methods of a cog aren't commands.
		self.assertEqual([name for name in docs if not name.startswith("/")], ["!approve"])

	async def test_a_damaged_list_still_gives_a_message(self) :
		self.patch(help_module, "CACHE", "does/not/exist.json")
		self.assertEqual([o.label for o in self.menu(help_module.HelpLayout()).options], ["No Commands Found"])

	async def test_the_guide_names_everything_verification_needs(self) :
		for key in REQUIRED_CHANNEL_KEYS | REQUIRED_ROLE_KEYS :
			self.assertIn(f"key:{key} ", help_module.GUIDE)

	async def test_config_help_is_private(self) :
		send = self.patch(config_module, "send_response", new=AsyncMock())
		await config_module.Config.help.callback(MagicMock(), MagicMock())
		self.assertIs(send.await_args.kwargs["ephemeral"], True)


if __name__ == "__main__" :
	unittest.main()
