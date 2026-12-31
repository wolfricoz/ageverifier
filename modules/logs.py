"""Logs all the happenings of the bot and reports unexpected errors to Sentry.

Logging is fully non-blocking for the bot's event loop: every ``logging`` call
only enqueues a record (a cheap, thread-safe operation) via a ``QueueHandler``.
A background ``QueueListener`` thread owns the real handlers and performs all the
actual IO. File writes are additionally batched through a ``MemoryHandler`` that
is flushed to disk on a timer (see ``LOG_FLUSH_INTERVAL``), so normal activity
does not hit the disk on every log line. ERROR-level records flush immediately so
crashes are never lost.
"""
import atexit
import io
import logging
import os
import queue
import re
import threading
import time
import traceback
from datetime import date, datetime, timedelta
from logging.handlers import MemoryHandler, QueueHandler, QueueListener, TimedRotatingFileHandler
from sys import platform
from typing import Optional

import discord.utils
import sentry_sdk
from discord import Interaction, app_commands
from discord.app_commands import AppCommandError, CheckFailure, command
from discord.ext import commands
from discord_py_utilities.exceptions import NoChannelException, NoPermissionException
from discord_py_utilities.messages import send_message
from discord_py_utilities.permissions import check_missing_channel_permissions, find_first_accessible_text_channel

from classes.access import PremiumRequired
from dotenv import load_dotenv

from classes.devroom import notify_audit
from classes.env import env_int
from databases.exceptions.KeyNotFound import KeyNotFound

load_dotenv('.env')

LOG_DIR = "logs"
LOG_FILE = os.path.join(LOG_DIR, "log.txt")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
# How often (seconds) buffered log records are flushed to disk. Clamped 5-30s.
LOG_FLUSH_INTERVAL = min(max(env_int("LOG_FLUSH_INTERVAL", 10), 5), 30)
# Max records to buffer before forcing a flush (a safety cap; the timer normally
# drives flushing well before this is reached).
LOG_BUFFER_CAPACITY = env_int("LOG_BUFFER_CAPACITY", 5000)
# How many days a dated log file is kept, at least 1.
LOG_RETENTION_DAYS = max(env_int("LOG_RETENTION_DAYS", 7), 1)
# Every name the bot has given a dated log file: log.txt.YYYY-MM-DD now, and the older log.txt.MM-DD-YYYY
# and log-MM-DD-YYYY.txt.
DATED_LOG_NAMES = (
	(re.compile(r"log\.txt\.(\d{4}-\d{2}-\d{2})"), "%Y-%m-%d"),
	(re.compile(r"log\.txt\.(\d{2}-\d{2}-\d{4})"), "%m-%d-%Y"),
	(re.compile(r"log-(\d{2}-\d{2}-\d{4})\.txt"), "%m-%d-%Y"),
)
# Optional base URL to build a clickable Sentry link from an event id, e.g.
# https://your-org.sentry.io/issues/?query=
SENTRY_URL = os.getenv("SENTRY_URL")
# Slash-command options never written to the log or sent to Sentry. The dob and the
# ID check reason are encrypted at rest, so echoing them here would undo that; notes
# and other free text are written by staff about identifiable members.
REDACTED_OPTIONS = {"dob", "date_of_birth", "dateofbirth", "reason", "note", "message", "text"}

logger = logging.getLogger('discord')

_LOGGING_CONFIGURED = False
_listener: Optional[QueueListener] = None
_memory_handler: Optional[MemoryHandler] = None
_flush_thread: Optional[threading.Thread] = None
_stop_flush = threading.Event()


# ============================================================
def _flush_loop() -> None:
	"""Periodically flushes buffered records to disk until shutdown."""
	while not _stop_flush.wait(LOG_FLUSH_INTERVAL):
		if _memory_handler is not None:
			_memory_handler.flush()


# ============================================================
def _shutdown_logging() -> None:
	"""Drains the queue and flushes any buffered records on interpreter exit."""
	_stop_flush.set()
	if _flush_thread is not None:
		_flush_thread.join(timeout=LOG_FLUSH_INTERVAL + 1)
	if _listener is not None:
		_listener.stop()  # drains remaining queued records into the memory handler
	if _memory_handler is not None:
		_memory_handler.close()  # flushes to disk, then closes the file target


# ============================================================
def log_file_date(name: str) -> Optional[date]:
	"""The day in a dated log file's name, or None for any other file."""
	for pattern, date_format in DATED_LOG_NAMES:
		match = pattern.fullmatch(name)
		if match is None:
			continue
		try:
			return datetime.strptime(match.group(1), date_format).date()
		except ValueError:
			return None
	return None


# ============================================================
def delete_old_logs(folder: str = LOG_DIR, days: int = LOG_RETENTION_DAYS) -> int:
	"""Deletes the dated log files that are more than `days` days old and returns how many. Never raises."""
	cutoff = date.today() - timedelta(days=days)
	deleted = 0
	try:
		names = os.listdir(folder)
	except OSError as e:
		logging.warning(f"Could not look for old log files: {e}")
		return 0
	for name in names:
		day = log_file_date(name)
		if day is None or day >= cutoff:
			continue
		try:
			os.remove(os.path.join(folder, name))
			deleted += 1
		except OSError as e:
			logging.warning(f"Could not delete the old log file {name}: {e}")
	if deleted:
		logging.info(f"Deleted {deleted} log file(s) older than {days} days.")
	return deleted


# ============================================================
class DailyLogHandler(TimedRotatingFileHandler):
	"""Starts a new log file at midnight and deletes the old ones."""

	def __init__(self, filename: str):
		# backupCount=0: Python's own cleanup misses the older file names, so delete_old_logs does it.
		# delay=True so the file is only opened on first write.
		super().__init__(filename, when="midnight", backupCount=0, encoding="utf-8", delay=True)

	def doRollover(self) -> None:
		super().doRollover()
		delete_old_logs(os.path.dirname(self.baseFilename))


# ============================================================
def setup_logging() -> None:
	"""Configures batched, non-blocking file + stream logging. Idempotent."""
	global _LOGGING_CONFIGURED, _listener, _memory_handler, _flush_thread
	if _LOGGING_CONFIGURED:
		return

	os.environ['TZ'] = 'America/New_York'
	if platform in ("linux", "linux2"):
		time.tzset()

	os.makedirs(LOG_DIR, exist_ok=True)
	formatter = logging.Formatter('%(asctime)s:%(name)s:%(levelname)s: %(message)s')

	file_handler = DailyLogHandler(LOG_FILE)
	file_handler.setFormatter(formatter)

	# Batch file writes: hold records in memory and flush on a timer (below), when
	# the buffer fills, or immediately on ERROR+. Keeps disk IO off the hot path.
	_memory_handler = MemoryHandler(
		capacity=LOG_BUFFER_CAPACITY, flushLevel=logging.ERROR, target=file_handler
	)

	stream_handler = logging.StreamHandler()
	stream_handler.setFormatter(formatter)

	# All real IO happens in the QueueListener's background thread; logging calls
	# from the event loop only enqueue a record, so they never block on disk.
	log_queue: queue.SimpleQueue = queue.SimpleQueue()
	queue_handler = QueueHandler(log_queue)

	root = logging.getLogger()
	for handler in root.handlers[:]:
		root.removeHandler(handler)
	root.addHandler(queue_handler)
	root.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))

	_listener = QueueListener(
		log_queue, _memory_handler, stream_handler, respect_handler_level=True
	)
	_listener.start()

	_stop_flush.clear()
	_flush_thread = threading.Thread(target=_flush_loop, name="log-flush", daemon=True)
	_flush_thread.start()
	atexit.register(_shutdown_logging)

	logging.getLogger('discord').setLevel(logging.INFO)
	logging.getLogger('sqlalchemy').setLevel(logging.WARN)

	logging.info(
		"\n----------------------------------------------------"
		"\nbot started at: %s\n"
		"----------------------------------------------------",
		time.strftime('%c %Z'),
	)
	delete_old_logs()
	_LOGGING_CONFIGURED = True


def _forbidden_message(channel) -> str:
	"""A 403 doesn't say which permission was refused, so name what's missing in the command's channel when there is something."""
	# Lazy import keeps the logging module from loading the database layer that permissions_notice pulls in.
	from classes.permissions_notice import AGEVERIFIER_PERMISSIONS_DOCS, default_channel_perms, humanize_permission
	missing = []
	if isinstance(channel, (discord.abc.GuildChannel, discord.Thread)):
		missing = check_missing_channel_permissions(channel, default_channel_perms(channel))
	if missing:
		return (f"AgeVerifier is missing permissions in #{channel.name}: "
		        f"{', '.join(humanize_permission(perm) for perm in missing)}. Enable them for the **AgeVerifier** "
		        f"role in the channel's permissions, then run the command again.\nGuide: <{AGEVERIFIER_PERMISSIONS_DOCS}>")
	return ("Discord refused this action: AgeVerifier is missing a server permission, or its role is below a role it "
	        "needs to change. Run `/config permissioncheck` to see what's missing, and drag the **AgeVerifier** role "
	        f"above the roles it gives out (**Server Settings → Roles**).\nGuide: <{AGEVERIFIER_PERMISSIONS_DOCS}>")


# Errors that are the user's fault / expected and should NOT be reported to
# Sentry. Each maps to a friendly message shown to the user instead.
def _expected_app_error_message(
		error: AppCommandError, original: Optional[BaseException], channel=None
) -> Optional[str]:
	"""Returns a user-facing message for expected errors, or None if unexpected."""
	if isinstance(error, CheckFailure):
		return "You do not have permission."
	if isinstance(original, NoPermissionException):
		return str(original)
	if isinstance(original, KeyNotFound):
		return str(original)
	if isinstance(original, NoChannelException):
		return ("No channel set or does not exist, check the Config or fill in the "
		        "required arguments.")
	if isinstance(error, app_commands.TransformerError):
		return ("Failed to transform given input to member, please select the user "
		        "from the list, or use the user's ID.")
	if isinstance(error, commands.MemberNotFound):
		return "Member not found."
	if isinstance(original, discord.Forbidden):
		return _forbidden_message(channel)
	return None


class Logging(commands.Cog):
	def __init__(self, bot):
		self.bot = bot

	# ============================================================
	@staticmethod
	def _format_options(interaction: Interaction) -> str:
		"""Renders the slash-command options as a readable string."""

		def leaf_options(options):
			# Subcommands (type 1) and subcommand groups (type 2) carry the real
			# options one level down. Without descending, every GroupCog command
			# (/config messages, /lobby ...) renders as "No data" - dropping exactly
			# the arguments worth having when the command errored.
			for option in options:
				if option.get("type") in (1, 2):
					yield from leaf_options(option.get("options") or [])
				elif option.get("name") in REDACTED_OPTIONS:
					yield f"{option['name']}: [redacted]"
				elif "value" in option:
					yield f"{option['name']}: {option['value']}"

		try:
			data = list(leaf_options(interaction.data["options"]))
			return ", ".join(data) if data else "No data"
		except (KeyError, TypeError, AttributeError):
			return "No data"

	# ============================================================
	def _capture(self, error: BaseException, *, guild, user, command_name: Optional[str],
	             arguments: str) -> Optional[str]:
		"""Reports an unexpected error to Sentry with context, returns the event id."""
		with sentry_sdk.new_scope() as scope:
			if guild is not None:
				scope.set_tag("guild.id", guild.id)
				scope.set_context("guild", {"name": guild.name, "id": guild.id})
			if user is not None:
				# The id ties an error to a support ticket; the username adds nothing to that.
				scope.set_user({"id": user.id})
			if command_name is not None:
				scope.set_tag("command", command_name)
			scope.set_context("command", {"name": command_name, "arguments": arguments})
			return sentry_sdk.capture_exception(error)

	# ============================================================
	async def _notify_audit(self, header: str, event_id: Optional[str], tb: str) -> None:
		"""Posts an error to the staff-only AUDIT channel with a Sentry reference (or file fallback).

		The header names the server, the user and their command arguments, so it must never go to the
		public DEV (#status) channel.
		"""
		if event_id:
			reference = f"\nSentry event: `{event_id}`"
			if SENTRY_URL:
				reference += f"\n{SENTRY_URL}{event_id}"
			await notify_audit(self.bot, f"{header}{reference}")
			return
		# Sentry not configured / capture failed: fall back to a traceback file
		# built in memory (no shared error.txt on disk, no race).
		attachment = discord.File(io.BytesIO(tb.encode("utf-8")), "error.txt")
		await notify_audit(self.bot, header, file=attachment)

	# ============================================================
	@commands.Cog.listener("on_command_error")
	async def on_command_error(self, ctx: commands.Context, error: commands.CommandError):
		"""handles chat-based command errors."""
		if isinstance(error, commands.MissingRequiredArgument):
			return await ctx.send("Please fill in the required arguments")
		if isinstance(error, commands.CommandNotFound):
			return
		if isinstance(error, commands.CheckFailure):
			return await ctx.send("You do not have permission")
		if isinstance(error, commands.MemberNotFound):
			return await ctx.send("Member not found")

		# Unexpected -> Sentry + AUDIT channel
		guild = ctx.guild
		command_name = ctx.command.name if ctx.command else "unknown"
		guild_label = f"{guild.name} {guild.id}" if guild else f"DM {ctx.author.id}"
		event_id = self._capture(error, guild=guild, user=ctx.author,
		                         command_name=command_name, arguments="")
		logger.warning(f"\n{guild_label} {command_name}: {error}")
		header = f"{guild_label}: {ctx.author}: {command_name}"
		await self._notify_audit(header, event_id, "".join(traceback.format_exception(error)))

	# ============================================================
	def cog_load(self):
		tree = self.bot.tree
		self._old_tree_error = tree.on_error
		tree.on_error = self.on_app_command_error

	# ============================================================
	def cog_unload(self):
		tree = self.bot.tree
		tree.on_error = self._old_tree_error

	# ============================================================
	async def on_fail_message(self, interaction: Interaction, message: str):
		"""Tells the user their command failed, over whichever route still works.

		The interaction itself is tried first so the notice is ephemeral and reaches the
		person who ran the command. That route is gone once the token is dead - a 10062
		from blowing the 3s deadline is precisely when we most need to say something - so
		fall back to the channel, and then to any channel we can actually post in. Going
		straight to interaction.channel is not enough on its own: where the bot cannot
		speak there, the send raises and the user is left with Discord's bare
		"The application did not respond".
		"""
		routes = (
			("interaction response",
			 lambda: interaction.response.send_message(message, ephemeral=True)),
			("interaction followup",
			 lambda: interaction.followup.send(message, ephemeral=True)),
			("origin channel", lambda: interaction.channel.send(message)),
			("fallback channel", lambda: send_message(
				find_first_accessible_text_channel(interaction.guild), message,
				error_mode='ignore')),
		)
		for name, send in routes:
			try:
				await send()
				return
			except Exception as e:
				logging.debug(f"Failure notice via {name} did not go through: {e}")
		logging.error(f"Could not deliver failure notice in {interaction.guild}: {message}")

	# ============================================================
	async def on_app_command_error(self, interaction: Interaction, error: AppCommandError):
		"""app command error handler."""
		if isinstance(error, PremiumRequired):
			# Already answered with the premium reply; "You do not have permission." after it is wrong.
			return
		original = getattr(error, "original", None)
		arguments = self._format_options(interaction)

		# Expected / user-facing errors: tell the user, don't bother Sentry.
		user_message = _expected_app_error_message(error, original, interaction.channel)
		if user_message is not None:
			return await self.on_fail_message(interaction, user_message)

		# Unexpected -> Sentry + AUDIT channel + user notice.
		guild = interaction.guild
		command_name = interaction.command.name if interaction.command else "unknown"
		guild_label = f"{guild.name} {guild.id}" if guild else f"DM {interaction.user.id}"

		tb = traceback.format_exc()
		event_id = self._capture(error, guild=guild, user=interaction.user,
		                         command_name=command_name, arguments=arguments)
		logger.warning(
			f"\n{guild_label} {command_name} with arguments {arguments}: {tb}")

		# The user comes before the AUDIT channel. _capture() is synchronous (it hands the
		# event to Sentry's background transport) so the ref is already available here,
		# while _notify_audit uploads a file - awaiting that first parks the user's notice
		# behind a slow round trip, and loses it outright if the bot restarts in between.
		notice = f"Command failed: {error} \nreport this to Rico"
		if event_id:
			notice += f"\n(ref: `{event_id}`)"
		await self.on_fail_message(interaction, notice)

		header = (f"{guild_label}: {interaction.user}: {command_name} "
		          f"with arguments {arguments}")
		await self._notify_audit(header, event_id, tb)

	# ============================================================
	@commands.Cog.listener(name='on_command')
	async def log_command(self, ctx: commands.Context):
		"""logs every chat command when initiated."""
		server = ctx.guild
		user = ctx.author
		command_name = ctx.command.name if ctx.command else "unknown"
		location = f"{server.name}({server.id})" if server else f"DM({user.id})"
		logging.info(f"{location}: {user}({user.id}) issued command: {command_name}")
		sentry_sdk.add_breadcrumb(
			category="command", level="info",
			message=f"{command_name} by {user.id} in {location}")

	# ============================================================
	@commands.Cog.listener(name='on_app_command_completion')
	async def log_app_command(self, interaction: Interaction, command_name: command):
		"""logs every app command when finished."""
		server = interaction.guild
		user = interaction.user
		location = f"{server.name}({server.id})" if server else f"DM({user.id})"
		arguments = self._format_options(interaction)
		logging.info(
			f"{location}: {user}({user.id}) issued appcommand: `{command_name.name}` "
			f"with arguments: {arguments}")
		sentry_sdk.add_breadcrumb(
			category="command", level="info",
			message=f"{command_name.name} by {user.id} in {location}",
			data={"arguments": arguments})


# ============================================================
async def setup(bot):
	"""Adds the cog to the bot."""
	setup_logging()
	await bot.add_cog(Logging(bot))
