# IMPORT DISCORD.PY. ALLOWS ACCESS TO DISCORD'S API.
# IMPORT THE OS MODULE.
import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager

import discord
import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration
from discord.ext import commands
from discord_py_utilities.exceptions import NoChannelException, NoPermissionException
from discord_py_utilities.invites import check_guild_invites
from discord_py_utilities.permissions import find_first_accessible_text_channel
# IMPORT LOAD_DOTENV FUNCTION FROM DOTENV MODULE.
from dotenv import load_dotenv
from fastapi import FastAPI
from starlette.formparsers import MultiPartParser

import api
from classes import whitelist
from classes.access import AccessControl
from classes.blacklist import blacklist_check
from classes.devguild import sync_dev_guild
from classes.devroom import notify_audit, notify_dev
from classes.env import env_int
from classes.dashboard.Servers import Servers as DashServers
from classes.jsonmaker import Configer
from classes.onboarding import Onboarding
from classes.permissions_notice import PermissionNotice
from classes.sentry_privacy import DATA_COLLECTION, scrub_breadcrumb, scrub_event
from classes.support import quickleaves
from classes.support.queue import Queue
from databases import current as db
from databases.exceptions.KeyNotFound import KeyNotFound
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ServerTransactions import ServerTransactions
from project.data import VERSION
from views.buttons.CrossServerAccessButton import CrossServerAccessButton
from views.buttons.approvalbuttons import ApprovalButtons
from views.buttons.dobentrybutton import dobentry
from views.buttons.idreviewbuttons import IdReviewButton
from views.buttons.idwithdrawbutton import IdWithdrawButton
from views.buttons.idsubmitbutton import IdSubmitButton
from views.buttons.idverifybutton import IdVerifyButton
from views.buttons.premiumbutton import PremiumOfferButton
from views.buttons.reverifybutton import ReVerifyButton
from views.buttons.verifybutton import VerifyButton
from views.v2.HelpLayout import HelpPageButton, HelpSelect
from views.v2.OnboardingLayout import OnboardingLayout

if os.getenv("KEY") is None :
	sys.exit("No encryption key found in .env")


# Creating database
db.Database.create()
# Declares the bots intent

# Load the data from env
load_dotenv('.env')
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
PREFIX = os.getenv("PREFIX")
DBTOKEN = os.getenv("DB")
version = os.getenv('VERSION')
debug = os.getenv('DEBUG')
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.presences = True
activity = discord.Activity(type=discord.ActivityType.watching, name="over the community")
shard_count = 5
if debug :
	shard_count = 1
bot = commands.AutoShardedBot(command_prefix=PREFIX, case_insensitive=False, intents=intents, activity=activity,
                              shard_count=shard_count)
bot.DEV = int(os.getenv("DEV"))
# Staff-only channel for notices that name users, servers or owners (classes/devroom.py).
bot.AUDIT = env_int("AUDIT")

# Exceptions caused by a server's own setup (missing Discord permissions, an unset
# or deleted config channel), not by a bug in the bot. These are surfaced to the
# affected server/user by the code that raises them; reporting them to Sentry just
# creates noise, so we drop them before they become issues.
SENTRY_IGNORED_EXCEPTIONS = (
	discord.Forbidden,  # 403 Missing Permissions
	NoPermissionException,
	NoChannelException,
	KeyNotFound,
)


def _sentry_before_send(event, hint):
	"""Drops user-setup faults (permissions/config) so only real bugs reach Sentry, then scrubs the rest."""
	exc_info = hint.get("exc_info")
	if exc_info is not None and isinstance(exc_info[1], SENTRY_IGNORED_EXCEPTIONS):
		return None
	return scrub_event(event, hint)


# Sentry Integration (sentry-sdk 3.x)
# Dates of birth, ID check reasons and staff notes must not reach Sentry: see classes/sentry_privacy.py
# before loosening any of this.
sentry_sdk.init(
	dsn=os.getenv("SENTRY_DSN"),
	# 3.x collects user info, IPs and unscrubbed local variables by default; DATA_COLLECTION turns that off.
	data_collection=DATA_COLLECTION,
	before_breadcrumb=scrub_breadcrumb,
	integrations=[
		# WARNING+ as breadcrumbs (the INFO stream names users and quotes command arguments), ERROR+ as
		# issues; level=None keeps log records out of Sentry Logs.
		LoggingIntegration(breadcrumb_level=logging.WARNING, level=None, event_level=logging.ERROR),
	],
	# Tags every issue with the running version and prod/dev, so the dashboard can
	# filter and tell releases apart.
	environment="development" if str(debug).upper() == "TRUE" else "production",
	release=version,
	# Filters out server-setup faults (missing permissions, unset channels) which
	# are not bot bugs; see SENTRY_IGNORED_EXCEPTIONS above.
	before_send=_sentry_before_send,
)


# Potential fix for not shutting down.
@asynccontextmanager
async def lifespan(app: FastAPI) :
	async def run_bot() :
		try :
			await bot.start(DISCORD_TOKEN)
		except asyncio.CancelledError :
			# Graceful cancellation
			await bot.close()
			raise
		except Exception as e:
			logging.error(f"Bot encountered an error: {e}", exc_info=True)
			print(f"Bot encountered an error: {e}")
			raise
	bot_task = asyncio.create_task(run_bot())
	logging.info("Bot started.")
	app.state.bot = bot
	try :
		yield
	finally :
		# Trigger shutdown if still running
		if not bot.is_closed() :
			await bot.close()
		# Ensure the task finishes
		if not bot_task.done() :
			bot_task.cancel()
			try :
				await bot_task
			except asyncio.CancelledError :
				pass


# Keep uploaded ID images in memory instead of letting Starlette roll them over to a
# temp file on disk (default threshold is 1MB, which a phone-camera JPEG exceeds).
# 25MB matches Discord's own attachment limit, so anything we can accept here is
# something we can actually forward to Discord.
MultiPartParser.spool_max_size = 25 * 1024 * 1024

app = FastAPI(lifespan=lifespan,
              docs_url=None,  # disables /docs (Swagger UI)
              redoc_url=None,  # disables /redoc
              openapi_url=None,  # disables /openapi.json — the schema itself

              )
routers = []
for router in api.__all__ :
	try :
		app.include_router(getattr(api, router))
		routers.append(router)
	except Exception as e :
		logging.error(f"Failed to load {router}: {e}", exc_info=True)

# Move to devtools?
@bot.command()
@commands.is_owner()
async def stop(ctx) :
	await ctx.send("Rmrbot shutting down")
	exit()


bot.invites = {}


# EVENT LISTENER FOR WHEN THE BOT HAS SWITCHED FROM OFFLINE TO ONLINE.
@bot.event
async def on_ready() :
	logging.info(f"{bot.user} has connected to Discord!")
	# Queue().add(ConfigData().load_all_guilds(), 2)
	AccessControl().reload()
	logging.info("Bot starting up")
	# CREATES A COUNTER TO KEEP TRACK OF HOW MANY GUILDS / SERVERS THE BOT IS CONNECTED TO.
	whitelist.create_whitelist(bot.guilds)
	await Configer.create_bot_config()
	Queue().add(bot.tree.sync(), 2)
	Queue().add(sync_dev_guild(bot), 2)
	Queue().add(notify_dev(bot, f"AgeVerifier is in {len(bot.guilds)} guilds. Ageverifier {VERSION}"), 2)
	logging.info(f"Commands synced, start up done! Connected to {len(bot.guilds)} guilds and {bot.shard_count} shards.")
	logging.info("Loaded routers: " + ", ".join(routers))




# This can become its own cog.
@bot.event
async def on_guild_join(guild) :
	# adds user to database
	# #status is public, so it gets the count only. Server and owner details go to the staff-only AUDIT channel.
	await notify_dev(bot, f"Ageverifier is now in {len(bot.guilds)} servers! "
	                      f"Thank you for choosing Ageverifier to keep your server safe.")
	await notify_audit(bot, f"Ageverifier is now in {len(bot.guilds)}! It just joined:"
	                        f"\nGuild: `{guild}({guild.id})`"
	                        f"\nOwner: `{guild.owner}({guild.owner_id})`"
	                        f"\nMember count: {guild.member_count}")
	if await blacklist_check(guild, bot) :
		if guild.owner is not None :
			await guild.owner.send("This server is blacklisted. If this is a mistake then please contact the developer.")
		return

	# check_guild_invites() can hit a None channel and raise on channel.permissions_for(),
	# aborting on_guild_join; register the server even if no invite can be generated
	# (AGEVERIFIER-DQ).
	try :
		invite = await check_guild_invites(bot, guild)
	except Exception as e :
		logging.warning(f"Could not generate invite for guild {guild.id}: {e}")
		invite = None
	ServerTransactions().add(guild.id,
	                         active=True,
	                         name=guild.name,
	                         owner=guild.owner,
	                         member_count=guild.member_count,
	                         invite=invite
	                         )
	ConfigData().load_guild(guild.id)
	try :
		bot.invites[guild.id] = await guild.invites()
	except discord.errors.Forbidden :
		print(f"Unable to get invites for {guild.name}")
		# Names the server + how to fix, instead of a context-free owner DM.
		await PermissionNotice.notify(guild, missing=["manage_guild"],
		                              purpose="read invite data for invite tracking")
	except discord.errors.NotFound :
		# Removed again right after joining (AGEVERIFIER-GB); on_guild_remove handles the rest.
		logging.info(f"Left {guild.name} ({guild.id}) during on_guild_join")
		return
	channel = find_first_accessible_text_channel(guild)
	if not channel:
		channel = guild.owner
	await Onboarding().join_message(channel)
	dbserver = ServerTransactions().get(guild.id)
	Queue().add(DashServers().update_servers([dbserver]), 0)


@bot.event
async def on_guild_remove(guild) :
	# Waits for the log buffer to flush before reading it, so it runs apart from this event.
	# Scheduled first: the DEV notice used to crash before it got here (AGEVERIFIER-K1).
	bot.loop.create_task(quickleaves.capture(guild))
	# An unavailable guild has no name.
	await notify_dev(bot, f"Ageverifier left a server and is now in {len(bot.guilds)} servers.")
	await notify_audit(bot, f"Left `{guild.name or 'unknown server'}({guild.id})`")


# cogloader
@bot.event
async def setup_hook() :
	directories = ["modules", "listeners", "tasks"]
	loaded = []
	for directory in directories :
		try :
			# Loop through all the files in the directory, and load them.
			for filename in os.listdir(directory) :

				if filename.endswith('.py') :



					await bot.load_extension(f"{directory}.{filename[:-3]}")
					loaded.append(f"{directory}.{filename[:-3]}")
				else :
					logging.info(f'Unable to load {filename[:-3]} in {directory}')
		except FileNotFoundError :
			os.mkdir(directory)
			pass
	logging.info(f'Loaded {len(loaded)} modules: {", ".join(loaded)}')
	bot.add_view(IdVerifyButton())
	bot.add_view(VerifyButton())
	bot.add_view(ReVerifyButton())
	bot.add_view(ApprovalButtons())
	bot.add_view(dobentry())
	bot.add_view(IdSubmitButton())
	bot.add_view(IdReviewButton())
	bot.add_dynamic_items(IdWithdrawButton, PremiumOfferButton, HelpSelect, HelpPageButton)
	bot.add_view(OnboardingLayout())
	bot.add_view(CrossServerAccessButton())

@bot.command(aliases=["cr", "reload"])
@commands.has_permissions(administrator=True)
async def cogreload(ctx) :
	if ctx.author.id != bot.DEV :
		return await ctx.send("You are not allowed to use this command.")
	filesloaded = []
	for filename in os.listdir("modules") :
		if filename.endswith('.py') :
			await bot.reload_extension(f"modules.{filename[:-3]}")
			filesloaded.append(filename[:-3])
	fp = ', '.join(filesloaded)
	await ctx.send(f"Modules loaded: {fp}")
	await bot.tree.sync()
	await sync_dev_guild(bot)


@bot.command()
async def leave_server(ctx, guildid: int) :

	if ctx.author.id != bot.DEV :
		return await ctx.send("You are not allowed to use this command.")
	guild = bot.get_guild(guildid)
	if not guild :
		guild = bot.fetch_guild(guildid)
	await guild.leave()
	await ctx.send(f"Left {guild}")
	return None


# EXECUTES THE BOT WITH THE SPECIFIED TOKEN.
# EXECUTES THE BOT WITH THE SPECIFIED TOKEN.



# @app.on_event("startup")
# async def app_startup() :
# 	# Start Discord bot in a separate thread
# 	threading.Thread(target=lambda : asyncio.run(run())).start()
# bot.run(DISCORD_TOKEN)