from collections import Counter
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import Select, delete, func

from databases.current import PremiumOffers, Servers
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from databases.transactions.ServerTransactions import ServerTransactions


class OfferEvent(StrEnum) :
	"""What happened with a premium offer."""
	# A server without premium was shown an offer.
	SHOWN = "shown"
	# Staff pressed the offer's button.
	CLICKED = "clicked"
	# A premium server was reminded of a feature it already has. Kept apart, so it never counts as an offer.
	TIP = "tip"


class PremiumOfferTransactions(DatabaseTransactions) :
	"""Records which premium offers a server saw (classes.premium), and counts them for the report."""

	def record(self, guild_id: int, source: str, event: OfferEvent) -> None :
		# The hourly sync may not have recorded a guild that just added the bot.
		if ServerTransactions().get(guild_id) is None :
			ServerTransactions().add(guild_id, reload=False)
		with self.createsession() as session :
			session.add(PremiumOffers(guild=guild_id, source=source, event=str(event)))
			self.commit(session)

	def seen_since(self, guild_id: int, source: str, since: datetime) -> bool :
		"""Whether the server saw this offer, or its tip, after `since`. Clicks don't count."""
		with self.createsession() as session :
			return session.scalar(Select(PremiumOffers.id).where(
				PremiumOffers.guild == guild_id, PremiumOffers.source == source,
				PremiumOffers.event != OfferEvent.CLICKED, PremiumOffers.created_at >= since).limit(1)) is not None

	def counts(self, start: datetime, end: datetime) -> dict[str, dict[str, int]] :
		"""Per source, how often the offer was shown and clicked in the window, most shown first."""
		with self.createsession() as session :
			rows = session.execute(
				Select(PremiumOffers.source, PremiumOffers.event, func.count(PremiumOffers.id))
				.where(PremiumOffers.created_at >= start, PremiumOffers.created_at < end,
				       PremiumOffers.event != OfferEvent.TIP)
				.group_by(PremiumOffers.source, PremiumOffers.event)).all()
		result = {}
		for source, event, total in rows :
			result.setdefault(source, {"shown" : 0, "clicked" : 0})[event] = total
		return dict(sorted(result.items(), key=lambda item : item[1]["shown"], reverse=True))

	def converted(self, since: datetime, now: datetime = None) -> dict[str, int] :
		"""Servers that have premium now and saw an offer after `since`, counted by the last source they saw.

		Offers only go to servers without premium, so having it now means it started after the offer. The bot
		only knows the end date of premium, so a free trial counts the same as a paid plan.
		"""
		with self.createsession() as session :
			rows = session.execute(
				Select(PremiumOffers.guild, PremiumOffers.source)
				.join(Servers, Servers.guild == PremiumOffers.guild)
				.where(PremiumOffers.created_at >= since, PremiumOffers.event == OfferEvent.SHOWN,
				       Servers.premium > (now or datetime.now(tz=UTC)))
				.order_by(PremiumOffers.created_at, PremiumOffers.id)).all()
		return dict(Counter({guild : source for guild, source in rows}.values()).most_common())

	def clean_table(self, days: int) -> int :
		"""Deletes offers older than `days`."""
		with self.createsession() as session :
			result = session.execute(delete(PremiumOffers).where(
				PremiumOffers.created_at < datetime.now(tz=UTC) - timedelta(days=days)))
			self.commit(session)
			return result.rowcount
