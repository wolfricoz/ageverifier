"""Fills in the placeholders in a server's messages.

Every message a server can edit (join, verification completed, leave, the website verification reply, the reminder
DM, the ID note code, denial reasons) goes through render(), so they all take the same placeholders, listed in
MESSAGE_PLACEHOLDERS. Only `{name}` with a known name is replaced. Anything else in braces stays as typed, so a stray
`{` or a `{rules}` a server wrote never breaks the message, and nothing reaches into Python objects the way
str.format would.

A message sent by DM gets plain names instead of mentions where a mention wouldn't render outside the server
(the lobby channel).
"""
import re
from collections.abc import Callable, Mapping
from datetime import datetime

import discord

from resources.data.config_variables import DISCORD_MESSAGE_LIMIT

PLACEHOLDER = re.compile(r"\{(\w+)\}")


def render(template: str, context: Mapping[str, str | Callable[[], str]]) -> str :
	"""Replaces each known {placeholder}. A value can be a function, called only when the template uses it,
	so a lookup such as the minimum age only runs for messages that ask for it."""
	cache: dict[str, str] = {}

	def replace(match: re.Match) -> str :
		name = match.group(1)
		if name not in context :
			return match.group(0)
		if name not in cache :
			value = context[name]
			cache[name] = str(value() if callable(value) else value)
		return cache[name]

	return PLACEHOLDER.sub(replace, template or "")


def fit(text: str, room: int = DISCORD_MESSAGE_LIMIT) -> str :
	"""Trims text to room characters, ending in an ellipsis, so a message never has to be split. A split message
	repeats its buttons on every part."""
	if room <= 0 :
		return ""
	if len(text) <= room :
		return text
	return text[:room - 1] + "…"


def _minimum_age(guild_id: int) -> str :
	from databases.transactions.AgeRoleTransactions import AgeRoleTransactions
	# A server without age roles has no minimum of its own; 18 is the age every server starts from.
	return str(AgeRoleTransactions().get_minimum_age(guild_id) or 18)


def _lobby(guild: discord.Guild, dm: bool) -> str :
	from databases.transactions.ConfigData import ConfigData
	channel = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, "server_join_channel"))
	if channel is None :
		return "the lobby"
	return f"#{channel.name}" if dm else channel.mention


def member_context(user: discord.abc.User, guild: discord.Guild, dm: bool = False) -> dict :
	"""The placeholders for a message about this member in this server. dm=True when the message goes to the
	member's DMs."""
	return {
		"user"         : user.mention,
		"user_name"    : lambda : user.name,
		"user_id"      : user.id,
		"server"       : guild.name,
		"member_count" : lambda : guild.member_count or 0,
		"lobby"        : lambda : _lobby(guild, dm),
		"min_age"      : lambda : _minimum_age(guild.id),
	}


def id_note_context(user: discord.abc.User, guild: discord.Guild) -> dict :
	"""member_context plus the placeholders only the ID note code has."""
	return {
		**member_context(user, guild, dm=True),
		"server_word" : guild.name.split(" ")[0],
		"year"        : datetime.now().strftime("%Y"),
	}


def dm_footer(guild: discord.Guild) -> str :
	"""Added under a server's message sent by DM. Members are in many servers, and the DM itself doesn't say which
	server it came from."""
	return f"\n-# Sent from **{guild.name}**"


def stored_message(guild_id: int, key: str) -> str :
	"""The server's text for a message, or DEFAULT_MESSAGES' text when it never set one (or cleared it)."""
	from databases.transactions.ConfigData import ConfigData
	from resources.data.config_variables import DEFAULT_MESSAGES
	value = ConfigData().get_key_or_none(guild_id, key)
	if isinstance(value, str) and value.strip() :
		return value
	return DEFAULT_MESSAGES.get(key.lower(), "")
