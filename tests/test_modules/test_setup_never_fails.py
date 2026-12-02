"""/config setup must never end in "Command failed" (AGEVERIFIER-G6): it answers Discord before anything
else, and whatever goes wrong afterwards is turned into a message that tells staff how to carry on."""
import unittest
from unittest import mock

import discord
from discord.app_commands import Choice
from discord_py_utilities.exceptions import NoPermissionException

import modules.Config as config_module
from views.buttons.confirmButtons import confirmAction


def unknown_interaction() -> discord.NotFound :
	return discord.NotFound(mock.MagicMock(status=404), {"code" : 10062, "message" : "Unknown interaction"})


def make_interaction() :
	interaction = mock.MagicMock()
	interaction.response.is_done.return_value = False
	interaction.response.defer = mock.AsyncMock()
	interaction.response.send_message = mock.AsyncMock()
	interaction.followup.send = mock.AsyncMock()
	interaction.is_expired.return_value = False
	interaction.user.mention = "<@1>"
	return interaction


class TestSetupCommand(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		self.bot = mock.MagicMock()
		self.cog = config_module.Config(self.bot)
		self.interaction = make_interaction()
		self.calls = []
		self.interaction.response.defer.side_effect = lambda **kwargs : self.calls.append("defer")
		patches = [
			mock.patch.object(config_module, "check_missing_channel_permissions", return_value=[]),
			mock.patch.object(config_module, "send_message", new_callable=mock.AsyncMock,
			                  side_effect=lambda *args, **kwargs : self.calls.append("channel message")),
			mock.patch("classes.configsetup.send_message", new_callable=mock.AsyncMock),
			mock.patch.object(config_module, "Queue"),
		]
		for patcher in patches :
			patcher.start()
			self.addCleanup(patcher.stop)

	async def run_setup(self, setup_type="manual") :
		return await config_module.Config.configsetup.callback(self.cog, self.interaction, Choice(name=setup_type, value=setup_type))

	def told(self) -> str :
		"""Everything the user was told through the interaction."""
		return " ".join(str(c.args[0]) for c in self.interaction.followup.send.await_args_list)

	async def test_defers_before_any_channel_message(self) :
		with mock.patch.object(config_module.ConfigSetup, "manual", new_callable=mock.AsyncMock, return_value=False) :
			await self.run_setup()
		self.assertEqual(self.calls[0], "defer")

	async def test_late_defer_does_not_fail_the_command(self) :
		# AGEVERIFIER-G6: Discord had already dropped the interaction.
		self.interaction.response.defer.side_effect = unknown_interaction()
		with mock.patch.object(config_module.ConfigSetup, "manual", new_callable=mock.AsyncMock, return_value=False) as manual :
			self.assertIsNone(await self.run_setup())
		manual.assert_awaited_once()

	async def test_unexpected_error_is_reported_and_explained(self) :
		self.interaction.response.is_done.return_value = True
		logs = mock.MagicMock()
		logs._capture.return_value = "abc123"
		logs._notify_audit = mock.MagicMock()
		self.bot.get_cog.return_value = logs
		with mock.patch.object(config_module.ConfigSetup, "manual", new_callable=mock.AsyncMock,
		                       side_effect=RuntimeError("boom")), \
				mock.patch.object(config_module.logging, "warning") :
			self.assertIsNone(await self.run_setup())
		logs._capture.assert_called_once()
		self.assertIn("Run `/config setup` again", self.told())
		self.assertIn("abc123", self.told())

	async def test_missing_permission_is_explained_without_sentry(self) :
		self.interaction.response.is_done.return_value = True
		with mock.patch.object(config_module.ConfigSetup, "auto", new_callable=mock.AsyncMock,
		                       side_effect=discord.Forbidden(mock.MagicMock(status=403), "Missing Permissions")) :
			self.assertIsNone(await self.run_setup("auto"))
		self.bot.get_cog.assert_not_called()
		self.assertIn("missing a permission", self.told())

	async def test_no_permission_exception_counts_as_a_permission_problem(self) :
		self.interaction.response.is_done.return_value = True
		with mock.patch.object(config_module.ConfigSetup, "manual", new_callable=mock.AsyncMock,
		                       side_effect=NoPermissionException(required_perms=["send_messages"], channel=None)) :
			await self.run_setup()
		self.assertIn("missing a permission", self.told())

	async def test_failure_with_nowhere_to_answer_still_does_not_raise(self) :
		self.interaction.response.is_done.return_value = True
		self.interaction.followup.send.side_effect = unknown_interaction()
		self.bot.get_cog.return_value = None
		with mock.patch.object(config_module.ConfigSetup, "manual", new_callable=mock.AsyncMock,
		                       side_effect=RuntimeError("boom")), \
				mock.patch("classes.configsetup.send_message", new_callable=mock.AsyncMock,
				           side_effect=discord.Forbidden(mock.MagicMock(status=403), "Missing Access")), \
				mock.patch.object(config_module.logging, "error") :
			self.assertIsNone(await self.run_setup())

	async def test_docs_link_failing_does_not_stop_setup(self) :
		config_module.send_message.side_effect = discord.Forbidden(mock.MagicMock(status=403), "Missing Access")
		with mock.patch.object(config_module.ConfigSetup, "manual", new_callable=mock.AsyncMock, return_value=False) as manual :
			await self.run_setup()
		manual.assert_awaited_once()

	async def test_dashboard_link_reads_the_real_variable(self) :
		self.interaction.response.is_done.return_value = True
		with mock.patch.dict(config_module.os.environ, {"DASHBOARD_URL" : "https://dash.example"}) :
			await self.run_setup("dashboard")
		self.assertIn("https://dash.example", self.told())

	async def test_finished_setup_answers_and_checks_permissions(self) :
		self.interaction.response.is_done.return_value = True
		with mock.patch.object(config_module.ConfigSetup, "manual", new_callable=mock.AsyncMock, return_value=True), \
				mock.patch.object(config_module.ConfigSetup, "done_message", return_value="all done"), \
				mock.patch.object(config_module.ConfigSetup, "check_channel_permissions", new_callable=mock.AsyncMock) as check :
			await self.run_setup()
		self.assertIn("all done", self.told())
		check.assert_awaited_once()


class TestConfirmAction(unittest.IsolatedAsyncioTestCase) :

	async def test_deferred_interaction_gets_a_followup_prompt(self) :
		interaction = make_interaction()
		interaction.response.is_done.return_value = True
		view = confirmAction()
		await view.send_message(interaction, "Sure?", ephemeral=True)
		interaction.followup.send.assert_awaited_once()
		self.assertTrue(interaction.followup.send.await_args.kwargs["ephemeral"])
		self.assertIs(view.message, interaction.followup.send.return_value)

	async def test_dead_token_puts_the_prompt_in_the_channel(self) :
		interaction = make_interaction()
		interaction.response.is_done.return_value = True
		interaction.followup.send.side_effect = unknown_interaction()
		interaction.channel.send = mock.AsyncMock()
		view = confirmAction()
		await view.send_message(interaction, "Sure?")
		interaction.channel.send.assert_awaited_once()
		self.assertIs(view.message, interaction.channel.send.return_value)

	async def test_answer_is_kept_when_removing_the_prompt_fails(self) :
		view = confirmAction()
		view.message = mock.MagicMock()
		view.message.delete = mock.AsyncMock(side_effect=discord.NotFound(mock.MagicMock(status=404), "Unknown Message"))
		button_press = make_interaction()
		with mock.patch("views.buttons.confirmButtons.send_response", new_callable=mock.AsyncMock) :
			await view.answer(button_press, True, "Confirmed!")
		self.assertTrue(view.confirmed)
		self.assertTrue(view.is_finished())
