"""Invite cleanup: finds a server's unused invites, deletes them and logs what was deleted.

An invite counts as unused when it is older than the threshold and either was never used, or its use count
hasn't gone up for that long. Discord has no "last used" time, so the invite refresh (Tasks.refresh_invites)
records each invite's count in invite_usage through record_invite_usage, and the time it last went up.
Until the bot has watched an invite for the whole threshold, only the "never used" rule can match it.

Never deleted: the bot's own invite (servers.invite, used for rejoin and support links), invites staff marked
to keep (/invites keep), invites made by the bot, and invites made by members with an invite exempt role.
The vanity URL is not in the invite list Discord returns, so it is never touched either. Discord deletes
expired and used-up invites itself, so those never show up here.

Staff run the cleanup with /invites cleanup (preview, then confirm); premium servers can also have it run
every day (/invites auto, run by Tasks.cleanup_invites).
"""
import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import discord
from discord_py_utilities.invites import extract_invite_code

from classes.permissions_notice import PermissionNotice
from databases.transactions.ConfigData import ConfigData
from databases.transactions.InviteUsageTransactions import InviteUsageTransactions
from databases.transactions.ServerTransactions import ServerTransactions, as_utc
from resources.data.config_variables import INVITE_CLEANUP_LISTED, INVITE_EXEMPT_ROLE_KEY

NEVER_USED = "never used"
NO_RECENT_USES = "no new uses"


@dataclass
class Candidate :
	"""An invite the cleanup would delete, and why."""
	invite: discord.Invite
	reason: str
	creator_left: bool = False


def own_invite_code(guild_id: int) -> str | None :
	"""The code of the invite the bot keeps for this server, if it has one."""
	server = ServerTransactions().get(guild_id)
	if server is None or not server.invite :
		return None
	return extract_invite_code(server.invite)


def select_unused(invites: list[discord.Invite], usage: dict, days: int, now: datetime, *, bot_user_id: int,
                  own_code: str | None, exempt_role_ids: set[int], creators: dict[int, discord.Member | None],
                  only_left: bool = False) -> list[Candidate] :
	"""Picks the invites to delete. usage maps invite codes to their InviteUsage rows; creators maps each
	inviter id to their member object, or None when they are no longer in the server."""
	cutoff = now - timedelta(days=days)
	candidates = []
	for invite in invites :
		row = usage.get(invite.code)
		if invite.code == own_code or (row is not None and row.keep) :
			continue
		inviter = invite.inviter
		if inviter is not None and inviter.id == bot_user_id :
			continue
		member = creators.get(inviter.id) if inviter is not None else None
		if member is not None and any(role.id in exempt_role_ids for role in member.roles) :
			continue
		creator_left = inviter is not None and member is None
		if only_left and not creator_left :
			continue
		# A brand new invite is never unused, whatever its count.
		if invite.created_at is None or invite.created_at > cutoff :
			continue
		if not invite.uses :
			candidates.append(Candidate(invite, NEVER_USED, creator_left))
			continue
		if row is not None and invite.uses > row.uses :
			# Used since the last refresh, which records the time.
			continue
		# last_used is never before first_seen, so this also says the bot watched the invite long enough.
		if row is not None and as_utc(row.last_used or row.first_seen) <= cutoff :
			candidates.append(Candidate(invite, NO_RECENT_USES, creator_left))
	return candidates


async def resolve_creators(guild: discord.Guild, invites: list[discord.Invite]) -> dict[int, discord.Member | None] :
	"""Each inviter's member object, or None when they left. Members missing from the cache are fetched, so a
	staff member with an exempt role is never taken for someone who left."""
	creators = {}
	for invite in invites :
		inviter = invite.inviter
		if inviter is None or inviter.id in creators :
			continue
		member = guild.get_member(inviter.id)
		if member is None :
			try :
				member = await guild.fetch_member(inviter.id)
			except discord.NotFound :
				member = None
		creators[inviter.id] = member
	return creators


async def find_unused(guild: discord.Guild, days: int, only_left: bool = False) -> list[Candidate] :
	"""The guild's unused invites. Raises discord.Forbidden without Manage Server."""
	invites = await guild.invites()
	usage = await asyncio.to_thread(InviteUsageTransactions().get_for_guild, guild.id)
	own_code = await asyncio.to_thread(own_invite_code, guild.id)
	creators = await resolve_creators(guild, invites)
	exempt = set(ConfigData().get_key(guild.id, INVITE_EXEMPT_ROLE_KEY, []) or [])
	return select_unused(invites, usage, days, datetime.now(tz=UTC), bot_user_id=guild.me.id, own_code=own_code,
	                     exempt_role_ids=exempt, creators=creators, only_left=only_left)


async def delete_invites(guild: discord.Guild, candidates: list[Candidate], actor: str) -> tuple[list[Candidate], list[Candidate]] :
	"""Deletes the invites; returns (deleted, failed). An invite that is already gone counts as deleted."""
	deleted, failed = [], []
	for candidate in candidates :
		try :
			await candidate.invite.delete(reason=f"Invite cleanup by {actor}: {candidate.reason}")
			deleted.append(candidate)
		except discord.NotFound :
			deleted.append(candidate)
		except discord.HTTPException as e :
			logging.info(f"Could not delete invite {candidate.invite.code} in {guild.id}: {e}")
			failed.append(candidate)
	await asyncio.to_thread(InviteUsageTransactions().remove, guild.id, [c.invite.code for c in deleted])
	return deleted, failed


def describe(candidate: Candidate, days: int) -> str :
	"""One invite as a line for the preview and the log."""
	invite = candidate.invite
	channel = f"<#{invite.channel.id}>" if invite.channel is not None else "an unknown channel"
	creator = invite.inviter.name if invite.inviter is not None else "unknown"
	if candidate.creator_left :
		creator += " (left)"
	made = f"<t:{int(invite.created_at.timestamp())}:d>" if invite.created_at else "unknown"
	reason = NEVER_USED if candidate.reason == NEVER_USED else f"no new uses in {days}+ days"
	return f"- `{invite.code}` in {channel} by {creator}, {invite.uses or 0} uses, made {made}: {reason}"


def describe_all(candidates: list[Candidate], days: int, limit: int = INVITE_CLEANUP_LISTED) -> str :
	lines = [describe(candidate, days) for candidate in candidates[:limit]]
	if len(candidates) > limit :
		lines.append(f"…and {len(candidates) - limit} more")
	return "\n".join(lines)


def log_channel(guild: discord.Guild) :
	"""Where cleanups are logged: the invite log, or the approval channel when there is none."""
	for key in ("invite_log", "approval_channel") :
		channel_id = ConfigData().get_channel_id(guild.id, key)
		channel = guild.get_channel_or_thread(channel_id) if channel_id else None
		if channel is not None :
			return channel
	return None


async def log_cleanup(guild: discord.Guild, actor: str, deleted: list[Candidate], failed: list[Candidate],
                      days: int) -> None :
	"""Posts what a cleanup deleted. Never raises."""
	channel = log_channel(guild)
	if channel is None or not deleted and not failed :
		return
	description = f"{actor} deleted {len(deleted)} unused invite{'s' if len(deleted) != 1 else ''} (threshold: {days} days)."
	if deleted :
		description += "\n" + describe_all(deleted, days)
	if failed :
		description += f"\n\nCould not delete {len(failed)}:\n" + describe_all(failed, days, limit=5)
	embed = discord.Embed(title="Invite cleanup", description=description[:4096], color=discord.Color.orange())
	try :
		await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
	except discord.HTTPException as e :
		logging.info(f"Could not post the invite cleanup log in {guild.id}: {e}")


async def scheduled_cleanup(guild: discord.Guild, days: int) -> None :
	"""The daily cleanup for a premium server that turned it on. Logs only when something was deleted."""
	try :
		candidates = await find_unused(guild, days)
		if not candidates :
			return
		deleted, failed = await delete_invites(guild, candidates, "the scheduled cleanup")
	except discord.Forbidden :
		await PermissionNotice.notify(guild, missing=["manage_guild"], purpose="delete unused invites (/invites auto)")
		return
	except discord.HTTPException as e :
		logging.info(f"Scheduled invite cleanup failed in {guild.id}: {e}")
		return
	logging.info(f"Scheduled invite cleanup deleted {len(deleted)} invites in {guild.id}")
	await log_cleanup(guild, "The scheduled cleanup", deleted, failed, days)


async def record_invite_usage(invites_by_guild: dict[int, list[discord.Invite]]) -> None :
	"""Stores the use counts the invite refresh just fetched. Never raises: the refresh must keep running."""
	counts = {guild_id : [(invite.code, invite.uses) for invite in invites if invite is not None]
	          for guild_id, invites in invites_by_guild.items() if isinstance(invites, list)}
	try :
		await asyncio.to_thread(InviteUsageTransactions().sync, counts)
	except Exception as e :
		logging.error(f"Could not record invite usage: {e}", exc_info=True)
