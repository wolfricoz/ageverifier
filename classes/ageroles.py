import logging

import discord
from discord_py_utilities.messages import send_message

from classes.support.queue import Queue
from databases.transactions.ConfigData import ConfigData


async def change_age_roles(guild: discord.Guild, user: discord.Member, age, remove = False, reverify=False) :
	"""Adds the age roles to the user and removes the age roles that are not in the range if remove is True."""

	# Building the role list
	roles = ConfigData().get_key(guild.id, "VERIFICATION_ADD_ROLE", {})
	excluded_roles = []
	if remove :
		excluded_roles = ConfigData().get_key(guild.id, "auto_update_excluded_roles", [])

	roles = {key: value for key, value in roles.items() if key not in excluded_roles}
	logging.info(roles)
	add_roles = []
	remove_roles = []

	if isinstance(user, discord.User):
		user = guild.get_member(user.id)

	# Check which roles are applicable and which are not, then fetch them
	for key, value in roles.items() :
		if user is None:
			return
		if isinstance(key, str):
			key = int(key)
		role = guild.get_role(key)
		if role is None :
			# Deleted in Discord. A None in the list would stop every role after it from being added.
			logging.info(f"Age role {key} no longer exists in {guild.name}, skipped.")
			continue
		if value['MIN'] <= age <= value['MAX']:
			if role not in user.roles:
				add_roles.append(role)
			continue
		if role not in user.roles :
			continue
		remove_roles.append(role)
	# Apply the roles if user exists and roles exist.
	if user is None:
		logging.warning("User is none, they may have left the server.")
		return
	if len(add_roles) > 0:
		try:
			await user.add_roles(*add_roles, reason="Verification Successful!")
		except Exception as e:
			logging.warning(f"Failed to add roles to {user.mention} in {guild.name}: {e}", exc_info=True)
	if reverify :
		await add_reverification_roles(guild, user)

	if not remove :
		return
	if len(remove_roles) < 1 :
		return
	try:
		await user.remove_roles(*remove_roles)
	except Exception as e:
		logging.warning(f"Failed to remove age roles from {user.mention} in {guild.name}: {e}", exc_info=True)

	mod_lobby = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, "approval_channel"))
	if mod_lobby is None:
		return
	Queue().add(send_message(mod_lobby, f"[AGE ROLES UPDATED] {user.mention} has been given the roles: {', '.join([role.name for role in add_roles])} and removed the roles: {', '.join([role.name for role in remove_roles])}"), priority=0)


async def add_reverification_roles(guild: discord.Guild, user: discord.Member) :
	"""Adds the configured reverification roles that still exist."""
	logging.info("Reverification detected, adding reverification roles.")
	rev_roles = ConfigData().get_key(guild.id, "reverification_role")
	if rev_roles is None :
		return
	if not isinstance(rev_roles, list) :
		rev_roles = [rev_roles]
	roles = [role for role in (guild.get_role(role_id) for role_id in rev_roles) if role]
	if not roles :
		return
	try :
		await user.add_roles(*roles, reason="Reverification Roles Added")
	except Exception as e :
		logging.warning(f"Failed to add reverify roles to {user.mention} in {guild.name}: {e}", exc_info=True)
