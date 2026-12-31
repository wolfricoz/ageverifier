"""After a restart one view instance serves every card in every server, so presses must not share state.

Each test presses a button for one member, lets a press on another server's card run while the first one
waits, and checks that the first press still acts on its own member, server and card.
"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from views.buttons import approvalbuttons, idreviewbuttons, idsubmitbutton, idverifybutton
from views.buttons import CrossServerAccessButton as crossserver
from views.buttons.CrossServerAccessButton import CrossServerAccessButton
from views.buttons.SurveyButton import SurveyButton
from views.buttons.approvalbuttons import ApprovalButtons
from views.buttons.idreviewbuttons import IdReviewButton
from views.buttons.idsubmitbutton import IdSubmitButton
from views.buttons.idverifybutton import IdVerifyButton

ALWAYS_ACTIVE = {"reactivate_buttons", "store_dob_left"}


def fake_member(user_id: int) :
	return SimpleNamespace(id=user_id, name=f"user{user_id}", mention=f"<@{user_id}>", send=AsyncMock(),
	                       create_dm=AsyncMock(), dm_channel=None)


def press(guild_id: int, member, footer) :
	"""An interaction for a press on the card of `member` in server `guild_id`."""
	guild = MagicMock(id=guild_id)
	guild.name = f"Server {guild_id}"
	guild.get_member.side_effect = lambda user_id : member if member and user_id == member.id else None
	message = MagicMock(embeds=[discord.Embed().set_footer(text=str(footer))], edit=AsyncMock(), delete=AsyncMock(),
	                    add_reaction=AsyncMock())
	client = MagicMock(fetch_user=AsyncMock(side_effect=Exception("Unknown User")))
	staff = MagicMock(id=guild_id * 10, mention=f"<@{guild_id * 10}>")
	staff.name = f"staff{guild_id}"
	return MagicMock(guild=guild, message=message, client=client, user=staff, followup=AsyncMock(),
	                 response=AsyncMock())


def last_states(interaction) -> dict :
	"""The disabled state per button of the view the card was last edited with."""
	view = interaction.message.edit.await_args.kwargs["view"]
	return {child.custom_id : child.disabled for child in view.children if child.custom_id}


class Gate :
	"""hold() stands in for an async call and keeps the first caller waiting until the test releases it."""

	def __init__(self, result=None) :
		self.result = result
		self.reached = asyncio.Event()
		self.release = asyncio.Event()
		self.calls = []

	async def hold(self, *args, **kwargs) :
		self.calls.append((args, kwargs))
		if len(self.calls) == 1 :
			self.reached.set()
			await self.release.wait()
		return self.result


class SharedViewCase(unittest.IsolatedAsyncioTestCase) :
	"""Runs a second press while the first one is held."""

	def patch(self, target, name: str, *args, **kwargs) :
		patcher = patch.object(target, name, *args, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	async def interleave(self, first, gate: Gate, second) :
		task = asyncio.create_task(first)
		await asyncio.wait_for(gate.reached.wait(), 5)
		await second
		gate.release.set()
		await asyncio.wait_for(task, 5)


class TestApprovalButtonsShared(SharedViewCase) :

	def setUp(self) -> None :
		self.one, self.two = fake_member(111), fake_member(222)
		rows = {
			"card-1" : SimpleNamespace(uid=111, dob="01/01/1991", age=35),
			"card-2" : SimpleNamespace(uid=222, dob="02/02/2002", age=24),
			"card-3" : SimpleNamespace(uid=333, dob="03/03/1993", age=33),
		}
		self.patch(approvalbuttons, "LobbyDataTransactions").return_value.read.side_effect = rows.get
		self.patch(approvalbuttons, "Encryption").return_value.decrypt.side_effect = lambda dob : dob
		self.send_response = self.patch(approvalbuttons, "send_response", new=AsyncMock())
		self.approve = self.patch(approvalbuttons.LobbyProcess, "approve_user", new=AsyncMock())
		self.age_log = self.patch(approvalbuttons.LobbyProcess, "age_log", new=AsyncMock())
		self.verification = self.patch(approvalbuttons, "VerificationTransactions").return_value
		self.history = self.patch(approvalbuttons, "JoinHistoryTransactions").return_value
		self.notify = self.patch(approvalbuttons, "notify_added_to_id_list", new=AsyncMock())
		self.id_log = self.patch(approvalbuttons.IdCheck, "send_id_log", new=AsyncMock())
		self.patch(approvalbuttons, "ConfigData")
		self.press_one = press(1, self.one, "card-1")
		self.press_two = press(2, self.two, "card-2")

	async def test_two_approvals_each_approve_their_own_member(self) :
		view = ApprovalButtons()
		gate = Gate()
		self.send_response.side_effect = gate.hold
		await self.interleave(view.allow.callback(self.press_one), gate, view.allow.callback(self.press_two))

		approved = {(call.args[0].id, call.args[1].id, call.args[2], call.args[3]) for call in self.approve.await_args_list}
		self.assertEqual(approved, {(1, 111, "01/01/1991", 35), (2, 222, "02/02/2002", 24)})

	async def test_flag_keeps_its_member_while_the_reason_is_typed(self) :
		view = ApprovalButtons()
		modal = Gate("looks young")
		self.patch(approvalbuttons, "send_modal", new=modal.hold)
		await self.interleave(view.manual_id.callback(self.press_one), modal, view.allow.callback(self.press_two))

		self.verification.set_idcheck_to_true.assert_called_once()
		self.assertEqual(self.verification.set_idcheck_to_true.call_args.args[0], 111)
		self.assertEqual(self.verification.set_idcheck_to_true.call_args.kwargs["server"], "Server 1")
		self.assertIs(self.notify.await_args.args[0], self.one)
		self.assertEqual(self.history.update.call_args.args[:2], (111, 1))
		self.assertEqual((self.id_log.await_args.args[0].id, self.id_log.await_args.args[1].id), (1, 111))

	async def test_nsfw_warning_goes_to_its_own_member(self) :
		view = ApprovalButtons()
		gate = Gate()
		self.send_response.side_effect = gate.hold
		await self.interleave(view.nsfw_warning.callback(self.press_one), gate, view.allow.callback(self.press_two))
		self.one.send.assert_awaited_once()
		self.assertIn("Server 1", self.one.send.await_args.args[0])
		self.two.send.assert_not_awaited()

	async def test_storing_a_dob_keeps_its_member(self) :
		view = ApprovalButtons()
		gate = Gate()
		self.press_one.message.edit.side_effect = gate.hold
		self.patch(approvalbuttons.asyncio, "sleep", new=AsyncMock())
		await self.interleave(view.add_to_db.callback(self.press_one), gate, view.allow.callback(self.press_two))
		self.age_log.assert_awaited_once_with(111, "01/01/1991", self.press_one)

	async def test_missing_data_stops_the_press(self) :
		modal = self.patch(approvalbuttons, "send_modal", new=AsyncMock())
		# No embed, a row that was cleaned up, and a member that can't be fetched any more.
		no_embed = press(1, self.one, "card-1")
		no_embed.message.embeds = []
		cards = {"no embed" : no_embed, "no row" : press(1, self.one, "gone"), "no user" : press(1, None, "card-3")}
		for name, interaction in cards.items() :
			for action in ("allow", "manual_id", "nsfw_warning", "add_to_db") :
				with self.subTest(card=name, action=action) :
					self.send_response.reset_mock()
					await getattr(ApprovalButtons(), action).callback(interaction)
					self.send_response.assert_awaited_once()
					self.assertIn("missing", self.send_response.await_args.args[1])
		modal.assert_not_awaited()
		self.approve.assert_not_awaited()
		self.age_log.assert_not_awaited()
		self.verification.set_idcheck_to_true.assert_not_called()

	async def test_a_press_does_not_disable_other_cards(self) :
		view = ApprovalButtons()
		await view.allow.callback(self.press_one)
		self.assertEqual({key for key, disabled in last_states(self.press_one).items() if not disabled}, ALWAYS_ACTIVE)
		self.assertFalse(any(child.disabled for child in view.children))

	async def test_reactivating_a_card_leaves_other_cards_alone(self) :
		view = ApprovalButtons()
		await view.allow.callback(self.press_one)
		card_one = self.press_one.message.edit.await_args.kwargs["view"]
		await view.reactivate_buttons.callback(self.press_two)
		self.assertFalse(any(last_states(self.press_two).values()))
		self.assertTrue(card_one.allow.disabled)
		self.assertIsNot(card_one, self.press_two.message.edit.await_args.kwargs["view"])


class TestOtherSharedViews(SharedViewCase) :
	"""The other views that are registered once with bot.add_view."""

	def setUp(self) -> None :
		self.one, self.two = fake_member(111), fake_member(222)
		self.press_one = press(1, self.one, 111)
		self.press_two = press(2, self.two, 222)

	async def test_declining_an_id_keeps_its_member(self) :
		self.patch(idreviewbuttons, "send_response", new=AsyncMock())
		dm = self.patch(idreviewbuttons, "send_message", new=AsyncMock())
		verification = self.patch(idreviewbuttons, "VerificationTransactions").return_value
		verification.get_id_info.return_value = SimpleNamespace(idmessage=None)
		modal = Gate("unreadable")
		self.patch(idreviewbuttons, "send_modal", new=modal.hold)
		view = IdReviewButton()
		await self.interleave(view.decline.callback(self.press_one), modal, view.idverify.callback(self.press_two))
		self.assertEqual(verification.get_id_info.call_args.args[0], 111)
		dm.assert_awaited_once()
		self.assertIs(dm.await_args.args[0], self.one)

	async def test_reviewing_an_id_shows_its_own_member(self) :
		sent = self.patch(idreviewbuttons, "send_response", new=AsyncMock())
		self.patch(idreviewbuttons, "VerificationTransactions").return_value.get_id_info.side_effect = \
			lambda user_id : SimpleNamespace(idmessage=user_id)
		gate = Gate()
		self.one.create_dm = gate.hold
		for member in (self.one, self.two) :
			image = SimpleNamespace(attachments=[SimpleNamespace(url=f"https://cdn/{member.id}")])
			member.dm_channel = MagicMock(fetch_message=AsyncMock(return_value=image))
			member.dm_channel.__bool__.return_value = member is self.two
		view = IdReviewButton()
		await self.interleave(view.idverify.callback(self.press_one), gate, view.idverify.callback(self.press_two))
		replies = {call.args[0].guild.id : call.args[1] for call in sent.await_args_list}
		self.assertIn("https://cdn/111", replies[1])
		self.assertIn("https://cdn/222", replies[2])

	async def test_confirming_a_dob_stops_when_the_member_is_gone(self) :
		sent = self.patch(idreviewbuttons, "send_response", new=AsyncMock())
		self.press_one.message.embeds = []
		await IdReviewButton().idconfirm.callback(self.press_one)
		self.press_one.response.send_modal.assert_not_awaited()
		sent.assert_awaited_once()

	async def test_a_submitted_id_goes_to_its_own_server(self) :
		channels = {1 : MagicMock(send=AsyncMock()), 2 : MagicMock(send=AsyncMock())}
		guilds = {}
		for guild_id, interaction in ((1, self.press_one), (2, self.press_two)) :
			guilds[guild_id] = MagicMock(id=guild_id, members=[interaction.user])
			guilds[guild_id].get_channel_or_thread.return_value = channels[guild_id]
			interaction.message.embeds = [discord.Embed().set_footer(text=str(guild_id))]
			interaction.client.get_guild.side_effect = guilds.get
		self.press_two.message.embeds[0].add_field(name="Reverify", value="true")
		attachment = MagicMock(size=10, to_file=AsyncMock())
		upload = Gate(SimpleNamespace(attachments=[attachment]))
		self.patch(idsubmitbutton, "await_message", new=upload.hold)
		self.patch(idsubmitbutton, "send_response", new=AsyncMock())
		self.patch(idsubmitbutton, "send_message", new=AsyncMock())
		self.patch(idsubmitbutton, "attach_withdraw_button", new=AsyncMock())
		self.patch(idsubmitbutton, "ConfigData")
		self.patch(idsubmitbutton, "VerificationTransactions").return_value.get_id_info.return_value = None
		view = IdSubmitButton()
		await self.interleave(view.idverify.callback(self.press_one), upload, view.idverify.callback(self.press_two))

		for guild_id, interaction in ((1, self.press_one), (2, self.press_two)) :
			channels[guild_id].send.assert_awaited_once()
			self.assertIn(interaction.user.mention, channels[guild_id].send.await_args.args[0])
			self.assertEqual(channels[guild_id].send.await_args.kwargs["view"].reverify, guild_id == 2)
			self.assertTrue(all(last_states(interaction).values()))
		self.assertFalse(any(child.disabled for child in view.children))

	async def test_an_id_request_names_its_own_member(self) :
		self.patch(idverifybutton, "send_response", new=AsyncMock())
		posted = self.patch(idverifybutton, "send_message", new=AsyncMock())
		self.patch(idverifybutton, "AccessControl")
		self.patch(idverifybutton, "VerificationTransactions")
		request = Gate()
		self.patch(idverifybutton.IdCheckClass, "send_id_check", new=request.hold)
		view = IdVerifyButton()
		await self.interleave(view.idverify.callback(self.press_one), request, view.idverify.callback(self.press_two))
		texts = {call.args[0] : call.args[1] for call in posted.await_args_list}
		self.assertIn("<@111>", texts[self.press_one.channel])
		self.assertIn("<@222>", texts[self.press_two.channel])

	async def test_cross_server_approval_names_its_own_member(self) :
		sent = self.patch(crossserver, "send_response", new=AsyncMock())
		self.patch(crossserver, "UserTransactions")
		self.patch(crossserver, "Encryption")
		self.patch(crossserver, "AgeCalculations")
		self.patch(crossserver, "Queue")
		approve = self.patch(crossserver.LobbyProcess, "approve_user", new=MagicMock())
		gate = Gate()
		self.press_one.message.edit.side_effect = gate.hold
		view = CrossServerAccessButton()
		await self.interleave(view.allow.callback(self.press_one), gate, view.allow.callback(self.press_two))
		self.assertEqual({(call.args[0].id, call.args[1].id) for call in approve.call_args_list}, {(1, 111), (2, 222)})
		replies = {call.args[0].guild.id : call.args[1] for call in sent.await_args_list}
		self.assertEqual(replies, {1 : "Approved user111", 2 : "Approved user222"})
		self.assertTrue(last_states(self.press_one)["cross_server_allow"])
		self.assertFalse(any(child.disabled for child in view.children))

	async def test_answering_a_survey_does_not_disable_other_surveys(self) :
		view = SurveyButton()
		await view.allow.callback(self.press_one)
		self.assertTrue(last_states(self.press_one)["Asurvey"])
		self.assertFalse(any(child.disabled for child in view.children))
