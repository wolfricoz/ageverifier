from datetime import UTC, datetime

from sqlalchemy import Select, delete

from databases.current import InviteUsage, Servers
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from databases.transactions.ServerTransactions import ServerTransactions


class InviteUsageTransactions(DatabaseTransactions) :
	"""Use counts of each server's invites, recorded by the invite refresh (see InviteUsage)."""

	def sync(self, invites_by_guild: dict[int, list[tuple[str, int]]], now: datetime = None) -> None :
		"""Records the live invites of these guilds, as {guild id: [(code, uses), ...]}.

		A new invite gets a row, an invite whose count went up gets last_used set to now, and a row whose
		invite is no longer live is deleted. Guilds left out are not touched, so a guild whose invites
		could not be fetched keeps its rows. One session for every guild: the refresh runs every 10 minutes.
		"""
		if not invites_by_guild :
			return
		now = now or datetime.now(tz=UTC)
		with self.createsession() as session :
			# A guild without a servers row (just added, not synced yet) would fail the foreign key and the batch.
			known = set(session.scalars(Select(Servers.guild).where(Servers.guild.in_(invites_by_guild))).all())
			rows = {}
			for row in session.scalars(Select(InviteUsage).where(InviteUsage.guild.in_(known))).all() :
				rows[(row.guild, row.code)] = row
			for guild_id in known :
				live = {}
				for code, uses in invites_by_guild[guild_id] :
					live[code] = uses or 0
				for code, uses in live.items() :
					row = rows.get((guild_id, code))
					if row is None :
						session.add(InviteUsage(guild=guild_id, code=code, uses=uses, first_seen=now))
						continue
					if uses > row.uses :
						row.last_used = now
					row.uses = uses
				gone = [row.id for (row_guild, code), row in rows.items() if row_guild == guild_id and code not in live]
				if gone :
					session.execute(delete(InviteUsage).where(InviteUsage.id.in_(gone)))
			self.commit(session)

	def get_for_guild(self, guild_id: int) -> dict[str, InviteUsage] :
		"""The guild's rows, by invite code."""
		with self.createsession() as session :
			return {row.code : row for row in session.scalars(Select(InviteUsage).where(InviteUsage.guild == guild_id))}

	def set_keep(self, guild_id: int, code: str, keep: bool, uses: int = 0) -> None :
		"""Marks an invite to be kept (or not). uses is the invite's live count, for an invite not recorded yet."""
		# The hourly sync may not have recorded a guild that just added the bot.
		if ServerTransactions().get(guild_id) is None :
			ServerTransactions().add(guild_id, reload=False)
		with self.createsession() as session :
			row = session.scalar(Select(InviteUsage).where(InviteUsage.guild == guild_id, InviteUsage.code == code))
			if row is None :
				row = InviteUsage(guild=guild_id, code=code, uses=uses or 0, first_seen=datetime.now(tz=UTC))
				session.add(row)
			row.keep = keep
			self.commit(session)

	def remove(self, guild_id: int, codes: list[str]) -> None :
		"""Deletes the rows of invites the cleanup just deleted."""
		if not codes :
			return
		with self.createsession() as session :
			session.execute(delete(InviteUsage).where(InviteUsage.guild == guild_id, InviteUsage.code.in_(codes)))
			self.commit(session)
