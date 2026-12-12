import logging

import discord
from discord.ext import commands
from discord_py_utilities.exceptions import NoPermissionException

import databases.current
from classes.AgeCalculations import AgeCalculations
from classes.encryption import Encryption
from classes.kernel.LocalCacheStorage import LocalCacheStorage
from classes.lobbyprocess import LobbyProcess
from classes.lobbytimers import LobbyTimers
from classes.permissions_notice import PermissionNotice
from classes.verification.setup_check import VerificationNotSetUp, member_message, missing_verification_settings, \
	notify_staff
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.exceptions.PendingRemoval import PendingRemoval
from databases.transactions.AgeRoleTransactions import AgeRoleTransactions
from databases.transactions.ConfigData import ConfigData
from databases.transactions.HistoryTransactions import JoinHistoryTransactions
from databases.transactions.UserTransactions import UserTransactions
from views.buttons.approvalbuttons import ApprovalButtons


class VerificationProcess :
	def __init__(self,
	             bot: commands.Bot,
	             member: discord.Member,
	             guild: discord.Guild,
	             day: str,
	             month: str,
	             year: str,
	             age: int | str,
	             reverify = False,
	             alts: list = None,
	             risk = None
	             ) :
		self.bot = bot
		self.member = member
		self.user_record = None
		self.guild = guild
		self.day = day
		self.month = month
		self.year = year
		self.age = age
		self.mod_channel = None
		self.id_channel = None
		self.discrepancy = None
		self.id_check_info = None
		self.error = None
		self.dob = None
		self.years = None
		self.reverify = reverify
		self.cache = LocalCacheStorage()
		# The date of birth to display as "Recorded" in a dob_mismatch idcheck.
		# Set to the DB record when the DB check trips, or the cached value when the cache check trips.
		self.recorded_dob = None
		# [Online Verification Only] Other users who verified from the same address or device, as
		# classes.alts.AltMatch, see classes.alts.find_alts.
		self.alts = alts
		# [Online Verification Only] classes.verification.risk.RiskScore for the approval embed.
		self.risk = risk

	async def verify(self) -> str :
		try :
			# === Data validation starts here ===
			await self.load_data()
			if isinstance(self.age, str):
				self.age = int(self.age.strip())
			dob = await AgeCalculations.validate_user_info(self.member, self.age, f"{self.month}/{self.day}/{self.year}",
			                                               self.mod_channel)

			self.dob = dob
			agechecked, years = AgeCalculations.agechecker(self.age, dob)
			self.years = years
			self.age = int(self.age)
			# Check if member is underaged or below minimum age
			if self.check_underage(years):
				return self.discrepancy



			# Check if users made any mistakes; prevent unnecessary ID checks.
			if self.check_typos(agechecked):
				return self.discrepancy

			self.cache.add_submission(self.member.id, dob)


			# Checks if the member is below the minimum age for the server.
			if self.check_minimum_age():
				return self.discrepancy

			if self.check_id_record():
				return self.discrepancy

			# Checks if member has a date of birth in the database, and if the date of births match.
			if self.check_record(dob):
				return self.discrepancy
			# Checks the cache to see what the user recently gave. Reset with each restart (weekly)
			if self.check_local_cache():
				return self.discrepancy


			# To be added: Check username for suspicious patterns.
			if self.discrepancy:
				return self.discrepancy
			self.cache.add_submission(self.member.id, dob, overwrite=True)
			# === Validation finished, we now start processing the member ===
			# A removal requested after this verification started (an online link opened earlier, say)
			# must not be undone by an automatic approval or put in front of staff.
			UserTransactions().refuse_if_pending_removal(self.member.id)
			automatic_status = ConfigData().get_key_or_none(self.guild.id, "automatic_verification")
			if automatic_status and (automatic_status == "ENABLED" or self.reverify) :
				await LobbyProcess.approve_user(self.guild, self.member, dob, self.age, "automatic_verification",
				                                reverify=self.reverify)
				return "Thank you for submitting your age and date of birth! You’ve been automatically verified and granted access."

			await AgeCalculations.check_history(self.guild.id, self.member, self.mod_channel)
			LobbyTimers().add_cooldown(self.guild.id, self.member.id, ConfigData().get_key_int_or_zero(self.guild.id, 'COOLDOWN'))
			logging.info(f"Verification validated: {self.member.id} with reverify: {self.reverify}")
			approval_buttons = ApprovalButtons(age=self.age, dob=dob, user=self.member, reverify=self.reverify, alts=self.alts, risk=self.risk)
			await approval_buttons.send_message(self.guild, self.member, self.mod_channel)

			return "Your age and date of birth have been submitted successfully. A staff member will review your verification shortly to ensure everything checks out."

		except (discord.Forbidden, NoPermissionException) :
			# The member can't fix this, so tell staff and give the member a message about what happens next.
			await PermissionNotice.notify(self.guild, channel=self.mod_channel, purpose="post the approval message")
			self.error = ("AgeVerifier is missing permissions in this server, so your verification could not be sent to the staff. "
			              "The staff have been told; please try again later.")
			logging.warning(f"AgeVerifier is missing permissions to process a verification in {self.guild.id}.")
			return self.error
		except PendingRemoval :
			self.error = ("You have asked AgeVerifier to delete your data, so nothing was stored. To cancel the "
			              "removal and verify, start verification again with the button in the server.")
			logging.info(f"Verification for {self.member.id} in {self.guild.id} stopped: removal pending.")
			return self.error
		except VerificationNotSetUp as e :
			# Staff haven't set the channels verification needs; the member can't fix that.
			await notify_staff(self.guild, e.missing)
			self.error = member_message(e.missing)
			logging.info(f"Verification in {self.guild.id} is not set up, missing: {e.missing}")
			return self.error
		except discord.NotFound :
			self.error = "AgeVerifier could not fetch one of the channels, please use `/config view` and check if the channels still exist, and if AgeVerifier has permissions to view them."
			logging.warning(f"AgeVerifier could not fetch one of the channels, please use `/config view` and check if the channels still exist, and if AgeVerifier has permissions to view them.")
			return self.error

		except ValueError:
			self.error = "AgeVerifier could not read your date of birth. Please enter it as mm/dd/yyyy (dd/mm/yyyy also works when the day is 13 or higher)."
			return self.error

		except Exception as e :
			self.error = "Ageverified failed to validate your date of birth due to an unknown error. Please reach out to the devs."
			logging.warning(e, exc_info=True)
			return self.error





	async def load_data(self) :
		"""Loads the data for the verification process and verifies it."""
		if self.age is None or self.day is None or self.month is None or self.year is None or self.member is None or self.guild is None :
			raise Exception("Missing data for verification: " +
			                f"age: {self.age}, day: {self.day}, month: {self.month}, year: {self.year}, member: {self.member}, guild: {self.guild}")
		self.user_record: databases.current.Users = UserTransactions().get_user(self.member.id)
		if missing := missing_verification_settings(self.guild.id) :
			raise VerificationNotSetUp(missing)
		mod_lobby = ConfigData().get_key_int_or_zero(self.guild.id, "approval_channel")
		id_log = ConfigData().get_key_int_or_zero(self.guild.id, "verification_failure_log")
		self.mod_channel = self.guild.get_channel_or_thread(mod_lobby)
		self.id_channel = self.guild.get_channel_or_thread(id_log)
		if self.id_channel is None :
			self.id_channel = await self.guild.fetch_channel(id_log)
		if self.mod_channel is None :
			self.mod_channel = await self.guild.fetch_channel(mod_lobby)

	def check_underage(self, years) :
		"""Checks if the member is underage."""
		if int(self.age) < 18 or int(years) < 18 :
			JoinHistoryTransactions().update(self.member.id, self.guild.id, JoinHistoryStatus.IDCHECK)
			self.discrepancy = "underage"
			return True
		return None

	def check_minimum_age(self) :
		"""Checks if the member is below the minimum age."""
		minimum_age = AgeRoleTransactions().get_minimum_age(self.guild.id)
		if minimum_age and self.age < minimum_age :
			self.discrepancy = "below_minimum_age"
			return True
		return None

	def check_typos(self, agechecked) :
		"""Checks if the member has any typos in their age."""
		if self.age > 200 :
			self.discrepancy = "age_too_high"
			return True

		if agechecked == 1 or agechecked == -1 :
			self.discrepancy = "mismatch"
			return True

		if agechecked > 1 or agechecked < -1 :
			self.discrepancy = "no_match"
			return True
		return None

	def check_record(self, dob) :
		"""Checks if the member has a date of birth in the database, and if the date of births match."""
		if AgeCalculations.check_date_of_birth(self.user_record, dob) is False :
			self.discrepancy = "dob_mismatch"
			self.recorded_dob = Encryption().decrypt(self.user_record.date_of_birth)
			return True
		return None

	def check_local_cache(self):
		"""Compares the submission against the last one this process saw from the member.

		Only consulted when there is no stored date of birth to check against. A member
		whose submission matches their database record has already been checked against
		the authoritative value, and a stale in-memory entry from an earlier typo must not
		override that - doing so produced ID checks reading "Given: X Recorded: X" for
		members who had just corrected themselves.
		"""
		if self.user_record is not None and self.user_record.date_of_birth is not None:
			return None
		cached_dob = self.cache.get_submission(self.member.id)
		if not cached_dob:
			return None
		if cached_dob != self.dob:
			self.discrepancy = "dob_mismatch"
			self.recorded_dob = cached_dob
			return True
		return None


	def check_id_record(self) :
		"""Checks if the member is on the id list. Returns True only when they are."""

		if id_check_info := AgeCalculations.id_check_or_id_verified(self.member) :
			self.discrepancy = "id_check"
			self.id_check_info = id_check_info
			return True
		return None
