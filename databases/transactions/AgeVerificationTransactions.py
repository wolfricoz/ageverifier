import logging
from datetime import datetime, timezone

from sqlalchemy import Select, exists

from databases.current import AgeVerifications
from databases.exceptions.CommitError import CommitError
from databases.transactions.DatabaseTransactions import DatabaseTransactions


class AgeVerificationTransactions(DatabaseTransactions) :
	"""The servers that verified each user (see AgeVerifications), so every one of them can look it up."""

	def record(self, uid: int, guild_id: int, guild_name: str = None) -> None :
		"""
		Records that guild_id verified uid, or refreshes the row if it already had. The user row must
		already exist; UserTransactions.update_user_dob calls this once it has written the date of birth.
		"""
		for attempt in range(2) :
			with self.createsession() as session :
				row = session.scalar(Select(AgeVerifications).where(AgeVerifications.uid == uid,
				                                                    AgeVerifications.guild == guild_id))
				if row is None :
					session.add(AgeVerifications(uid=uid, guild=guild_id, guild_name=guild_name))
				else :
					row.last_verified_at = datetime.now(tz=timezone.utc)
					if guild_name :
						row.guild_name = guild_name
				try :
					self.commit(session)
				except CommitError :
					# Another thread inserted the same pair in between; the second pass updates that row.
					if attempt :
						raise
					continue
				logging.info(f"Recorded age verification of {uid} in {guild_id}")
				return

	def verified_in(self, uid: int, guild_id: int) -> bool :
		with self.createsession() as session :
			return bool(session.scalar(Select(exists().where(AgeVerifications.uid == uid,
			                                                 AgeVerifications.guild == guild_id))))

	def get_for_user(self, uid: int) -> list[AgeVerifications] :
		"""Every server that verified the user, most recent first."""
		with self.createsession() as session :
			return list(session.scalars(Select(AgeVerifications)
			                            .where(AgeVerifications.uid == uid)
			                            .order_by(AgeVerifications.last_verified_at.desc(),
			                                      AgeVerifications.id.desc())).all())
