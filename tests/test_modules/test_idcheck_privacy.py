"""ID check reasons are stored encrypted, and a member is told when, where and why they were put on the list."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import text

import classes.verification.idlistnotice as idlistnotice
from classes.idcheck import IdCheck
from databases.Generators.uidgenerator import uidgenerator
from databases.current import clear_bot_database, create_bot_database
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from databases.transactions.UserTransactions import UserTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions

REASON = "Said they were 15 in #general"


def stored_reason(uid: int) -> str | None :
	with DatabaseTransactions().createsession() as session :
		return session.execute(text("SELECT reason FROM verification WHERE uid = :uid"), {"uid" : uid}).scalar()


class TestReasonEncryption(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		self.uid = uidgenerator().create()

	def tearDown(self) :
		clear_bot_database()

	def test_reason_is_encrypted_at_rest_and_read_back_plain(self) :
		VerificationTransactions().add_idcheck(self.uid, REASON, True, "Test server")
		self.assertNotIn("15", stored_reason(self.uid))
		self.assertTrue(stored_reason(self.uid).startswith("gAAAAA"))
		self.assertEqual(VerificationTransactions().get_id_info(self.uid).reason, REASON)

	def test_updates_are_encrypted_too(self) :
		VerificationTransactions().add_idcheck(self.uid, "first", True, "Test server")
		VerificationTransactions().update_check(self.uid, REASON, True, "Test server")
		self.assertNotIn("15", stored_reason(self.uid))
		self.assertEqual(VerificationTransactions().get_id_info(self.uid).reason, REASON)

	def test_rows_from_before_the_migration_still_read(self) :
		VerificationTransactions().add_idcheck(self.uid, "placeholder", True, "Test server")
		with DatabaseTransactions().createsession() as session :
			session.execute(text("UPDATE verification SET reason = :r WHERE uid = :uid"), {"r" : REASON, "uid" : self.uid})
			session.commit()
		self.assertEqual(VerificationTransactions().get_id_info(self.uid).reason, REASON)

	def test_no_reason_stays_empty(self) :
		VerificationTransactions().add_idcheck(self.uid, None, False, "Test server")
		self.assertIsNone(stored_reason(self.uid))
		self.assertIsNone(VerificationTransactions().get_id_info(self.uid).reason)


class TestIdListMessage(unittest.TestCase) :

	def test_names_the_server_the_reason_and_what_to_do(self) :
		message = idlistnotice.id_list_message("Cool Server", REASON, "https://discord.gg/support")
		self.assertIn("Cool Server", message)
		self.assertIn(REASON, message)
		self.assertIn("verify your age with the staff of Cool Server", message)
		self.assertIn("owner of Cool Server", message)
		self.assertIn("https://discord.gg/support", message)
		self.assertNotIn("@", message)

	def test_works_without_a_reason_or_invite(self) :
		message = idlistnotice.id_list_message("Cool Server", None, None)
		self.assertIn("No reason given.", message)
		self.assertNotIn("support server", message)


class TestIdListNotice(unittest.TestCase) :
	"""The DM goes out when the flag is first set, not again for a member already on the list."""

	def setUp(self) :
		create_bot_database()
		self.uid = uidgenerator().create()
		UserTransactions().add_user_empty(self.uid)
		self.sent = []

	def tearDown(self) :
		clear_bot_database()

	async def fake_send(self, user, content, **kwargs) :
		self.sent.append((user.id, content))

	def add_check(self) :
		user = SimpleNamespace(id=self.uid)
		guild = SimpleNamespace(name="Cool Server")
		with patch.object(idlistnotice, "send_message", self.fake_send), \
				patch("modules.Support.support_invite", return_value="https://discord.gg/support") :
			asyncio.run(IdCheck.add_check(user, guild, "Age mismatch"))

	def test_first_flag_sends_the_dm(self) :
		self.add_check()
		self.assertEqual(len(self.sent), 1)
		uid, content = self.sent[0]
		self.assertEqual(uid, self.uid)
		self.assertIn("Cool Server", content)
		self.assertIn("Age mismatch", content)

	def test_already_flagged_gets_no_second_dm(self) :
		self.add_check()
		self.add_check()
		self.assertEqual(len(self.sent), 1)

	def test_a_closed_dm_does_not_raise(self) :
		async def refuse(*args, **kwargs) :
			raise RuntimeError("Cannot send messages to this user")

		with patch.object(idlistnotice, "send_message", refuse), \
				patch("modules.Support.support_invite", return_value=None) :
			asyncio.run(idlistnotice.notify_added_to_id_list(SimpleNamespace(id=self.uid), "Cool Server", REASON))


if __name__ == "__main__" :
	unittest.main()
