"""Every server that verified a user is kept (age_verifications), not only the most recent one."""
import importlib.util
import os
import unittest
from datetime import datetime

from sqlalchemy import Select, func

from databases.Generators.uidgenerator import uidgenerator
from databases.current import AgeVerifications, clear_bot_database, create_bot_database, engine
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.transactions.AgeVerificationTransactions import AgeVerificationTransactions
from databases.transactions.HistoryTransactions import JoinHistoryTransactions
from databases.transactions.ServerTransactions import ServerTransactions
from databases.transactions.UserTransactions import UserTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions

GUILD_A = 411111111111111111
GUILD_B = 422222222222222222
GUILD_C = 433333333333333333


class TestAgeVerifications(unittest.TestCase) :

	def setUp(self) -> None :
		create_bot_database()
		self.ut = UserTransactions()
		self.avt = AgeVerificationTransactions()
		self.uid = uidgenerator().create()
		self.dob = "01/01/1990"

	def tearDown(self) -> None :
		clear_bot_database()

	def count_rows(self, uid: int) -> int :
		with self.avt.createsession() as session :
			return session.scalar(Select(func.count(AgeVerifications.id)).where(AgeVerifications.uid == uid))

	def test_every_verifying_server_keeps_access(self) :
		self.ut.update_user_dob(self.uid, self.dob, "Server A", override=True, guild_id=GUILD_A)
		self.ut.update_user_dob(self.uid, self.dob, "Server B", override=True, guild_id=GUILD_B)

		self.assertTrue(self.avt.verified_in(self.uid, GUILD_A))
		self.assertTrue(self.avt.verified_in(self.uid, GUILD_B))
		self.assertFalse(self.avt.verified_in(self.uid, GUILD_C))
		# users.server still holds only the latest one.
		self.assertEqual(self.ut.get_user(self.uid).server, "Server B")

	def test_get_for_user_lists_most_recent_first(self) :
		self.ut.update_user_dob(self.uid, self.dob, "Server A", override=True, guild_id=GUILD_A)
		self.ut.update_user_dob(self.uid, self.dob, "Server B", override=True, guild_id=GUILD_B)
		self.ut.update_user_dob(self.uid, self.dob, "Server A renamed", override=True, guild_id=GUILD_A)

		rows = self.avt.get_for_user(self.uid)
		self.assertEqual([row.guild for row in rows], [GUILD_A, GUILD_B])
		self.assertEqual(rows[0].guild_name, "Server A renamed")

	def test_reverifying_in_the_same_server_updates_one_row(self) :
		self.ut.update_user_dob(self.uid, self.dob, "Server A", override=True, guild_id=GUILD_A)
		first = self.avt.get_for_user(self.uid)[0]
		self.ut.update_user_dob(self.uid, "02/02/1991", "Server A", override=True, guild_id=GUILD_A)

		self.assertEqual(self.count_rows(self.uid), 1)
		again = self.avt.get_for_user(self.uid)[0]
		self.assertEqual(again.created_at, first.created_at)
		self.assertGreaterEqual(again.last_verified_at, first.last_verified_at)

	def test_new_user_is_recorded(self) :
		self.ut.add_user_full(str(self.uid), self.dob, "Server A", guild_id=GUILD_A)
		self.assertTrue(self.avt.verified_in(self.uid, GUILD_A))
		self.assertEqual(self.count_rows(self.uid), 1)

	def test_dob_write_without_guild_id_records_nothing(self) :
		# The age role task rewrites old date formats; that isn't a verification.
		self.ut.update_user_dob(self.uid, self.dob, "Server A", override=True)
		self.assertEqual(self.count_rows(self.uid), 0)

	def test_id_verification_records_the_server(self) :
		self.ut.add_user_empty(self.uid)
		VerificationTransactions().idverify_update(self.uid, self.dob, "Server A", server="Server A", guild_id=GUILD_A)
		self.assertTrue(self.avt.verified_in(self.uid, GUILD_A))

	def test_id_verification_of_a_user_with_no_record(self) :
		VerificationTransactions().idverify_update(self.uid, self.dob, "Server A", server="Server A", guild_id=GUILD_A)
		self.assertTrue(VerificationTransactions().get_id_info(self.uid).idverified)
		self.assertIsNotNone(self.ut.get_user(self.uid).date_of_birth)
		self.assertTrue(self.avt.verified_in(self.uid, GUILD_A))

	def test_rows_go_with_the_user(self) :
		self.ut.update_user_dob(self.uid, self.dob, "Server A", override=True, guild_id=GUILD_A)
		self.ut.update_user_dob(self.uid, self.dob, "Server B", override=True, guild_id=GUILD_B)
		self.ut.permanent_delete(self.uid, "test")
		self.assertEqual(self.count_rows(self.uid), 0)


class _Op :
	"""Stands in for alembic.op so the migration's backfill runs against the test database."""

	def __init__(self, connection) :
		self.connection = connection

	def get_bind(self) :
		return self.connection

	def execute(self, statement) :
		self.connection.execute(statement)


class TestAgeVerificationBackfill(unittest.TestCase) :

	def setUp(self) -> None :
		create_bot_database()
		path = os.path.join(os.path.dirname(__file__), '..', '..', 'alembic', 'versions',
		                    '3e6a9c1f7b52_add_age_verifications_table.py')
		spec = importlib.util.spec_from_file_location("age_verifications_migration", path)
		self.migration = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(self.migration)

	def tearDown(self) -> None :
		clear_bot_database()

	def run_backfill(self) :
		with engine.begin() as connection :
			self.migration.op = _Op(connection)
			self.migration.upgrade()

	def test_backfill_from_join_history_and_last_server(self) :
		ServerTransactions().add(GUILD_A, name="Server A", reload=False)
		ServerTransactions().add(GUILD_B, name="Server B", reload=False)
		ServerTransactions().add(GUILD_C, name="Shared name", reload=False)
		ServerTransactions().add(GUILD_C + 1, name="Shared name", reload=False)
		verified, unverified, ambiguous = (uidgenerator().create() for _ in range(3))

		# verified: an old success in A (twice), an ID verification in B, and users.server = Server B.
		self.add_history(verified, GUILD_A, JoinHistoryStatus.SUCCESS, datetime(2024, 1, 1))
		self.add_history(verified, GUILD_A, JoinHistoryStatus.SUCCESS, datetime(2025, 1, 1))
		self.add_history(verified, GUILD_B, JoinHistoryStatus.VERIFIED, None)
		UserTransactions().update_user(verified, server="Server B")
		# unverified: joined A but failed, and has no last server.
		self.add_history(unverified, GUILD_A, JoinHistoryStatus.FAILED, datetime(2025, 1, 1))
		# ambiguous: last server's name belongs to two guilds, so it can't be placed.
		UserTransactions().add_user_empty(ambiguous)
		UserTransactions().update_user(ambiguous, server="Shared name")

		self.run_backfill()
		self.run_backfill()  # safe to run twice

		avt = AgeVerificationTransactions()
		rows = avt.get_for_user(verified)
		self.assertEqual(sorted(row.guild for row in rows), [GUILD_A, GUILD_B])
		row_a = next(row for row in rows if row.guild == GUILD_A)
		self.assertEqual(row_a.guild_name, "Server A")
		self.assertEqual(row_a.created_at.year, 2024)
		self.assertEqual(row_a.last_verified_at.year, 2025)
		self.assertEqual(avt.get_for_user(unverified), [])
		self.assertEqual(avt.get_for_user(ambiguous), [])

	@staticmethod
	def add_history(uid, gid, status, verification_date) :
		JoinHistoryTransactions().add(uid, gid, status, verification_date=verification_date)


if __name__ == '__main__' :
	unittest.main()
