import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
from sqlalchemy import BigInteger, Boolean, DateTime, Enum, ForeignKey, Index, Integer, String, Text, UniqueConstraint, \
	create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from sqlalchemy.sql import func
from sqlalchemy.types import TypeDecorator
from sqlalchemy_utils import create_database, database_exists

from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.enums.loggedmessagetype import LoggedMessageType

load_dotenv('.env')
DB = os.getenv('DB')
DEBUG = os.getenv('TEST')

db_string = f"{DB}/rmrbotnew"
# Opening a connection per session cost ~38ms, and most DB calls run on the event loop, so that time blocked the bot.
# pool_timeout is short so an exhausted pool fails fast instead of freezing the loop; pre_ping and recycle replace
# connections the server or a firewall closed while they sat idle.
pool_options = {"pool_size" : 32, "max_overflow" : 8, "pool_timeout" : 5, "pool_pre_ping" : True, "pool_recycle" : 1800}
if DEBUG == "true" :
	# Every test run gets its own database, so parallel runs never share tables.
	os.environ.setdefault('TEST_DB_NAME', f"rmrtest_{uuid.uuid4().hex[:8]}_test")
	db_string = f"{DB}/{os.environ['TEST_DB_NAME']}"
engine = create_engine(db_string, echo=False, isolation_level="READ COMMITTED", **pool_options)
if not database_exists(engine.url) :
	create_database(engine.url)


def _reset_pool_after_fork() :
	"""A forked worker (gunicorn --preload) must not reuse the parent's pooled sockets; close=False leaves them to the parent."""
	engine.dispose(close=False)


if hasattr(os, "register_at_fork") :  # POSIX only; Windows has no fork
	os.register_at_fork(after_in_child=_reset_pool_after_fork)




class Base(DeclarativeBase) :
	pass


class Staff(Base) :
	__tablename__ = "staff"
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger)
	role: Mapped[str] = mapped_column(String(128))

	def __int__(self) :
		return self.id


# noinspection PyTypeChecker, PydanticTypeChecker
class Users(Base) :
	__tablename__ = "users"
	uid: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	entry: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	date_of_birth: Mapped[Optional[str]] = mapped_column(String(2048))
	server: Mapped[Optional[str]] = mapped_column(String(255))
	warnings: Mapped[List["Warnings"]] = relationship(cascade="save-update, merge, delete, delete-orphan")
	id_verification: Mapped[Optional["IdVerification"]] = relationship(back_populates="user",
	                                                                   cascade="save-update, merge, delete, delete-orphan",
	                                                                   uselist=False)
	# The raw address is never stored; see classes.iphash for what these digests are
	# and why several prefix widths are kept. ip_recorded_at is when the address was
	# last seen, and is what the retention sweep clears these columns on.
	ip_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True)
	ip_prefix_24: Mapped[Optional[str]] = mapped_column(String(64), index=True)
	ip_prefix_20: Mapped[Optional[str]] = mapped_column(String(64))
	ip_prefix_16: Mapped[Optional[str]] = mapped_column(String(64))
	ip_recorded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, default=None, index=True)
	# The browser fingerprint from the website, HMAC'd like the address (classes.iphash.hash_fingerprint).
	# Cleared by the same retention sweep, on its own timestamp.
	device_fingerprint: Mapped[Optional[str]] = mapped_column(String(64), index=True)
	fingerprint_recorded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, default=None, index=True)
	deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, default=None)

	join_history: Mapped[list["JoinHistory"]] = relationship("JoinHistory", back_populates="user", cascade="save-update, merge, delete, delete-orphan")
	# Every server that verified this user; server above only holds the most recent one.
	age_verifications: Mapped[list["AgeVerifications"]] = relationship("AgeVerifications", back_populates="user",
	                                                                   cascade="save-update, merge, delete, delete-orphan",
	                                                                   passive_deletes=True)



# noinspection PyTypeChecker, PydanticTypeChecker
class Warnings(Base) :
	__tablename__ = "warnings"
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"))
	reason: Mapped[str] = mapped_column(String(4096))
	type: Mapped[str] = mapped_column(String(20))
	entry: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# noinspection PyTypeChecker, PydanticTypeChecker

class Servers(Base) :
	__tablename__ = "servers"
	guild: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	active: Mapped[bool] = mapped_column(Boolean, default=False)
	# New columns
	name: Mapped[str] = mapped_column(String(1024, ))
	owner: Mapped[Optional[str]] = mapped_column(String(2048))
	member_count: Mapped[int] = mapped_column(BigInteger, default=0)
	invite: Mapped[str] = mapped_column(String(256, ), default="")
	invite_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
	created: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
	                                             server_onupdate=func.now())
	deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=None, nullable=True)
	premium: Mapped[DateTime] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
	owner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="SET NULL"), nullable=True)

	join_history: Mapped[list["JoinHistory"]] = relationship("JoinHistory", back_populates="server", cascade="save-update, merge, delete, delete-orphan")



# noinspection PyTypeChecker, PydanticTypeChecker

class Config(Base) :
	# Reminder to self you can add multiple keys in this database
	__tablename__ = "config"
	id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
	guild: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"))
	key: Mapped[str] = mapped_column(String(512))
	value: Mapped[str] = mapped_column(String(10000))


# noinspection PyTypeChecker, PydanticTypeChecker

class EncryptedText(TypeDecorator) :
	"""Text stored as a Fernet token and handed back as plain text; never filter or sort on it."""
	impl = Text
	cache_ok = True

	def process_bind_param(self, value, dialect) :
		if value is None :
			return None
		from classes.encryption import Encryption
		return Encryption().encrypt_token(value)

	def process_result_value(self, value, dialect) :
		# Passthrough covers rows from before the column was encrypted, until the migration has run.
		from classes.encryption import Encryption
		return Encryption().decrypt_or_passthrough(value)


# noinspection PyTypeChecker, PydanticTypeChecker
class IdVerification(Base) :
	__tablename__ = "verification"
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"), primary_key=True,
	                                 autoincrement=False)
	# Staff write the ID check reason, often with personal details, and it shows in every server the
	# member joins, so it is encrypted like the dates of birth. Text: a token is about 1.4x the plain text.
	reason: Mapped[Optional[str]] = mapped_column(EncryptedText)
	idcheck: Mapped[bool] = mapped_column(Boolean, default=False)
	idverified: Mapped[bool] = mapped_column(Boolean, default=False)
	verifieddob: Mapped[Optional[str]] = mapped_column(String(2048))
	server: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
	user: Mapped["Users"] = relationship(back_populates="id_verification")
	idmessage: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
	idmessagecreated: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class AgeVerifications(Base) :
	"""A server that verified a user's age; one row per user per server."""
	# users.server only remembers the last server that verified someone, so /database get refused every
	# earlier server. These rows let each of them look the user up. guild is a plain column rather than a
	# foreign key, like logged_messages: a verification must not depend on the servers table having caught
	# up with the guild. The rows go with the user (GDPR removal and the inactivity purge) through uid.
	# The date of birth itself stays on users; a re-verification updates last_verified_at, not a new row.
	__tablename__ = "age_verifications"
	__table_args__ = (
		UniqueConstraint("uid", "guild", name="uq_age_verifications_uid_guild"),
		Index("ix_age_verifications_guild", "guild"),
	)
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"), nullable=False)
	guild: Mapped[int] = mapped_column(BigInteger, nullable=False)
	# The server's name when it last verified the user, for showing without a Discord lookup.
	guild_name: Mapped[Optional[str]] = mapped_column(String(1024))
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	last_verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	user: Mapped["Users"] = relationship(back_populates="age_verifications")


class DobAccessLog(Base) :
	"""One read of a user's decrypted date of birth through the API; never the date of birth itself."""
	# The API hands out plaintext dates of birth to anyone holding its token, so each read is recorded to
	# spot misuse. viewer is the Discord id the caller says asked for it (the dashboard sends the logged-in
	# user); None when the caller didn't say. Rows go with the user through uid and are pruned after
	# DOB_ACCESS_LOG_RETENTION_DAYS by the daily retention task.
	__tablename__ = "dob_access_log"
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"), nullable=False,
	                                 index=True)
	viewer: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
	source: Mapped[str] = mapped_column(String(64), nullable=False)
	accessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class Timers(Base) :
	__tablename__ = "timers"
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"))
	guild: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"))
	role: Mapped[Optional[int]] = mapped_column(BigInteger)
	reason: Mapped[Optional[str]] = mapped_column(String(1024))  # Reason for timer
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	removal: Mapped[int]  = mapped_column(Integer) # In hours


class AgeRole(Base) :
	__tablename__ = "age_roles"
	id: Mapped[int] = mapped_column(primary_key=True)
	type: Mapped[str] = mapped_column(String(20))
	guild_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"))
	role_id: Mapped[int] = mapped_column(BigInteger)
	minimum_age: Mapped[int] = mapped_column(Integer, default=18, nullable=True)
	maximum_age: Mapped[int] = mapped_column(Integer, default=200, nullable=True)


class JoinHistory(Base) :
	__tablename__ = "join_history"
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"), nullable=False)
	gid: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"), nullable=False)
	status: Mapped[str] = mapped_column(Enum(JoinHistoryStatus))
	verification_date: Mapped[datetime] = mapped_column(DateTime, default=None, nullable=True)
	message_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
	created_date: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
	last_updated: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), server_onupdate=func.now())
	user: Mapped["Users"] = relationship("Users", back_populates="join_history")
	server: Mapped["Servers"] = relationship("Servers", back_populates="join_history")

class LoggedMessage(Base) :
	"""Every message the bot posts that contains a user's age or date of birth.

	A GDPR removal has to delete those messages out of the guilds they were posted in. Without
	this table the only way to find them is to scan the full history of four log channels in
	every guild the bot is in; with it, the removal deletes them directly by id.

	guild is a plain column rather than a foreign key on purpose: it is only ever used to group
	rows for logging, and a foreign key would make writing a row depend on the servers table
	already having caught up with the guild.
	"""
	__tablename__ = "logged_messages"
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"), nullable=False,
	                                 index=True)
	guild: Mapped[int] = mapped_column(BigInteger, nullable=False)
	channel: Mapped[int] = mapped_column(BigInteger, nullable=False)
	message: Mapped[int] = mapped_column(BigInteger, nullable=False)
	type: Mapped[str] = mapped_column(Enum(LoggedMessageType), nullable=False)
	created_date: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class MemberNotes(Base) :
	"""Notes a guild's staff keep on a member, shown on that member's approval message.

	Notes belong to one guild and are never shown to another. There is no separate expiry: the
	foreign keys cascade, so notes go with the user row (GDPR removal and the inactivity purge)
	and with the server row. author is the staff member's id and deliberately not a foreign key,
	so a staff member's own removal doesn't take the guild's notes with it.
	"""
	__tablename__ = "member_notes"
	__table_args__ = (
		Index("ix_member_notes_guild_uid", "guild", "uid"),
	)
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"), nullable=False)
	guild: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"), nullable=False)
	author: Mapped[int] = mapped_column(BigInteger, nullable=False)
	text: Mapped[str] = mapped_column(String(500), nullable=False)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DenialReasons(Base) :
	"""A server's preset reasons for denying a verification, picked in the approval message's deny flow.

	The member is sent the message by DM (classes.denialreasons). A server without presets is given
	resources.data.config_variables.DEFAULT_DENIAL_REASONS on first use. The rows hold no member
	data and go with the server row.
	"""
	__tablename__ = "denial_reasons"
	__table_args__ = (
		Index("ix_denial_reasons_guild_label", "guild", "label", unique=True),
	)
	id: Mapped[int] = mapped_column(primary_key=True)
	guild: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"), nullable=False)
	label: Mapped[str] = mapped_column(String(100), nullable=False)
	message: Mapped[str] = mapped_column(String(1500), nullable=False)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PremiumOffers(Base) :
	"""A premium offer shown to a server, or opened by its staff (classes.premium). No member data."""
	__tablename__ = "premium_offers"
	__table_args__ = (
		Index("ix_premium_offers_guild_source", "guild", "source", "created_at"),
		Index("ix_premium_offers_created_at", "created_at"),
	)
	id: Mapped[int] = mapped_column(primary_key=True)
	guild: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"), nullable=False)
	source: Mapped[str] = mapped_column(String(64), nullable=False)
	# databases.transactions.PremiumOfferTransactions.OfferEvent
	event: Mapped[str] = mapped_column(String(16), nullable=False)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LobbyData(Base) :
	__tablename__ = "lobby_data"
	id: Mapped[int] = mapped_column(primary_key=True)
	uuid: Mapped[str] = mapped_column(String(2048))
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"))
	dob: Mapped[Optional[str]] = mapped_column(String(2048))
	age: Mapped[int] = mapped_column(Integer)
	created_date: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
	last_updated: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), server_onupdate=func.now())
	reverify: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)

class WebsiteData(Base) :
	"""
	One online verification link. uuid is always a str(uuid4()), so 36 characters; the dashboard
	looks rows up by it on every page load, which the unique index covers on its own.
	opened is reported by the dashboard the first time the member loads the page, and reminded is
	set once the abandoned link reminder has been handled so a link is only ever reminded once.
	"""
	__tablename__ = "website_data"
	__table_args__ = (
		Index("ix_website_data_uuid", "uuid", unique=True),
		# WebsiteDataTransactions.check() runs on every verify button click.
		Index("ix_website_data_gid_uid", "gid", "uid"),
		Index("ix_website_data_opened", "opened"),
	)
	id: Mapped[int] = mapped_column(primary_key=True)
	uuid: Mapped[str] = mapped_column(String(36))
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"))
	gid: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"))
	verified: Mapped[datetime] = mapped_column(DateTime, default=None, nullable=True)
	opened: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None, nullable=True)
	reminded: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None, nullable=True)
	created_date: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
	last_updated: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), server_onupdate=func.now())


# RMRbot's tables. The bots share this database and its migrations live here, so they are defined here too.
class Approvals(Base) :
	"""Advert approvals in RMRbot's forums, by moderator (or by RMRbot for an auto-approved bump)."""
	__tablename__ = "approvals"
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"))
	guild: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"))
	thread: Mapped[int] = mapped_column(BigInteger)
	# The advert's text as it was approved: RMRbot diffs later edits against the latest one.
	content: Mapped[Optional[str]] = mapped_column(Text, default=None)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Advertisements(Base) :
	"""RMRbot's index of the adverts in its forums; an advert is cross-posted to the website when it has consent,
	is approved and isn't deleted."""
	__tablename__ = "advertisements"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	thread_id: Mapped[int] = mapped_column(BigInteger, index=True)
	forum_id: Mapped[int] = mapped_column(BigInteger, index=True)
	user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.uid", ondelete="CASCADE"), index=True)
	consent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
	published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
	# The post's page on the website, returned when it was published.
	url: Mapped[Optional[str]] = mapped_column(String(255), default=None)
	approved: Mapped[bool] = mapped_column(Boolean, default=False)
	deleted: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)


class PurgeDates(Base) :
	"""RMRbot's yearly search forum purge dates; checked marks the guild's most recent completed purge."""
	__tablename__ = "purge_dates"
	__table_args__ = (UniqueConstraint("guild", "month", "day", name="uq_purge_dates_guild_month_day"),)
	id: Mapped[int] = mapped_column(primary_key=True)
	guild: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"), index=True)
	# Repeats every year on this day and month.
	day: Mapped[int] = mapped_column(Integer)
	month: Mapped[int] = mapped_column(Integer)
	checked: Mapped[bool] = mapped_column(Boolean, default=False)
	# When this date last ran, so it runs once a year.
	last_purged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
	# When the 7-day announcement went out, so it goes out once per purge.
	announced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
	# A date added after its day has passed waits for next year.
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InviteUsage(Base) :
	"""Use counts of a server's invites, for the invite cleanup (classes.invitecleanup)."""
	# Discord only gives an invite's running use count, so the invite refresh records the count and the time
	# it last went up. A row whose invite is gone from Discord is deleted on the next refresh. keep marks an
	# invite staff never want cleaned up. The rows hold no member data and go with the server row.
	__tablename__ = "invite_usage"
	__table_args__ = (
		Index("ix_invite_usage_guild_code", "guild", "code", unique=True),
	)
	id: Mapped[int] = mapped_column(primary_key=True)
	guild: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.guild", ondelete="CASCADE"), nullable=False)
	code: Mapped[str] = mapped_column(String(64), nullable=False)
	uses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
	# When the bot first saw the invite; uses before this are counted but have no date.
	first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
	# When the use count last went up, or None when it hasn't since first_seen.
	last_used: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
	keep: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


def build_fresh_schema(connection) -> bool :
	"""Makes all tables in a database that has none yet and marks it as fully migrated. True if it did.

	The migrations only change tables that exist, so they can't build a new database: the first one failed on a
	missing table, or on a column that create_all had already made."""
	if inspect(connection).has_table(Servers.__tablename__) :
		return False
	from alembic.config import Config as AlembicConfig
	from alembic.runtime.migration import MigrationContext
	from alembic.script import ScriptDirectory
	config = AlembicConfig()
	config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic").replace("%", "%%"))
	Base.metadata.create_all(connection)
	MigrationContext.configure(connection).stamp(ScriptDirectory.from_config(config), "head")
	return True


class Database :
	@staticmethod
	def create() :
		with engine.begin() as connection :
			build_fresh_schema(connection)
		Base.metadata.create_all(engine)
		print("Database built")

	@staticmethod
	def restart() :
		global engine
		engine.dispose()

		engine = create_engine(db_string, echo=False, isolation_level="READ COMMITTED", **pool_options)


_schema_created = False


def create_bot_database() :
	"""Creates the tables. Tests call this in every setUp, so only the first call in a process does the work."""
	global _schema_created
	if _schema_created :
		return
	Base.metadata.create_all(engine)
	_schema_created = True


def drop_bot_database() :
	global _schema_created
	if os.getenv('DISCORD_TOKEN') is not None :
		raise Exception("You cannot drop the database while the bot is in production")
	Session = sessionmaker(bind=engine)
	session = Session()
	session.close_all()
	Base.metadata.drop_all(engine)
	_schema_created = False


def clear_bot_database() :
	"""Empties every table but keeps the schema; what tests call in tearDown.
	Dropping and recreating all the tables per test took 5-7s each and made up most of the test run."""
	if os.getenv('DISCORD_TOKEN') is not None :
		raise Exception("You cannot clear the database while the bot is in production")
	Session = sessionmaker(bind=engine)
	session = Session()
	session.close_all()
	with engine.begin() as connection :
		if connection.dialect.name == "postgresql" :
			tables = ", ".join(connection.dialect.identifier_preparer.format_table(table)
			                   for table in Base.metadata.sorted_tables)
			connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
			return
		for table in reversed(Base.metadata.sorted_tables) :
			connection.execute(table.delete())
