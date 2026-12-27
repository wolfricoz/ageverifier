import os
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from sqlalchemy import Select, update

from classes import premium
from classes.access import AccessControl, PremiumRequired
from classes.support.weeklyreport import _offer_lines
from databases.Generators.guildgenerator import guildgenerator
from databases.current import PremiumOffers, clear_bot_database, create_bot_database
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ConfigTransactions import ConfigTransactions
from databases.transactions.PremiumOfferTransactions import OfferEvent, PremiumOfferTransactions
from databases.transactions.ServerTransactions import ServerTransactions
from modules.logs import Logging
from resources.data.config_variables import HINT_INTERVAL_DAYS, PREMIUM_SUGGESTIONS_KEY, VERIFICATION_KEY
from views.buttons.premiumbutton import PremiumOfferButton


def fake_interaction(gid: int, staff: bool = True, answered: bool = True, expired: bool = False) :
	guild = MagicMock(id=gid)
	guild.get_channel_or_thread.return_value = None
	interaction = MagicMock(guild=guild, guild_id=gid)
	interaction.user.guild_permissions = discord.Permissions(manage_guild=staff)
	interaction.response.is_done.return_value = answered
	interaction.response.send_message = AsyncMock()
	interaction.followup.send = AsyncMock()
	interaction.is_expired.return_value = expired
	return interaction


class PremiumTestCase(unittest.IsolatedAsyncioTestCase) :
	"""A server in the test database, with premium switchable."""

	def setUp(self) -> None :
		create_bot_database()
		self.gid = guildgenerator().create().guild
		self.offers = PremiumOfferTransactions()
		self.set_premium(None)
		env = patch.dict(os.environ, {"DASHBOARD_URL" : "https://dash.test/"})
		env.start()
		self.addCleanup(env.stop)

	def tearDown(self) -> None :
		clear_bot_database()
		AccessControl()._premium_until = {}
		ConfigData().conf.pop(self.gid, None)

	def set_premium(self, until: datetime | None) :
		if until is not None :
			ServerTransactions().update(self.gid, premium=until)
		AccessControl().add_premium_guilds_to_list()

	def events(self) -> list[tuple[str, str]] :
		with self.offers.createsession() as session :
			return [tuple(row) for row in session.execute(
				Select(PremiumOffers.source, PremiumOffers.event).order_by(PremiumOffers.id))]

	def age_offers(self, days: int) :
		with self.offers.createsession() as session :
			session.execute(update(PremiumOffers).values(created_at=datetime.now(tz=UTC) - timedelta(days=days)))
			session.commit()


class TestPremiumOnly(PremiumTestCase) :

	async def run_check(self, interaction) :
		interaction.command.qualified_name = "joinguard action"

		async def command(interaction) :
			"""Only here to carry the check."""

		AccessControl().check_premium()(command)
		return await command.__discord_app_commands_checks__[0](interaction)

	async def test_blocked_command_offers_the_trial_and_is_recorded(self) :
		interaction = fake_interaction(self.gid, answered=False)
		with self.assertRaises(PremiumRequired) :
			await self.run_check(interaction)
		call = interaction.response.send_message.await_args
		self.assertIn("`/joinguard action` is a premium feature", call.args[0])
		self.assertIn("31-day free trial", call.args[0])
		self.assertTrue(call.kwargs["ephemeral"])
		self.assertEqual(self.events(), [("blocked_joinguard_action", "shown")])

	async def test_members_get_no_offer(self) :
		interaction = fake_interaction(self.gid, staff=False, answered=False)
		with self.assertRaises(PremiumRequired) :
			await self.run_check(interaction)
		call = interaction.response.send_message.await_args
		self.assertNotIn("trial", call.args[0])
		self.assertNotIn("view", call.kwargs)
		self.assertEqual(self.events(), [])

	async def test_premium_server_passes(self) :
		self.set_premium(datetime.now(tz=UTC) + timedelta(days=20))
		self.assertTrue(await self.run_check(fake_interaction(self.gid)))

	async def test_error_handler_adds_nothing(self) :
		interaction = fake_interaction(self.gid)
		await Logging.on_app_command_error(MagicMock(), interaction, PremiumRequired())
		interaction.response.send_message.assert_not_awaited()
		interaction.followup.send.assert_not_awaited()


class TestHints(PremiumTestCase) :

	async def test_shown_once_a_week_per_command(self) :
		interaction = fake_interaction(self.gid)
		await premium.show_hint("raid_purge", interaction)
		await premium.show_hint("raid_purge", interaction)
		self.assertEqual(interaction.followup.send.await_count, 1)
		call = interaction.followup.send.await_args
		self.assertTrue(call.args[0].startswith("-# 💎"))
		self.assertTrue(call.kwargs["ephemeral"])

		await premium.show_hint("stats_graph", interaction)
		self.assertEqual(interaction.followup.send.await_count, 2)

		self.age_offers(HINT_INTERVAL_DAYS + 1)
		await premium.show_hint("raid_purge", interaction)
		self.assertEqual(interaction.followup.send.await_count, 3)

	async def test_hidden_from_members_and_when_turned_off(self) :
		member = fake_interaction(self.gid, staff=False)
		await premium.show_hint("stats_graph", member)
		member.followup.send.assert_not_awaited()

		ConfigTransactions().toggle(self.gid, PREMIUM_SUGGESTIONS_KEY, "DISABLED")
		ConfigData().load_guild(self.gid)
		staff = fake_interaction(self.gid)
		await premium.show_hint("stats_graph", staff)
		await premium.show_setup_offer(staff)
		staff.followup.send.assert_not_awaited()
		self.assertEqual(self.events(), [])

	async def test_premium_server_gets_a_tip_only_while_the_feature_is_off(self) :
		self.set_premium(datetime.now(tz=UTC) + timedelta(days=20))
		channel = MagicMock(send=AsyncMock())
		channel.guild.id = self.gid
		await premium.show_hint("lobby_purge", channel=channel)
		self.assertIn("You have premium", channel.send.await_args.args[0])
		self.assertNotIn("view", channel.send.await_args.kwargs)
		self.assertEqual(self.events(), [("lobby_purge", "tip")])

		self.age_offers(HINT_INTERVAL_DAYS + 1)
		ConfigTransactions().config_unique_add(self.gid, "CLEAN_LOBBY_DAYS", 7, overwrite=True)
		ConfigData().load_guild(self.gid)
		await premium.show_hint("lobby_purge", channel=channel)
		self.assertEqual(channel.send.await_count, 1)

		interaction = fake_interaction(self.gid)
		await premium.show_hint("idcheck_create", interaction)
		interaction.followup.send.assert_not_awaited()

	async def test_a_failure_never_reaches_the_command(self) :
		interaction = fake_interaction(self.gid)
		with patch.object(premium, "pick_hint", side_effect=RuntimeError("boom")) :
			await premium.show_hint("raid_purge", interaction)

		interaction.followup.send.side_effect = discord.HTTPException(MagicMock(status=404, reason="x"), "gone")
		await premium.show_hint("raid_purge", interaction)
		# Never delivered, so it isn't counted and may show next time.
		self.assertEqual(self.events(), [])


class TestSetupOffer(PremiumTestCase) :

	async def test_shown_once_and_fits_the_verification_mode(self) :
		interaction = fake_interaction(self.gid)
		await premium.show_setup_offer(interaction)
		await premium.show_setup_offer(interaction)
		self.assertEqual(interaction.followup.send.await_count, 1)
		self.assertIn("Verification reminders", interaction.followup.send.await_args.args[0])
		self.assertEqual(self.events(), [("setup", "shown")])

		ConfigTransactions().config_unique_add(self.gid, VERIFICATION_KEY, "BASIC", overwrite=True)
		ConfigData().load_guild(self.gid)
		text = premium.setup_offer_text(self.gid)
		self.assertIn("ID requests", text)
		self.assertNotIn("Verification reminders", text)

	async def test_expired_interaction_uses_the_approval_channel_or_nothing(self) :
		interaction = fake_interaction(self.gid, expired=True)
		await premium.show_setup_offer(interaction)
		self.assertEqual(self.events(), [])

		channel = MagicMock(send=AsyncMock())
		interaction.guild.get_channel_or_thread.return_value = channel
		await premium.show_setup_offer(interaction)
		channel.send.assert_awaited_once()
		interaction.followup.send.assert_not_awaited()
		self.assertEqual(self.events(), [("setup", "shown")])

	async def test_not_shown_to_premium_servers(self) :
		self.set_premium(datetime.now(tz=UTC) + timedelta(days=20))
		interaction = fake_interaction(self.gid)
		await premium.show_setup_offer(interaction)
		interaction.followup.send.assert_not_awaited()


class TestOverviewAndButton(PremiumTestCase) :

	async def test_button_counts_the_click_and_links_to_the_servers_page(self) :
		interaction = fake_interaction(self.gid, answered=False)
		await PremiumOfferButton("setup").callback(interaction)
		view = interaction.response.send_message.await_args.kwargs["view"]
		self.assertEqual(view.children[0].url, f"https://dash.test/ageverifier/guilds/{self.gid}/premium")
		self.assertEqual(self.events(), [("setup", "clicked")])

	async def test_button_refuses_members(self) :
		interaction = fake_interaction(self.gid, staff=False, answered=False)
		await PremiumOfferButton("setup").callback(interaction)
		self.assertNotIn("view", interaction.response.send_message.await_args.kwargs)
		self.assertEqual(self.events(), [])

	async def test_every_source_fits_the_button(self) :
		from modules.Premium import Premium  # noqa: F401 the cog imports cleanly
		for source in [*premium.HINTS, premium.SETUP_SOURCE, "blocked_config_verification_reminder"] :
			custom_id = PremiumOfferButton(source).item.custom_id
			self.assertLessEqual(len(custom_id), 100)
			self.assertEqual(PremiumOfferButton.__discord_ui_compiled_template__.fullmatch(custom_id)["source"], source)

	async def test_overview_for_premium_and_without_a_dashboard(self) :
		self.set_premium(datetime.now(tz=UTC) + timedelta(days=20))
		embed, _ = premium.overview(self.gid)
		self.assertIn("This server has premium", embed.description)
		self.assertIn("current period ends", embed.description)
		self.assertIn("⬜ Join Guard", embed.fields[0].value)
		with patch.dict(os.environ) :
			os.environ.pop("DASHBOARD_URL")
			self.assertIsNone(premium.overview(self.gid)[1])


class TestTracking(PremiumTestCase) :

	def test_counts_and_conversions(self) :
		now = datetime.now(tz=UTC)
		for source, event in (("raid_purge", OfferEvent.SHOWN), ("setup", OfferEvent.SHOWN),
		                      ("setup", OfferEvent.CLICKED), ("lobby_purge", OfferEvent.TIP)) :
			self.offers.record(self.gid, source, event)
		other = guildgenerator().create().guild
		self.offers.record(other, "setup", OfferEvent.SHOWN)

		# The report passes naive local times, like its other queries.
		counts = self.offers.counts(datetime.now() - timedelta(days=7), datetime.now() + timedelta(minutes=1))
		self.assertEqual(counts, {"setup" : {"shown" : 2, "clicked" : 1}, "raid_purge" : {"shown" : 1, "clicked" : 0}})

		self.assertEqual(self.offers.converted(now - timedelta(days=30)), {})
		self.set_premium(now + timedelta(days=20))
		# One server is one conversion, credited to the last offer it saw.
		self.assertEqual(self.offers.converted(now - timedelta(days=30)), {"setup" : 1})

	def test_old_rows_are_deleted_and_rows_go_with_the_server(self) :
		self.offers.record(self.gid, "setup", OfferEvent.SHOWN)
		self.age_offers(400)
		self.offers.record(self.gid, "raid_purge", OfferEvent.SHOWN)
		self.assertEqual(self.offers.clean_table(365), 1)
		ServerTransactions().delete(self.gid)
		self.assertEqual(self.events(), [])

	def test_report_lines(self) :
		report = SimpleNamespace(offers={"setup" : {"shown" : 4, "clicked" : 1}}, conversions={"setup" : 2})
		text = "\n".join(_offer_lines(report))
		self.assertIn("Shown: **4** · Opened: **1** (25%)", text)
		self.assertIn("**2** (`setup` 2)", text)
		self.assertIn("Shown: **0**", "\n".join(_offer_lines(SimpleNamespace(offers={}, conversions={}))))


if __name__ == '__main__' :
	unittest.main()
