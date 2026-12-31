import datetime
import logging
from datetime import datetime, timedelta, timezone

import sqlalchemy.exc
from sqlalchemy import Select, Update, and_, text
from sqlalchemy.exc import SQLAlchemyError

from classes.encryption import Encryption
from classes.iphash import hash_fingerprint, hash_ip
from databases import current as db
from databases.current import IdVerification, Users, Warnings
from databases.exceptions.CommitError import CommitError
from databases.exceptions.PendingRemoval import PendingRemoval
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ConfigTransactions import ConfigTransactions
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from resources.data.config_variables import GDPR_REMOVAL_GRACE_DAYS, IP_RETENTION_DAYS


# Holds the join history that was unlinked from its members (classes.support.RetentionPolicy). Never expires:
# deleting this user would delete all of that history with it.
ANONYMOUS_USER_ID = 1


class UserTransactions(DatabaseTransactions) :


	def add_user_empty(self, userid: int, overwrite=False) :
		with self.createsession() as session :
			userdata: Users = self.get_user(userid, deleted=True, session=session)

			if userdata:
				#to fix error, overwrite was removed.
				return False
			item = db.Users(uid=userid)
			if overwrite :
				session.merge(item)
			else:
				session.add(item)
			try :
				self.commit(session)
			except CommitError :
				# Another thread (API, server sync) added the same user in between (AGEVERIFIER-6G).
				if self.get_user(userid, deleted=True) is not None :
					return False
				raise
			return item


	def add_user_full(self, userid, dob, guildname, override=False, guild_id: int = None) :
		"""guild_id is the server verifying the user, recorded in age_verifications; leave it out for a
		write that isn't a verification (a format fix, say)."""
		with self.createsession() as session :
			try :
				userdata: Users = self.get_user(userid, deleted=override)
				if userdata is not None :
					self.update_user_dob(userid, dob, guildname, guild_id=guild_id)
					return False
				# noinspection PyTypeChecker
				item = db.Users(uid=userid, entry=datetime.now(tz=timezone.utc), date_of_birth=Encryption().encrypt(dob),
				                server=guildname)
				session.add(item)
				self.commit(session)
				logging.info(f"User {userid} added to database in {guildname}")
				self._record_verification(userid, guild_id, guildname)
				return True
			except ValueError :
				return False


	def update_user_dob(self, userid: int, dob: str, guildname: str, override=False, guild_id: int = None) :
		"""guild_id is the server verifying the user, see add_user_full."""
		with self.createsession() as session :
			userdata: Users = self.get_user(userid, deleted=override, session=session)
			if userdata is None :
				self.add_user_full(userid, dob, guildname, guild_id=guild_id)
				return False
			# noinspection PyTypeChecker
			userdata.date_of_birth = Encryption().encrypt(dob)
			userdata.entry = datetime.now(tz=timezone.utc)
			userdata.server = guildname
			userdata.deleted_at = None
			self.commit(session)
			logging.info(f"Dob updated for {userid} in {guildname}")
			self._record_verification(userid, guild_id, guildname)
			if userdata.date_of_birth is None :
				return False
			return True


	@staticmethod
	def _record_verification(userid: int, guild_id: int | None, guildname: str) :
		if guild_id is None :
			return
		from databases.transactions.AgeVerificationTransactions import AgeVerificationTransactions
		AgeVerificationTransactions().record(int(userid), int(guild_id), guildname)


	def update_user(self, uid: int, entry: datetime = None, date_of_birth: str = None, server: str = None, ip_address: str = None, device_fingerprint: str = None, override=False) :
		with self.createsession() as session :
			user = self.get_user(uid, deleted=override)
			data = {
				"entry"         : entry,
				"date_of_birth" : date_of_birth,
				"server"        : server
			}
			# Hashed here rather than by the caller so a raw address cannot reach the
			# columns or the log line below. A malformed address hashes to None and is
			# dropped rather than recorded.
			if ip_address is not None :
				hashes = hash_ip(ip_address)
				if hashes is not None :
					data.update(hashes)
					data["ip_recorded_at"] = datetime.now(tz=timezone.utc)
			# Same for the fingerprint: only the peppered digest is ever stored.
			if device_fingerprint is not None :
				digest = hash_fingerprint(device_fingerprint)
				if digest is not None :
					data["device_fingerprint"] = digest
					data["fingerprint_recorded_at"] = datetime.now(tz=timezone.utc)
			for field, value in data.items() :
				if field == 'date_of_birth' and value is not None :
					encrypted_value = Encryption().encrypt(value)
					setattr(user, field, encrypted_value)
				elif value is not None :
					setattr(user, field, value)
			session.merge(user)
			self.commit(session)
			# Field names only: the values include the plaintext date of birth.
			changed = [field for field, value in data.items() if value is not None]
			logging.info(f"Updated {uid} fields: {', '.join(changed)}")


	def soft_delete(self, userid: int, guildname: str) :
		with self.createsession() as session :

			try :
				userdata: Users = self.get_user(userid, deleted=True, session=session)
				if userdata is None :
					return False
				userdata.deleted_at = datetime.now()
				self.commit(session)
				logging.info(f"User {userid} soft-deleted by {guildname} ")
				return True
			except sqlalchemy.exc.IntegrityError :
				session.rollback()
				return False


	def get_pending_removal(self, userid: int) -> datetime | None :
		"""When a soft-deleted user's data is due to be purged, or None if no removal is pending.

		The purge itself runs on a 12 hour loop, so the record goes on or shortly after this
		moment rather than exactly at it - phrase anything shown to a user accordingly.
		"""
		userdata: Users = self.get_user(userid, deleted=True)
		if userdata is None or userdata.deleted_at is None :
			return None
		return userdata.deleted_at + timedelta(days=GDPR_REMOVAL_GRACE_DAYS)


	def refuse_if_pending_removal(self, userid: int) -> None :
		"""Raises PendingRemoval if the user asked for their data to be removed.

		Staff approval paths call this before storing a date of birth: update_user_dob clears
		deleted_at, so without the check a staff click would undo the member's erasure request.
		"""
		if self.get_pending_removal(userid) is not None :
			raise PendingRemoval(userid)


	def cancel_removal(self, userid: int) -> bool :
		"""Cancels a pending removal at the user's own request. True if one was cancelled."""
		with self.createsession() as session :
			userdata: Users = self.get_user(userid, deleted=True, session=session)
			if userdata is None or userdata.deleted_at is None :
				return False
			userdata.deleted_at = None
			self.commit(session)
			logging.info(f"Pending removal for {userid} cancelled by the user")
			return True


	def permanent_delete(self, userid: int, guildname: str) :
		with self.createsession() as session :
			from databases.transactions.ServerTransactions import ServerTransactions

			try :
				ServerTransactions().delete_all_user(user_id=userid, only_delete_owner=True)

				userdata: Users = self.get_user(userid, deleted=True)
				if userdata is None :
					return False
				session.delete(userdata)
				self.commit(session)
				logging.info(f"User {userid} permanently deleted by {guildname} ")
				return True
			except (sqlalchemy.exc.IntegrityError, CommitError) as e :
				# commit() turns every database error into CommitError.
				logging.error(f"Could not permanently delete user {userid}: {e!r}", exc_info=True)
				session.rollback()
				return False


	def get_user(self, userid: int, deleted: bool = False, session = None) :
		if session:
			if deleted :
				return session.scalar(Select(Users).where(Users.uid == userid))
			return session.scalar(Select(Users).where(and_(Users.uid == userid, Users.deleted_at.is_(None))))
		with self.createsession() as session :
			if deleted :
				return session.scalar(Select(Users).where(Users.uid == userid))
			return session.scalar(Select(Users).where(and_(Users.uid == userid, Users.deleted_at.is_(None))))


	def get_all_users(self, dob_only: bool = False) :
		with self.createsession() as session :
			if dob_only :
				return session.scalars(Select(Users).where(Users.date_of_birth != None)).all()
			userdata = session.scalars(Select(Users).outerjoin(IdVerification, Users.uid == IdVerification.uid)).all()
			session.close()
			return userdata


	def update_entry_date(self, userid) :
		with self.createsession() as session :

			try :
				userdata = session.scalar(Select(Users).where(Users.uid == userid))
				userdata.entry = datetime.now()
				self.commit(session)
			except SQLAlchemyError :
				session.rollback()
				session.close()


	def update(self, ) :
		raise NotImplementedError


	def config_unique_remove(self, guildid: int, key: str) :
		with self.createsession() as session :

			if ConfigTransactions().key_exists_check(guildid, key) is False :
				return False
			exists = session.scalar(Select(db.Config).where(db.Config.guild == guildid, db.Config.key == key.upper()))
			session.delete(exists)
			self.commit(session)
			ConfigData().load_guild(guildid)
			return True


	def user_exists(self, userid: int) :
		with self.createsession() as session :
			exists = session.scalar(
				Select(db.Users).where(db.Users.uid == int(userid)))
			session.close()
			if exists is None :
				return False
			return True, exists

	# Warning related functions

	def user_add_warning(self, userid: int, reason: str) :
		with self.createsession() as session :

			item = db.Warnings(uid=userid, reason=reason, type="WARN")
			session.add(item)
			self.commit(session)
			return True


	def user_add_watchlist(self, userid: int, reason: str) :
		with self.createsession() as session :

			item = db.Warnings(uid=userid, reason=reason, type="WATCH")
			session.add(item)
			self.commit(session)
			return True


	def user_get_warnings(self, userid: int, warning_type: str) :
		with self.createsession() as session :

			warning_dict = {}
			warning_list = []
			warnings = session.scalars(
				Select(Warnings).where(Warnings.uid == userid, Warnings.type == warning_type.upper()).order_by(Warnings.uid)).all()
			session.close()
			if len(warnings) == 0 :
				return False
			for warning in warnings :
				warning_dict[warning.id] = warning.reason
				warning_list.append(warning.id)
			return warning_list, warning_dict


	def user_remove_warning(self,warning_id: int) :
		with self.createsession() as session :

			warning = session.scalar(Select(Warnings).where(Warnings.id == warning_id))
			session.delete(warning)
			self.commit(session)

	def get_all_expired(self):
		with self.createsession() as session:
			# Fetches users that have not updated their entry in over 365 days
			return session.execute(text("select uid, entry from users where entry < NOW() - INTERVAL '365 days' and uid <> :anonymous"),
			                       {"anonymous" : ANONYMOUS_USER_ID}).all()

	def clear_expired_ips(self) :
		"""
		Wipes the stored IP hashes of every user whose address was last seen more
		than IP_RETENTION_DAYS ago.

		This runs well ahead of the 365 day record expiry on purpose: a rotated
		address stops being worth correlating long before the row itself expires,
		so there is no reason to keep the digests around for the full year.

		:return: the number of users cleared.
		"""
		with self.createsession() as session :
			result = session.execute(
				Update(Users)
				.where(Users.ip_recorded_at < datetime.now(tz=timezone.utc) - timedelta(days=IP_RETENTION_DAYS))
				.values(ip_hash=None, ip_prefix_24=None, ip_prefix_20=None, ip_prefix_16=None, ip_recorded_at=None)
			)
			# Device fingerprints are kept for the same window, on their own timestamp.
			fingerprints = session.execute(
				Update(Users)
				.where(Users.fingerprint_recorded_at < datetime.now(tz=timezone.utc) - timedelta(days=IP_RETENTION_DAYS))
				.values(device_fingerprint=None, fingerprint_recorded_at=None)
			)
			self.commit(session)
			logging.info(f"Cleared stored IP hashes for {result.rowcount} users and device fingerprints for {fingerprints.rowcount}.")
			return result.rowcount


	def get_all_soft_deleted(self, expired=False):
		with self.createsession() as session:
			if expired:
				# Fetches users whose grace period has run out. The interval comes from the same
				# constant get_pending_removal uses, so the date we promise the user is the date
				# we actually delete on.
				return session.scalars(text(
					f"select uid from users where deleted_at < NOW() - INTERVAL '{GDPR_REMOVAL_GRACE_DAYS}' DAY")).all()

			# Fetches users that have been soft deleted
			return session.scalars(Select(Users).where(Users.deleted_at.is_not(None))).all()

	def check_duplicate_ips(self, ip_hash: str, exclude_uid: int = None) :
		"""
		Finds other users who last verified from the same address.

		:param ip_hash: the digest from check_ip.
		:param exclude_uid: the user being verified, who would otherwise match themselves.
		:return: the matching users, empty if there are none.
		"""
		# Without this an empty digest becomes "ip_hash IS NULL", which matches every
		# user who has no address recorded rather than matching nothing.
		if not ip_hash :
			return []

		with self.createsession() as session :
			# Users waiting out their /gdpr removal grace period are hidden, so they must not
			# surface to staff as alts; their hashes go with the row when the purge runs.
			query = Select(Users).where(Users.ip_hash == ip_hash, Users.deleted_at.is_(None))
			if exclude_uid is not None :
				query = query.where(Users.uid != exclude_uid)
			return session.scalars(query).all()

	def check_duplicate_fingerprints(self, fingerprint_digest: str, exclude_uid: int = None) :
		"""
		Finds other users who last verified from the same browser.

		:param fingerprint_digest: the digest from classes.iphash.hash_fingerprint.
		:param exclude_uid: the user being verified, who would otherwise match themselves.
		:return: the matching users, empty if there are none.
		"""
		# Same guard as check_duplicate_ips: an empty digest must match nothing, not every NULL.
		if not fingerprint_digest :
			return []

		with self.createsession() as session :
			# Same as check_duplicate_ips: users pending removal are hidden.
			query = Select(Users).where(Users.device_fingerprint == fingerprint_digest, Users.deleted_at.is_(None))
			if exclude_uid is not None :
				query = query.where(Users.uid != exclude_uid)
			return session.scalars(query).all()