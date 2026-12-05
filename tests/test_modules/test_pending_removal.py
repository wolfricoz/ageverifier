"""A pending GDPR removal can only be cancelled by the member, and only verifying servers are told about it."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import classes.gdpr as gdpr
from classes.lobbyprocess import LobbyProcess
from databases.Generators.uidgenerator import uidgenerator
from databases.current import clear_bot_database, create_bot_database
from databases.exceptions.PendingRemoval import PendingRemoval
from databases.transactions.AgeVerificationTransactions import AgeVerificationTransactions
from databases.transactions.UserTransactions import UserTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions
from views.buttons.gdprremoval import GDPRRemoval

DOB = "01/31/2000"


class PendingRemovalCase(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		self.uid = uidgenerator().create()
		UserTransactions().add_user_full(self.uid, DOB, "Test server")
		UserTransactions().soft_delete(self.uid, "Deleted By User (GDPR)")

	def tearDown(self) :
		clear_bot_database()

	def assert_still_pending(self) :
		self.assertIsNotNone(UserTransactions().get_pending_removal(self.uid))


class TestStaffCannotUndoARemoval(PendingRemovalCase) :
	"""update_user_dob clears deleted_at, so every staff path has to refuse before it gets there."""

	def test_refuse_raises_while_pending(self) :
		with self.assertRaises(PendingRemoval) :
			UserTransactions().refuse_if_pending_removal(self.uid)

	def test_refuse_passes_without_a_removal(self) :
		other = uidgenerator().create()
		UserTransactions().add_user_full(other, DOB, "Test server")
		UserTransactions().refuse_if_pending_removal(other)
		UserTransactions().refuse_if_pending_removal(uidgenerator().create())

	def test_approve_user_refuses_and_stores_nothing(self) :
		user = SimpleNamespace(id=self.uid, name="member")
		guild = SimpleNamespace(id=1, name="Other server")
		with self.assertRaises(PendingRemoval) :
			asyncio.run(LobbyProcess.approve_user(guild, user, "02/02/1999", 27, "staff"))
		self.assert_still_pending()
		self.assertEqual(AgeVerificationTransactions().get_for_user(self.uid), [])

	def test_id_verify_refuses_and_stores_nothing(self) :
		with self.assertRaises(PendingRemoval) :
			VerificationTransactions().idverify_update(self.uid, "02/02/1999", "Other server", guild_id=1)
		self.assert_still_pending()
		self.assertIsNone(VerificationTransactions().get_id_info(self.uid))

	def test_staff_message_names_the_member_and_the_way_out(self) :
		message = PendingRemoval(self.uid).staff_message("<@1>")
		self.assertIn("<@1>", message)
		self.assertIn("starting verification again", message)


class FakeConfirm :
	answer = True

	def __init__(self) :
		self.interaction = None

	async def send_confirm(self, interaction, *args, **kwargs) :
		return self.answer


class FakeInteraction :
	def __init__(self, uid) :
		self.user = SimpleNamespace(id=uid, mention=f"<@{uid}>")

	async def edit_original_response(self, **kwargs) :
		pass


class TestMemberCancelsTheRemoval(PendingRemovalCase) :
	"""The member's own yes cancels the removal at once, so a manual review can go through afterwards."""

	def ask(self, answer: bool) -> bool :
		FakeConfirm.answer = answer
		with patch.object(gdpr, "Confirm", FakeConfirm) :
			proceed, _ = asyncio.run(gdpr.confirm_removal_cancellation(FakeInteraction(self.uid)))
		return proceed

	def test_yes_cancels_the_removal(self) :
		self.assertTrue(self.ask(True))
		self.assertIsNone(UserTransactions().get_pending_removal(self.uid))
		UserTransactions().refuse_if_pending_removal(self.uid)

	def test_no_keeps_the_removal(self) :
		self.assertFalse(self.ask(False))
		self.assert_still_pending()

	def test_cancel_removal_without_a_removal(self) :
		self.assertTrue(UserTransactions().cancel_removal(self.uid))
		self.assertFalse(UserTransactions().cancel_removal(self.uid))
		self.assertFalse(UserTransactions().cancel_removal(uidgenerator().create()))


class FakeGuild :
	def __init__(self, guild_id, members) :
		self.id, self.members = guild_id, set(members)

	def get_member(self, user_id) :
		return SimpleNamespace(id=user_id) if user_id in self.members else None


class FakeClient :
	def __init__(self, guilds) :
		self.guilds = {guild.id : guild for guild in guilds}

	def get_guild(self, guild_id) :
		return self.guilds.get(guild_id)


class TestRemovalNotice(unittest.TestCase) :
	"""Only servers that verified the member, and that they are still in, hear about the removal."""

	def setUp(self) :
		create_bot_database()
		self.uid = uidgenerator().create()
		UserTransactions().add_user_full(self.uid, DOB, "Test server")

	def tearDown(self) :
		clear_bot_database()

	def test_notice_goes_to_verifying_servers_the_member_is_in(self) :
		verified_member, verified_left, bot_gone, never_verified = 101, 102, 103, 104
		for guild_id in (verified_member, verified_left, bot_gone) :
			AgeVerificationTransactions().record(self.uid, guild_id, "server")
		client = FakeClient([FakeGuild(verified_member, [self.uid]), FakeGuild(verified_left, []),
		                     FakeGuild(never_verified, [self.uid])])
		self.assertEqual([guild.id for guild in GDPRRemoval.notice_guilds(client, self.uid)], [verified_member])

	def test_no_verifications_means_no_notice(self) :
		client = FakeClient([FakeGuild(101, [self.uid])])
		self.assertEqual(GDPRRemoval.notice_guilds(client, self.uid), [])

	def test_notice_states_the_fact_without_advice(self) :
		embed = GDPRRemoval.notice_embed(SimpleNamespace(mention="<@1>"))
		self.assertIn("asked AgeVerifier to delete their data, so their age is no longer confirmed", embed.description)
		self.assertNotIn("lobby", embed.description.lower())
		self.assertEqual(embed.fields, [])


if __name__ == "__main__" :
	unittest.main()
