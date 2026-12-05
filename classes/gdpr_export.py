"""The full copy of a member's data for /gdpr data (GDPR Art. 15).

The DM keeps a short summary; this builds the complete export that goes with it as a text file, since
everything together doesn't fit in one Discord message. It covers every AgeVerifier table keyed to the
member. Two things are counted rather than copied, as they are written by server staff and can be about
other people too: moderation notes and staff warnings. The member gets those through a support ticket.
RMRbot's tables share the database but belong to RMRbot, so they aren't part of this export.
"""
from datetime import datetime

from sqlalchemy import func, select

from classes.encryption import Encryption
from classes.gdpr import pending_removal_date
from databases.current import (AgeVerifications, DobAccessLog, IdVerification, JoinHistory, LobbyData,
                               LoggedMessage, MemberNotes, Servers, Timers, Users, Warnings, WebsiteData)
from databases.transactions.DatabaseTransactions import DatabaseTransactions


def _when(moment: datetime | None) -> str :
	return moment.strftime("%Y-%m-%d %H:%M") if moment else "-"


def _section(title: str, lines: list[str]) -> list[str] :
	return ["", f"== {title} ==", *(lines or ["None"])]


def build_export(user_id: int) -> str | None :
	"""The member's data as plain text, or None when nothing is stored about them."""
	encryption = Encryption()
	with DatabaseTransactions().createsession() as session :
		user = session.get(Users, user_id)
		if user is None :
			return None

		def rows(model, *order) :
			return session.scalars(select(model).where(model.uid == user_id).order_by(*order)).all()

		server_names = dict(session.execute(select(Servers.guild, Servers.name)).all())

		def server(guild_id: int, fallback: str | None = None) -> str :
			return f"{server_names.get(guild_id) or fallback or 'Unknown server'} ({guild_id})"

		removal_date = pending_removal_date(user_id)
		lines = [
			"AgeVerifier: your data",
			f"Discord user ID: {user_id}",
			f"Exported: {datetime.now().strftime('%Y-%m-%d %H:%M')} (times below are UTC)",
		]
		lines += _section("Your record", [
			f"First stored: {_when(user.entry)}",
			f"Date of birth: {encryption.decrypt(user.date_of_birth) if user.date_of_birth else 'Not set'}",
			f"Last server that verified you: {user.server or 'Not set'}",
			f"Pending removal: {f'Yes, on or shortly after {removal_date}' if removal_date else 'No'}",
		])

		verification: IdVerification | None = session.get(IdVerification, user_id)
		lines += _section("ID check and ID verification", [
			f"On the ID check list: {'Yes' if verification.idcheck else 'No'}",
			f"Reason given by staff: {verification.reason or '-'}",
			f"ID verified: {'Yes' if verification.idverified else 'No'}",
			f"Date of birth from your ID: {encryption.decrypt(verification.verifieddob) if verification.verifieddob else '-'}",
			f"Server: {verification.server or '-'}",
		] if verification else [])

		lines += _section("Servers that verified you", [
			f"{server(row.guild, row.guild_name)}: first {_when(row.created_at)}, last {_when(row.last_verified_at)}"
			for row in rows(AgeVerifications, AgeVerifications.created_at)])

		lines += _section("Join history", [
			f"{server(row.gid)}: {row.status}, joined {_when(row.created_date)}, verified {_when(row.verification_date)}"
			for row in rows(JoinHistory, JoinHistory.created_date)])

		lines += _section("Network and device", [
			"These are one-way keyed hashes, not your IP address or device details. They are used to spot",
			"alternate accounts and are deleted 30 days after they were recorded.",
			f"IP address hash: {user.ip_hash or '-'} (recorded {_when(user.ip_recorded_at)})",
			f"IP range hashes (/24, /20, /16): {user.ip_prefix_24 or '-'}, {user.ip_prefix_20 or '-'}, {user.ip_prefix_16 or '-'}",
			f"Browser fingerprint hash: {user.device_fingerprint or '-'} (recorded {_when(user.fingerprint_recorded_at)})",
		])

		lines += _section("Verifications in progress", [
			*(f"In a server lobby: age {row.age}, date of birth "
			  f"{encryption.decrypt(row.dob) if row.dob else '-'}, started {_when(row.created_date)}"
			  for row in rows(LobbyData, LobbyData.created_date)),
			*(f"Website link for {server(row.gid)}: created {_when(row.created_date)}, opened {_when(row.opened)}, "
			  f"verified {_when(row.verified)}"
			  for row in rows(WebsiteData, WebsiteData.created_date)),
		])

		lines += _section("Timed roles", [
			f"{server(row.guild)}: role {row.role}, given {_when(row.created_at)} for {row.removal} hours"
			f"{f', reason: {row.reason}' if row.reason else ''}"
			for row in rows(Timers, Timers.created_at)])

		lines += _section("Date of birth lookups through our API", [
			f"{_when(row.accessed_at)}: {row.source}{f', shown to {row.viewer}' if row.viewer else ''}"
			for row in rows(DobAccessLog, DobAccessLog.accessed_at)])

		posts = session.scalar(select(func.count()).select_from(LoggedMessage).where(LoggedMessage.uid == user_id))
		notes = session.scalar(select(func.count()).select_from(MemberNotes).where(MemberNotes.uid == user_id))
		warnings = dict(session.execute(select(Warnings.type, func.count()).where(Warnings.uid == user_id)
		                                .group_by(Warnings.type)).all())
		lines += _section("Records kept by server staff", [
			f"Moderation notes: {notes}",
			f"Staff warnings: {warnings.get('WARN', 0)}; watchlist entries: {warnings.get('WATCH', 0)}",
			"Staff write these and they can mention other people, so they are not copied here. Open a ticket",
			"in our support server to see them.",
			f"Bot posts about your age in server log channels (deleted if you ask for removal): {posts}",
		])

		lines += _section("Not in this file", [
			"If you log in to our website with Discord, it keeps your Discord profile (name, avatar, email if",
			"shared) and recent logins. See or delete it on the website's profile page.",
		])
	return "\n".join(lines) + "\n"
