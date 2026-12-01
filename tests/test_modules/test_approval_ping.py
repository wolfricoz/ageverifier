"""APPROVAL_PING_ROLE holds any number of roles; every one is pinged when a verification waits for approval."""
import unittest

from databases.current import clear_bot_database, create_bot_database
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ConfigTransactions import ConfigTransactions
from views.buttons.approvalbuttons import approval_ping


class TestApprovalPingText(unittest.TestCase) :

	def test_unset_sends_no_ping(self) :
		self.assertEqual(approval_ping(None), "")
		self.assertEqual(approval_ping([]), "")

	def test_every_role_is_pinged(self) :
		self.assertEqual(approval_ping([11, 12]), "<@&11> <@&12> a new verification has been submitted")

	def test_a_raw_id_from_an_old_cache_still_pings(self) :
		self.assertEqual(approval_ping("11"), "<@&11> a new verification has been submitted")

	def test_non_numeric_values_are_skipped(self) :
		self.assertEqual(approval_ping(["None", 12]), "<@&12> a new verification has been submitted")
		self.assertEqual(approval_ping(["None"]), "")


class TestApprovalPingConfig(unittest.TestCase) :

	def setUp(self) :
		from databases.Generators.guildgenerator import guildgenerator
		create_bot_database()
		self.guild: int = guildgenerator().create().guild
		self.data = ConfigData()
		self.data.cleanup()

	def tearDown(self) :
		self.data.cleanup()
		clear_bot_database()

	def test_every_stored_role_is_cached(self) :
		# /config roles add stores one row per role; the cache used to keep only the last one.
		ConfigTransactions().config_key_add(self.guild, "APPROVAL_PING_ROLE", "11", overwrite=False)
		ConfigTransactions().config_key_add(self.guild, "APPROVAL_PING_ROLE", "12", overwrite=False)

		self.data.load_guild(self.guild)

		self.assertEqual(self.data.get_key_or_none(self.guild, "approval_ping_role"), [11, 12])

	def test_unset_is_an_empty_list(self) :
		self.data.load_guild(self.guild)

		self.assertEqual(approval_ping(self.data.get_key_or_none(self.guild, "approval_ping_role")), "")


if __name__ == '__main__' :
	unittest.main()
