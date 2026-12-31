import logging
from datetime import datetime, timedelta

from sqlalchemy import Select, or_

from classes.encryption import Encryption
from databases.current import IdVerification
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from databases.transactions.UserTransactions import UserTransactions


class VerificationTransactions(DatabaseTransactions) :

	def id_exists(self, userid: int) -> bool :
		with self.createsession() as session :
			return session.query(IdVerification).where(IdVerification.uid == userid).count() > 0

	def get_id_info(self, userid: int, session = None) -> IdVerification | None :
		if session:
			return session.scalar(Select(IdVerification).where(IdVerification.uid == userid))
		with self.createsession() as session :
			return session.scalar(Select(IdVerification).where(IdVerification.uid == userid))


	def update_check(self, userid, reason: str = None, idcheck=True, server=None) :
		with self.createsession() as session :
			userdata = session.scalar(Select(IdVerification).where(IdVerification.uid == userid))
			if userdata is None :
				return VerificationTransactions().add_idcheck(userid, reason, idcheck, server)
			userdata.reason = reason
			userdata.idcheck = idcheck
			self.commit(session)
			return userdata

	def add_idcheck(self, userid: int, reason: str = None, idcheck=True, server=None) :
		with self.createsession() as session :
			if self.id_exists(userid) :
				return VerificationTransactions().get_id_info(userid, session)
			UserTransactions().add_user_empty(userid, True)
			idinfo = VerificationTransactions().get_id_info(userid)
			logging.info(idinfo)
			# if idinfo is not None :
			# 	return idinfo
			idcheck = IdVerification(uid=userid, reason=reason, idcheck=idcheck, server=server)
			session.add(idcheck)
			self.commit(session)
			return idcheck

	def set_idcheck_to_true(self, userid: int, reason, server=None) -> bool :
		with self.createsession() as session :
			userdata: IdVerification = session.scalar(Select(IdVerification).where(IdVerification.uid == userid))
			if userdata is None :
				VerificationTransactions().add_idcheck(userid, reason, idcheck=True, server=server)
				return True
			if userdata.idcheck :
				return False
			if userdata.idverified:
				return False
			userdata.idcheck = True
			userdata.reason = reason
			self.commit(session)
			return True

	def set_idcheck_to_false(self, userid: int, server=None) :
		with self.createsession() as session :
			userdata: IdVerification = session.scalar(Select(IdVerification).where(IdVerification.uid == userid))
			if userdata is None :
				VerificationTransactions().add_idcheck(userid, idcheck=False, server=server)
				return
			userdata.idcheck = False
			userdata.reason = None
			self.commit(session)

	def idverify_add(self, userid: int, dob: str, guildname, idcheck=True) :
		with self.createsession() as session :
			UserTransactions().add_user_empty(userid, True)
			idcheck = IdVerification(uid=userid, verifieddob=Encryption().encrypt(dob), idverified=idcheck)
			session.add(idcheck)
			self.commit(session)
			UserTransactions().update_user_dob(userid, dob, guildname=guildname)

	def idverify_update(self, userid, dob: str, guildname, idverified=True, server=None, guild_id: int = None) :
		"""Raises PendingRemoval if the user asked for their data to be removed; staff can't undo that."""
		UserTransactions().refuse_if_pending_removal(userid)
		with self.createsession() as session :

			userdata = session.scalar(Select(IdVerification).where(IdVerification.uid == userid))
			if userdata is None :
				# verification.uid references users; someone ID verified before ever submitting a date of
				# birth has no user row yet, and the insert below would fail on the foreign key.
				UserTransactions().add_user_empty(userid, True)
				verification = IdVerification(uid=userid, reason="User ID Verified", idcheck=False, idverified=idverified, verifieddob=Encryption().encrypt(dob), server=server)
				session.add(verification)
				self.commit(session)
				UserTransactions().update_user_dob(userid, dob, guildname=guildname, override=True, guild_id=guild_id)
				return
			userdata.verifieddob = Encryption().encrypt(dob)
			userdata.idverified = idverified
			userdata.idcheck = False
			userdata.reason = "User ID Verified"
			self.commit(session)
			UserTransactions().update_user_dob(userid, dob, guildname=guildname, override=True, guild_id=guild_id)

	def update_verification(self, uid: int, reason: str = None, idcheck: bool = None,
	                        idverified: bool = None, verifieddob: str = None, server: str = None, idmessage: int = None) :
		with self.createsession() as session :
			verification = self.get_id_info(uid, session=session)
			if not isinstance(verification, IdVerification):
				UserTransactions().add_user_empty(uid, True)
				verification = IdVerification(uid=uid, reason="No check found, added to allow id verification.", idcheck=False)
				session.add(verification)

			data = {
				"reason"      : reason,
				"idcheck"     : idcheck,
				"idverified"  : idverified,
				"verifieddob" : verifieddob,
				"server"      : server,
				"idmessage"   : idmessage,

			}

			for field, value in data.items() :
				if field == 'verifieddob' and value is not None :
					encrypted_value = Encryption().encrypt(value)
					setattr(verification, field, encrypted_value)
				elif field == "idmessage" and value is not None :
					setattr(verification, field, value)
					setattr(verification, "idmessagecreated", datetime.now())
				elif value is not None :
					setattr(verification, field, value)

			session.merge(verification)
			self.commit(session)
			# Field names only: the reason and the date of birth are encrypted in the database.
			logging.info(f"Updated verification for {uid}: {', '.join(field for field, value in data.items() if value is not None)}")

	def remove_idmessage(self, uid: int) :
		with self.createsession() as session :
			verification = self.get_id_info(uid, session=session)
			if verification is None :
				return

			verification.idmessage = None
			verification.idmessagecreated = None

			session.merge(verification)
			self.commit(session)
			logging.info(f"Removed idmessage for {uid}")


	def get_expired_idmessages(self, max_age: timedelta) -> list[IdVerification] :
		"""
		ID images still waiting in a member's DMs after max_age. A record with a message but no
		created time predates idmessagecreated, so its age is unknown and it counts as expired.
		"""
		cutoff = datetime.now() - max_age
		with self.createsession() as session :
			return list(session.scalars(Select(IdVerification).where(
				IdVerification.idmessage.is_not(None),
				or_(IdVerification.idmessagecreated < cutoff, IdVerification.idmessagecreated.is_(None)),
			)).all())

	def get_all(self, ) :
		with self.createsession() as session :
			return session.query(IdVerification).all()

	# def migrate(self):
	# 	with self.createsession() as session :
	# 		records = self.get_all()
	# 		for record in records :
	# 			if record.idverified is False or record.verifieddob is None:
	# 				continue
	# 			try:
	# 				dt = record.verifieddob
	# 				if isinstance(record.verifieddob, str) :
	# 					dt = datetime.strptime(record.verifieddob, "%Y-%m-%d %H:%M:%S")
	# 				formatted_date = dt.strftime("%m/%d/%Y")
	# 			except Exception as e:
	# 				logging.warning(f"failed to convert verifieddob to datetime for {record.uid} with {record.verifieddob}: {e}")
	# 				continue
	# 			self.update_verification(record.uid, record.reason, record.idcheck, record.idverified, formatted_date, record.server)

