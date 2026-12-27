import asyncio
import logging
import os
from datetime import UTC, datetime

import discord
from discord import app_commands

from classes.jsonmaker import Configer
# from classes.databaseController import StaffDbTransactions
from classes.singleton import Singleton
from databases.transactions.ServerTransactions import ServerTransactions, as_utc


class PremiumRequired(app_commands.CheckFailure) :
	"""Raised by check_premium once the user has been told; the error handler adds nothing to it."""


class AccessControl(metaclass=Singleton) :
	staff: dict = {

	}

	# Guild id -> premium expiry (UTC). Expiry is checked on every lookup, so premium ends on time
	# instead of at the next reload.
	_premium_until: dict[int, datetime] = {}

	def __init__(self) :
		self.add_staff_to_dict()

	def reload(self) :
		self.add_staff_to_dict()
		self.add_premium_guilds_to_list()

	def add_staff_to_dict(self) :
		self.staff = {}
		# Future: Implement staff mechanism.
		# staff_members = StaffDbTransactions().get_all()
		staff_members= []
		for staff in staff_members :
			role = staff.role.lower()
			if role in self.staff :
				self.staff[role].append(staff.uid)
				continue
			self.staff[role] = [staff.uid]
		logging.info("Staff information has been reloaded:")

	@property
	def premium_guilds(self) -> list[int] :
		now = datetime.now(tz=UTC)
		return [guild_id for guild_id, until in self._premium_until.items() if until > now]

	def add_premium_guilds_to_list(self):
		now = datetime.now(tz=UTC)
		premium_until = {}
		for guild in ServerTransactions().get_all(id_only=False) :
			if guild.premium is None :
				continue
			# astimezone, not replace: the column is timezone-aware, and relabelling a non-UTC
			# value as UTC shifted the expiry by the database session's offset.
			until = as_utc(guild.premium)
			if until > now :
				premium_until[guild.guild] = until
		# Swapped in one go so a lookup never sees a half-built cache.
		self._premium_until = premium_until
		logging.info("Premium guilds have been reloaded")

	def access_owner(self, user_id: int) -> bool :
		return True if user_id == int(os.getenv('OWNER')) else False

	def access_all(self, user_id: int) -> bool :
		return True if user_id in self.staff.get('dev', []) or user_id in self.staff.get('rep', []) else False

	def access_dev(self, user_id: int) -> bool :
		return True if user_id in self.staff.get('dev', []) else False

	def check_access(self, role="") :
		def pred(interaction: discord.Interaction) -> bool:
			match role.lower() :
				case "owner" :
					return self.access_owner(interaction.user.id)
				case "dev" :
					return self.access_dev(interaction.user.id)
				case _ :
					return self.access_all(interaction.user.id)
		return app_commands.check(pred)

	def check_blacklist(self):
		async def pred(interaction: discord.Interaction) -> bool:
			if await Configer.is_user_blacklisted(interaction.user.id):
				return False
			return True

		return app_commands.check(pred)

	def check_premium(self) :
		async def is_premium_check(interaction: discord.Interaction) -> bool :
			if self.is_premium(interaction.guild.id) :
				return True
			from classes.premium import premium_only  # it imports this module
			name = interaction.command.qualified_name
			await premium_only(interaction, f"`/{name}`", f"blocked_{name.replace(' ', '_')}")
			raise PremiumRequired(f"/{name} needs premium")
		return app_commands.check(is_premium_check)

	def is_premium(self, guild_id: int):
		if os.getenv('DEBUG') == "true":
			logging.info(f"[DEBUG]: {guild_id} checking for premium status in list: {self.premium_guilds}")
		until = self._premium_until.get(guild_id)
		return until is not None and until > datetime.now(tz=UTC)


async def apply_premium_dates(premium_by_guild: dict[int, datetime]) -> list[int] :
	"""
	Stores the dashboard's premium dates and refreshes the premium cache when any changed, so a new
	subscriber gets premium straight away instead of at the next 10-minute config reload.
	Used by both the dashboard's push (PUT /premium/update) and the bot's hourly pull.
	"""
	changed = await asyncio.to_thread(ServerTransactions().set_premium_bulk, premium_by_guild)
	if changed :
		await asyncio.to_thread(AccessControl().add_premium_guilds_to_list)
	return changed
