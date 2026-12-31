import json
import logging
import os
import re
from abc import ABC, abstractmethod
from datetime import datetime

import discord
from dateutil.relativedelta import relativedelta
from discord_py_utilities.messages import send_message

from classes.responses import send_response
import databases.current
from classes.encryption import Encryption
from databases.transactions.ConfigData import ConfigData
from databases.transactions.VerificationTransactions import VerificationTransactions
from resources.data.DobPatterns import DobPatterns


# Future: [QUALITY] AgeCalculations is an ABC with @abstractmethod methods that all have real bodies and are called directly (AgeCalculations.dob_to_age(...)); it is never subclassed. Drop ABC/@abstractmethod, make it a plain utility class.
class AgeCalculations(ABC) :

	@staticmethod
	@abstractmethod
	def check_date_of_birth(userdata, dob) :
		if userdata is None or userdata.date_of_birth is None :
			return True
		recorded = Encryption().decrypt(userdata.date_of_birth)
		try :
			# Older records aren't all mm/dd/yyyy; '3-11-2002' put members on the ID list for giving the same date again.
			recorded = AgeCalculations.dob_regex(AgeCalculations.add_slashes_to_dob(recorded))
		except ValueError :
			pass
		return recorded == dob

	@staticmethod
	@abstractmethod
	async def check_history(guild_id, user, channel) :
		"""Checks legacy history of RMR lobby"""
		if guild_id != int(os.getenv("RMR_ID")) :
			return
		count = 0
		hf = []
		with open('config/history.json', 'r') as f :
			history = json.load(f)
		for a in history :
			if count > 5 :
				await channel.send(f"{user.mention} More than 5 messages, search the user for the rest.")
				break
			if history[a]['author'] == user.id :
				hf.append(f"{user.mention}({user.id}) Posted at: `{history[a]['created']}`\n"
				          f"{history[a]['content']}")
				count += 1
		if count > 0 :
			lh = "\n".join(hf)
			await channel.send(f"```[Lobby History]``` {lh}")

	@staticmethod
	@abstractmethod
	def id_check_or_id_verified(user: discord.Member | discord.User) :
		userinfo: databases.current.IdVerification = VerificationTransactions().get_id_info(user.id)
		if userinfo is None :
			return False
		if userinfo.idverified :
			return False
		if userinfo.idcheck :
			return userinfo
		return False

	@staticmethod
	@abstractmethod
	async def id_check(guild, user: discord.Member) :
		userinfo: databases.current.IdVerification = VerificationTransactions().get_id_info(user.id)
		idlog = ConfigData().get_key_int(guild.id, "verification_failure_log")
		idchannel = guild.get_channel_or_thread(idlog)
		if userinfo is None :
			return False
		if userinfo.idcheck :
			await send_message(idchannel,
			                   f"[Info] {user.mention} is on the ID list with reason: {userinfo.reason}. Please ID the user before letting them through.")
			return True
		return False

	@staticmethod
	@abstractmethod
	async def validate_user_info(user, age: int, dateofbirth: str, channel: discord.TextChannel,
	                             location="server_join_channel") :
		try:
			agevalid = int(age)
		except ValueError:
			await channel.send(
				f"{user.mention} failed in verification at age: {age} {dateofbirth}")
			raise ValueError("Failed to validate age. Please enter the age in numbers.")
		validated_dob = AgeCalculations.validate_dob(dateofbirth)
		if validated_dob is None :
			await send_message(channel,
			                   f"[{location} info] {user.mention} failed in verification at date of birth: {age} {dateofbirth}")
			raise ValueError("Failed to validate date of birth. Please enter it as mm/dd/yyyy (dd/mm/yyyy also works when the day is 13 or higher)")
		dateofbirth = AgeCalculations.dob_regex(dateofbirth)
		return dateofbirth

	@staticmethod
	@abstractmethod
	def validate_dob(date_of_birth: str) :
		try :
			date_of_birth = AgeCalculations.add_slashes_to_dob(date_of_birth)
		except Exception as e :
			logging.warning(f"Failed to add slashes to date of birth")
			pass

		dob_pattern = (
			r"(((0?[0-9])|(1[012]))([\/|\-|.])((0?[1-9])|([12][0-9])|(3[01]))([\/|\-|.])((20[012]\d|19\d\d)|(1\d|2[0123])))")
		return re.match(dob_pattern, date_of_birth)

	@staticmethod
	@abstractmethod
	def add_slashes_to_dob(dateofbirth) :
		# Check if any common separator already exists
		if not any(sep in dateofbirth.strip() for sep in [r"/", r"-", r"."]) :
			# Group 1: Month (01-12 or 1-12)
			# Group 2: Day (01-31 or 1-31)
			# Group 3: Year (4 digits starting with 19 or 20)
			pattern = DobPatterns.MANIPULATE

			deconstruct = re.search(pattern, dateofbirth)

			if deconstruct :
				# Now we can reliably use groups 1, 2, and 3
				month = deconstruct.group(1)
				day = deconstruct.group(2)
				year = deconstruct.group(3)
				return f"{month}/{day}/{year}"

		return AgeCalculations.swap_day_first(dateofbirth)

	@staticmethod
	def swap_day_first(dateofbirth: str) -> str :
		"""Turns DD/MM/YYYY into MM/DD/YYYY when the first number can only be a day (13-31).
		Members outside the US often enter 18/06/1997; that can't be read as month 18, so there is no ambiguity.
		Anything else is returned unchanged."""
		match = re.match(r"^\s*(\d{1,2})([/.-])(\d{1,2})\2(\d{4})\s*$", str(dateofbirth))
		if not match :
			return dateofbirth
		first, separator, second, year = match.groups()
		if 12 < int(first) <= 31 and 1 <= int(second) <= 12 :
			return f"{second}{separator}{first}{separator}{year}"
		return dateofbirth

	@staticmethod
	@abstractmethod
	def agechecker(age: int, date_of_birth: str) :
		dob = str(date_of_birth)
		dob_object = datetime.strptime(dob, "%m/%d/%Y")
		a = relativedelta(datetime.now(), dob_object)
		age_calculate = a.years - int(age)
		return age_calculate, a.years

	@staticmethod
	@abstractmethod
	def dob_to_age(dob) :
		# Stored dates of birth are not always normalised to slashes; dob_regex() accepts '-' and '.' too,
		# so mirror that here instead of crashing on e.g. '03-11-2002' (AGEVERIFIER-D7).
		# Older ID verifications also stored dates without separators ('12262008'); add_slashes_to_dob() reads those.
		dob = AgeCalculations.add_slashes_to_dob(str(dob).strip()).replace("-", "/").replace(".", "/")
		dob_object = datetime.strptime(dob, "%m/%d/%Y")
		today = datetime.now()
		age_output = relativedelta(today, dob_object)
		return age_output.years

	@staticmethod
	@abstractmethod
	def dob_regex(date_of_birth) :
		try :
			date_of_birth = AgeCalculations.swap_day_first(date_of_birth.replace("-", "/").replace(".", "/"))
			datetime.strptime(date_of_birth, "%m/%d/%Y")
			dob = str(date_of_birth)
			dob_object = re.search(DobPatterns.VALIDATE, dob)
			month = dob_object.group(1).zfill(2)
			day = dob_object.group(2).zfill(2)
			year = dob_object.group(3)
			fulldob = f"{month}/{day}/{year}"
			return fulldob
		except Exception as e:
			raise ValueError(f"Failed to validate date of birth, reason: {e}")

	@staticmethod
	@abstractmethod
	async def validatedob(arg2, interaction) -> bool | str :
		try:
			formatted = AgeCalculations.add_slashes_to_dob(arg2)
			dob = AgeCalculations.dob_regex(formatted)

		except AttributeError :
			await send_response(interaction, "Please fill in the date of birth field.")
			return False

		except ValueError :
			dob = "ValueError"
			await send_response(interaction, "Please enter the date of birth as mm/dd/yyyy (dd/mm/yyyy also works when the day is 13 or higher).")
			return False

		return dob
