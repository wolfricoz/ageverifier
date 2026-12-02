import logging

from sqlalchemy import Select, delete, func, text

from databases.current import DobAccessLog
from databases.transactions.DatabaseTransactions import DatabaseTransactions


class DobAccessLogTransactions(DatabaseTransactions) :
	"""Records each API read of a decrypted date of birth (see DobAccessLog)."""

	def record(self, uid: int, viewer: int | None, source: str) -> None :
		"""Never raises: failing to log a read must not break the page that asked for it."""
		try :
			with self.createsession() as session :
				session.add(DobAccessLog(uid=uid, viewer=viewer, source=source))
				self.commit(session)
		except Exception as e :
			logging.warning(f"[DobAccessLog] Could not record a read of {uid}'s date of birth: {e}")

	def get_for_user(self, uid: int) -> list[DobAccessLog] :
		with self.createsession() as session :
			return list(session.scalars(Select(DobAccessLog).where(DobAccessLog.uid == uid)
			                            .order_by(DobAccessLog.accessed_at.desc())).all())

	def count_for_user(self, uid: int) -> int :
		with self.createsession() as session :
			return session.scalar(Select(func.count()).select_from(DobAccessLog).where(DobAccessLog.uid == uid))

	def prune(self, days: int) -> int :
		"""Deletes rows older than `days`; returns how many went."""
		if not isinstance(days, int) or days <= 0 :
			raise ValueError("days must be a positive integer")
		with self.createsession() as session :
			result = session.execute(delete(DobAccessLog).where(
				DobAccessLog.accessed_at < text("now() - INTERVAL '1 day' * :days").bindparams(days=days)))
			self.commit(session)
			return result.rowcount
