"""The full copy of a member's data for /gdpr data (GDPR Art. 15).

The DM keeps a short summary (build_summary, kept under Discord's 2000 character limit); build_export makes
the complete export that goes with it as a text file, since everything together doesn't fit in one Discord
message. It covers every AgeVerifier table keyed to the member, plus the bot-wide user blacklist in
settings/config.json.

Three things are counted rather than copied, as they are also about other people (GDPR Art. 15(4)):
moderation notes and staff warnings, which server staff write, and alternate account matches, which point
at other members' accounts. The member can ask for more through a support ticket.

RMRbot's tables share the database but belong to RMRbot, so they aren't part of this export.
"""
import json
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select

from classes.encryption import Encryption
from classes.gdpr import pending_removal_date
from classes.jsonmaker import config_path
from databases.current import (AgeVerifications, DobAccessLog, IdVerification, JoinHistory, LobbyData,
                               LoggedMessage, MemberNotes, Servers, Staff, Timers, Users, Warnings, WebsiteData)
from databases.transactions.AgeVerificationTransactions import AgeVerificationTransactions
from databases.transactions.DatabaseTransactions import DatabaseTransactions
from databases.transactions.DobAccessLogTransactions import DobAccessLogTransactions
from databases.transactions.MemberNoteTransactions import MemberNoteTransactions
from databases.transactions.UserTransactions import UserTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions

DISCORD_MESSAGE_LIMIT = 2000
# The servers that verified the member are the one list in the DM that grows without bound.
VERIFIED_IN_LIMIT = 600


@dataclass
class AltSummary :
	"""How many other accounts share the member's IP or device hash; never which accounts."""
	ip: int = 0
	device: int = 0
	both: int = 0

	@property
	def total(self) -> int :
		return self.ip + self.device + self.both

	def describe(self) -> str :
		if not self.total :
			return "None"
		return (f"{self.total} other account{'s' if self.total != 1 else ''} "
		        f"(by IP address only: {self.ip}, by device only: {self.device}, by both: {self.both})")


def alt_summary(session, user: Users) -> AltSummary :
	"""
	Counts the accounts staff would be shown as possible alts of the member, matched the way
	classes.alts.find_alts does it: the same IP hash or the same device hash, leaving out accounts
	that are pending removal.

	Only the counts leave this function: which accounts matched is data about those accounts too.
	"""
	conditions = []
	if user.ip_hash :
		conditions.append(Users.ip_hash == user.ip_hash)
	if user.device_fingerprint :
		conditions.append(Users.device_fingerprint == user.device_fingerprint)
	summary = AltSummary()
	if not conditions :
		return summary
	query = (select(Users.ip_hash, Users.device_fingerprint)
	         .where(Users.uid != user.uid, Users.deleted_at.is_(None), or_(*conditions)))
	for ip_hash, fingerprint in session.execute(query).all() :
		same_ip = bool(user.ip_hash) and ip_hash == user.ip_hash
		same_device = bool(user.device_fingerprint) and fingerprint == user.device_fingerprint
		if same_ip and same_device :
			summary.both += 1
		elif same_ip :
			summary.ip += 1
		else :
			summary.device += 1
	return summary


def on_user_blacklist(user_id: int) -> bool | None :
	"""Whether the member is on the bot-wide user blacklist; None when the file can't be read."""
	try :
		with open(config_path) as file :
			entries = json.load(file).get("user_blacklist", [])
	except (OSError, ValueError, AttributeError) :
		return None
	return user_id in entries or str(user_id) in entries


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
		blacklisted = on_user_blacklist(user_id)
		staff_role = session.scalar(select(Staff.role).where(Staff.uid == user_id).limit(1))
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
			f"On AgeVerifier's user blacklist: {'Unknown' if blacklisted is None else 'Yes' if blacklisted else 'No'}",
			*([f"AgeVerifier staff role: {staff_role}"] if staff_role else []),
		])

		verification: IdVerification | None = session.get(IdVerification, user_id)
		lines += _section("ID check and ID verification", [
			f"On the ID check list: {'Yes' if verification.idcheck else 'No'}",
			f"Reason given by staff: {verification.reason or '-'}",
			f"ID verified: {'Yes' if verification.idverified else 'No'}",
			f"Date of birth from your ID: {encryption.decrypt(verification.verifieddob) if verification.verifieddob else '-'}",
			f"Server: {verification.server or '-'}",
			f"ID verification request: message {verification.idmessage or '-'}, posted {_when(verification.idmessagecreated)}",
		] if verification else [])

		lines += _section("Servers that verified you", [
			f"{server(row.guild, row.guild_name)}: first {_when(row.created_at)}, last {_when(row.last_verified_at)}"
			for row in rows(AgeVerifications, AgeVerifications.created_at)])

		lines += _section("Join history", [
			f"{server(row.gid)}: {row.status}, joined {_when(row.created_date)}, verified {_when(row.verification_date)}"
			f"{f', log message {row.message_id}' if row.message_id else ''}"
			for row in rows(JoinHistory, JoinHistory.created_date)])

		lines += _section("Network and device", [
			"We never store your IP address or device details themselves. Before anything is saved they are",
			"turned into one-way keyed hashes, and the originals are not kept. The hashes are used to spot",
			"alternate accounts and are deleted 30 days after they were recorded.",
			f"IP address hash: {user.ip_hash or '-'} (recorded {_when(user.ip_recorded_at)})",
			f"IP range hashes (/24, /20, /16): {user.ip_prefix_24 or '-'}, {user.ip_prefix_20 or '-'}, {user.ip_prefix_16 or '-'}",
			f"Browser fingerprint hash: {user.device_fingerprint or '-'} (recorded {_when(user.fingerprint_recorded_at)})",
		])

		alts = alt_summary(session, user)
		lines += _section("Accounts linked to yours", [
			f"Other accounts with the same IP address hash or device hash as yours: {alts.describe()}",
			"When you verify through our website, server staff are shown these accounts as possible alternate",
			"accounts. Only the number is given here, because the matches are also data about those accounts.",
			"Open a ticket in our support server if you want to know more. Matches are worked out from the",
			"hashes above, so they end when those are deleted.",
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

		lines += _section("Servers you own that use AgeVerifier", [
			f"{row.name or 'Unknown server'} ({row.guild}), owner name on record: {row.owner or '-'}"
			for row in session.scalars(select(Servers).where(Servers.owner_id == user_id).order_by(Servers.guild)).all()])

		notes = session.scalar(select(func.count()).select_from(MemberNotes).where(MemberNotes.uid == user_id))
		notes_written = session.scalar(select(func.count()).select_from(MemberNotes).where(MemberNotes.author == user_id))
		warnings = dict(session.execute(select(Warnings.type, func.count()).where(Warnings.uid == user_id)
		                                .group_by(Warnings.type)).all())
		lines += _section("Records kept by server staff", [
			f"Moderation notes: {notes}",
			f"Staff warnings: {warnings.get('WARN', 0)}; watchlist entries: {warnings.get('WATCH', 0)}",
			"Staff write these and they can mention other people, so they are not copied here. Open a ticket",
			"in our support server to see them.",
			*([f"Moderation notes you wrote as server staff (about other members, so not copied): {notes_written}"]
			  if notes_written else []),
		])

		lines += _section("Bot posts about your age in server log channels (deleted if you ask for removal)", [
			f"{server(row.guild)}: {row.type}, channel {row.channel}, message {row.message}, posted {_when(row.created_date)}"
			for row in rows(LoggedMessage, LoggedMessage.created_date)])

		lines += _section("Not in this file", [
			"If you log in to our website with Discord, it keeps your Discord profile (name, avatar, email if",
			"shared) and recent logins. See or delete it on the website's profile page.",
		])
	return "\n".join(lines) + "\n"


def _verified_in(names: list[str], limit: int) -> str :
	text = ", ".join(names) if names else "None"
	if len(text) > limit :
		text = text[:limit].rsplit(", ", 1)[0] + f" and more ({len(names)} in total)"
	return text


def build_summary(user_id: int, mention: str, invite: str) -> str | None :
	"""The DM for /gdpr data, at most DISCORD_MESSAGE_LIMIT characters; None when nothing is stored."""
	# deleted=True: a user with a pending removal still has their data on file for the rest of
	# the grace period, so a subject access request has to return it rather than claim it is gone.
	user_data = UserTransactions().get_user(user_id, deleted=True)
	if user_data is None :
		return None
	id_verified = VerificationTransactions().get_id_info(user_id)
	removal_date = pending_removal_date(user_id)
	with DatabaseTransactions().createsession() as session :
		alts = alt_summary(session, user_data)

	# Only the number: the notes are written by each server's staff, and their content is
	# handed out through a support ticket rather than posted straight into the DM.
	note_count = MemberNoteTransactions().count_for_user(user_id)
	notes_line = f"\nModeration notes: {note_count}"
	if note_count > 0 :
		notes_line += f" (to view your moderation notes, open a ticket in our [support server]({invite}))"
	# The same for the accounts matched to this one: they are also data about those accounts.
	alts_line = f"\nAccounts linked to yours by IP address or device: {alts.describe()}"
	if alts.total :
		alts_line += f" (no account names are shared; to ask about them, open a ticket in our [support server]({invite}))"
	ip_line = (f"\nIP address: stored only as a one-way hash, the address itself is not kept "
	           f"(recorded {_when(user_data.ip_recorded_at)})" if user_data.ip_hash else "\nIP address: none stored")
	device_line = (f"\nDevice data: a one-way hash of your browser fingerprint, used to spot alternate accounts "
	               f"(recorded {_when(user_data.fingerprint_recorded_at)})"
	               if user_data.device_fingerprint else "\nDevice data: none stored")
	verified_names = [verification.guild_name or str(verification.guild)
	                  for verification in AgeVerificationTransactions().get_for_user(user_id)]
	dob_lookups = DobAccessLogTransactions().count_for_user(user_id)

	def compose(verified_in: str) -> str :
		return (f"**__User Data Request__**"
		        f"\nUser: {mention}({user_id})"
		        f"\ndate of birth (decrypted): {Encryption().decrypt(user_data.date_of_birth) if user_data.date_of_birth is not None else 'Not set'}"
		        f"\nLast server: {user_data.server if user_data.server is not None else 'Not set'}"
		        f"\nVerified in: {verified_in}"
		        f"\nID Verified: {'Yes' if id_verified and id_verified.idverified else 'No'}"
		        f"\nOn the ID check list: {'Yes' if id_verified and id_verified.idcheck else 'No'}"
		        f"\nPending removal: {f'Yes, scheduled for on or shortly after {removal_date}' if removal_date else 'No'}"
		        f"{notes_line}"
		        f"\nDate of birth lookups through our API (last year): {dob_lookups}"
		        f"{ip_line}"
		        f"{device_line}"
		        f"{alts_line}"
		        f"\n\nThe attached file has everything AgeVerifier stores about you, including when each server verified you, "
		        f"your join history, the IP address and device hashes, and your ID check details."
		        f"\n\n-# Note: All personal data is encrypted and stored securely. If you have any questions or concerns please contact the developer `ricostryker` or join our [support server]({invite}) and open a ticket.")

	message = compose(_verified_in(verified_names, VERIFIED_IN_LIMIT))
	if len(message) > DISCORD_MESSAGE_LIMIT :
		# Everything is in the attached file, so the list of servers is the part to give up.
		message = compose(f"{len(verified_names)} servers, listed in the attached file")
	if len(message) > DISCORD_MESSAGE_LIMIT :
		message = message[:DISCORD_MESSAGE_LIMIT - 40].rsplit("\n", 1)[0] + "\n\n(The rest is in the attached file.)"
	return message
