"""Each API read of a decrypted date of birth is recorded, without the date itself, and kept for a year."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from fastapi import HTTPException
from sqlalchemy import text, update

from classes.support.RetentionPolicy import enforce_data_retention_policy
from databases.Generators.uidgenerator import uidgenerator
from databases.current import DobAccessLog, clear_bot_database, create_bot_database
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from databases.transactions.DobAccessLogTransactions import DobAccessLogTransactions
from databases.transactions.UserTransactions import UserTransactions

DOB = "01/31/2000"


class TestDobAccessLog(unittest.TestCase) :

	def setUp(self) :
		create_bot_database()
		self.uid = uidgenerator().create()
		UserTransactions().add_user_full(self.uid, DOB, "Test server")

	def tearDown(self) :
		clear_bot_database()

	def test_records_who_read_it_but_not_the_date(self) :
		DobAccessLogTransactions().record(self.uid, self.uid, "api /age/get")
		rows = DobAccessLogTransactions().get_for_user(self.uid)
		self.assertEqual(len(rows), 1)
		self.assertEqual((rows[0].uid, rows[0].viewer, rows[0].source), (self.uid, self.uid, "api /age/get"))
		self.assertEqual(set(DobAccessLog.__table__.columns.keys()), {"id", "uid", "viewer", "source", "accessed_at"})

	def test_recording_never_raises(self) :
		# No users row for this id: the foreign key fails, the page asking for it must not.
		DobAccessLogTransactions().record(uidgenerator().create(), None, "api /age/get")

	def test_retention_prunes_rows_older_than_a_year(self) :
		DobAccessLogTransactions().record(self.uid, None, "old")
		DobAccessLogTransactions().record(self.uid, None, "recent")
		with DatabaseTransactions().createsession() as session :
			session.execute(update(DobAccessLog).where(DobAccessLog.source == "old")
			                .values(accessed_at=datetime.now(tz=timezone.utc) - timedelta(days=366)))
			session.commit()
		enforce_data_retention_policy()
		self.assertEqual([row.source for row in DobAccessLogTransactions().get_for_user(self.uid)], ["recent"])

	def test_rows_go_with_the_user(self) :
		DobAccessLogTransactions().record(self.uid, None, "api /age/get")
		UserTransactions().permanent_delete(self.uid, "test")
		with DatabaseTransactions().createsession() as session :
			left = session.execute(text("SELECT count(*) FROM dob_access_log WHERE uid = :uid"), {"uid" : self.uid}).scalar()
		self.assertEqual(left, 0)


class TestAgeGetRoute(unittest.IsolatedAsyncioTestCase) :

	def setUp(self) :
		create_bot_database()
		self.uid = uidgenerator().create()
		UserTransactions().add_user_full(self.uid, DOB, "Test server")

	def tearDown(self) :
		clear_bot_database()

	async def call(self, user_id, viewer_id=None) :
		from api import ages
		with mock.patch.object(ages, "Auth") as auth :
			auth.return_value.verify = mock.AsyncMock(return_value=True)
			return await ages.fetch_age(mock.Mock(), user_id, viewer_id)

	async def test_a_read_is_logged_with_the_viewer(self) :
		result = await self.call(self.uid, viewer_id=self.uid)
		self.assertEqual(result["date_of_birth"], DOB)
		rows = DobAccessLogTransactions().get_for_user(self.uid)
		self.assertEqual([(row.viewer, row.source) for row in rows], [(self.uid, "api /age/get")])

	async def test_only_the_user_themself_can_see_it(self) :
		for viewer in (None, uidgenerator().create()) :
			with self.subTest(viewer=viewer), self.assertRaises(HTTPException) as refused :
				await self.call(self.uid, viewer_id=viewer)
			self.assertEqual(refused.exception.status_code, 403)
		self.assertEqual(DobAccessLogTransactions().count_for_user(self.uid), 0)

	async def test_an_unknown_user_logs_nothing(self) :
		other = uidgenerator().create()
		result = await self.call(other, viewer_id=other)
		self.assertNotIn("date_of_birth", result)
		self.assertEqual(DobAccessLogTransactions().count_for_user(other), 0)


if __name__ == "__main__" :
	unittest.main()
