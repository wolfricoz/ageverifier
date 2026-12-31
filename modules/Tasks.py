"""This cogs handles all the tasks."""
import asyncio
import logging
import os
from datetime import datetime, time, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord_py_utilities.invites import check_guild_invites
from discord_py_utilities.messages import send_message

from classes.responses import send_response
from classes import topgg
from classes.AgeCalculations import AgeCalculations
from classes.access import AccessControl
from classes.ageroles import change_age_roles
from classes.blacklist import blacklist_check
from classes.dashboard.Servers import Servers
from classes.dashboard.Users import erase_website_account
from classes.devguild import dev_guild_only
from classes.encryption import Encryption
from classes.invitecleanup import record_invite_usage, scheduled_cleanup
from classes.lobby.Clean import clean_lobby
from classes.lobby.Quarantine import release_expired
from classes.permissions_notice import PermissionNotice
from classes.support import quickleaves, weeklyreport
from classes.support.loops import keep_running
from classes.support.RetentionPolicy import delete_old_lobby_logs, enforce_data_retention_policy
from classes.support.queue import Queue
from classes.verification.idmessages import expire_id_messages
from classes.verification.reminders import send_abandoned_reminders
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ServerTransactions import ServerTransactions
from databases.transactions.UserTransactions import UserTransactions
from modules.DevTools import check_access
from resources.data.config_variables import INVITE_CLEANUP_DAYS_KEY, INVITE_CLEANUP_HOUR, WEEKLY_REPORT_HOUR

DEBUG = os.getenv("DEBUG")


class Tasks(commands.Cog) :
	"""
	This is the bot's engine room! This module handles all the automated, behind-the-scenes tasks that keep everything running smoothly.
	You'll find tasks for cleaning up old messages, updating user data, refreshing server configurations, and much more.
	Most of these functions run on a schedule and don't require any user interaction.
	There is one command available for administrators to manually trigger a specific task.
	"""

	def __init__(self, bot: commands.AutoShardedBot) :
		"""loads tasks"""
		self.bot = bot
		self.index = 0
		self.config_reload.start()
		self.check_users_expiration.start()
		self.check_active_servers.start()
		self.sync_configs.start()
		self.update_age_roles.start()
		# self.database_ping.start()
		self.refresh_invites.start()
		self.clean_guilds.start()
		self.anonymize_data.start()
		self.update_invites.start()
		self.verification_reminders.start()
		self.weekly_report.start()
		self.expire_id_images.start()
		self.release_quarantines.start()
		self.post_topgg_stats.start()
		self.cleanup_invites.start()


	def cog_unload(self) :
		"""unloads tasks"""
		self.config_reload.cancel()
		self.check_users_expiration.cancel()
		self.check_active_servers.cancel()
		self.sync_configs.cancel()
		self.update_age_roles.cancel()
		# self.database_ping.cancel()
		self.refresh_invites.cancel()
		self.clean_guilds.cancel()
		self.anonymize_data.cancel()
		self.update_invites.cancel()
		self.verification_reminders.cancel()
		self.weekly_report.cancel()
		self.expire_id_images.cancel()
		self.release_quarantines.cancel()
		self.post_topgg_stats.cancel()
		self.cleanup_invites.cancel()

	@tasks.loop(minutes=10)
	@keep_running
	async def config_reload(self) :
		"""Reloads the config for the latest data."""
		# Storing old config for debugging
		ConfigData().output_to_json()
		# Replaces the cache in one go instead of clearing it, so nothing has to load guilds one by one afterwards.
		await ConfigData().load_all_guilds(guild.id for guild in self.bot.guilds)
		AccessControl().reload()
		for guild in self.bot.guilds :
			try :
				self.bot.invites[guild.id] = await guild.invites()
			except discord.errors.Forbidden :
				print(f"Unable to get invites for {guild.name}")
				# Names the server + how to fix, instead of a context-free owner DM.
				await PermissionNotice.notify(guild, missing=["manage_guild"],
				                              purpose="read invite data for invite tracking")
			except discord.HTTPException as e :
				# Left the server since the loop started (Unknown Guild, AGEVERIFIER-82) or rate limited;
				# raising here would stop the task until the next restart.
				logging.info(f"Could not fetch invites for {guild.name}: {e}")

	async def user_expiration_update(self, userids) :
		"""updates entry time, if entry is expired this also removes it."""
		logging.debug(f"Checking all entries for expiration at {datetime.now()}")
		# Making a list of all members and removing duplicates.
		members = list(set([member for guild in self.bot.guilds for member in guild.members]))
		for member in members :
			await asyncio.sleep(0.001)
			await self.update_user_time(member, userids)

	async def update_user_time(self, member, userids) :
		if member.id not in userids :
			logging.info(f"User {member.id} not found in database, adding.")
			UserTransactions().add_user_empty(member.id)
			return
		logging.debug(f"Updating entry time for {member.id}")
		UserTransactions().update_entry_date(member.id)

	async def user_expiration_remove(self) :
		"""removes expired entries."""

		await self.dob_expiration_check()
		await self.clean_deleted_users()

	@staticmethod
	async def purge_record(userid, reason: str) -> bool :
		"""
		Permanently deletes one user without blocking the event loop. False when that failed; one record that can't
		be deleted must not keep the others past their date.
		"""
		try :
			return await asyncio.to_thread(UserTransactions().permanent_delete, userid, reason)
		except Exception as e :
			logging.error(f"Could not delete the expired record of {userid}: {e}", exc_info=True)
			return False

	async def dob_expiration_check(self) :
		"""
		removes expired entries based on dob expiration
		:return:
		"""
		records = UserTransactions().get_all_expired()
		count = 0
		for entry in records :
			if count % 10 == 0 :
				logging.info(f"Processed {count} expired entries so far.")
				await asyncio.sleep(0)
			if not await self.purge_record(entry[0], "Expiration Check (Entry Expired)") :
				continue
			# logging.info("DEV: EXPIRATION CHECK DISABLED")
			logging.info(f"Database record: {entry[0]} expired with date: {entry[1]}")
			count += 1
		logging.info(f"Finished checking all expired entries, total removed: {count}")

	async def clean_deleted_users(self) :
		"""
		removes expired entries based on GDPR deletion expiration
		:return:
		"""
		records = UserTransactions().get_all_soft_deleted(expired=True)
		count = 0
		for entry in records :
			if count % 10 == 0 :
				logging.info(f"Processed {count} GDPR expired entries so far.")
			# The delete and the increment used to sit inside the modulo guard above, so
			# count stuck at 1 after the first record and the guard never matched again -
			# every remaining entry was skipped and the GDPR purge silently did nothing.
			if not await self.purge_record(entry, "GDPR Removal (30 days passed)") :
				# Still in the database, so the next run tries again, website account included.
				continue
			await erase_website_account(entry)
			count += 1
		logging.info(f"Finished checking all GDPR expired entries, total removed: {count}")

	@tasks.loop(hours=12)
	@keep_running
	async def check_users_expiration(self) :
		"""updates entry time, if entry is expired this also removes it."""
		logging.info("Checking for expired entries.")
		userdata = UserTransactions().get_all_users()
		userids = [x.uid for x in userdata]
		await self.user_expiration_update(userids)
		await self.user_expiration_remove()
		logging.info("Finished checking all entries")

	@tasks.loop(hours=24)
	@keep_running
	async def clean_guilds(self) :
		"""This function cleans up the guilds from left-over messages, and inactive users"""
		await asyncio.sleep(15)
		logging.info("Cleaning up guilds.")
		access_control = AccessControl()
		if len(access_control.premium_guilds) < 1 :
			access_control.add_premium_guilds_to_list()
		premium_guilds = access_control.premium_guilds
		for gid in premium_guilds :
			guild = self.bot.get_guild(gid)
			if not guild :
				continue
			kick = ConfigData().get_toggle(guild.id, "KICK_ON_CLEAN")

			Queue().add(clean_lobby(self.bot, guild, kick=kick))

	@tasks.loop(minutes=10)
	@keep_running
	async def refresh_invites(self) :
		# Replaced per server: emptying them all first left members who joined during the refresh without an invite.
		fetched = {}
		for guild in self.bot.guilds :
			try :
				fetched[guild.id] = await guild.invites()
				self.bot.invites[guild.id] = fetched[guild.id]
			except Exception as e :
				logging.warning(f"Could not refresh invites for {guild.name}: {e}")
				continue
		# The use counts let the invite cleanup tell when an invite was last used.
		await record_invite_usage(fetched)

	@tasks.loop(hours=1)
	@keep_running
	async def check_active_servers(self) :
		"""Keeps the servers table in sync with the guilds the bot is in.

		Only lightweight server state is touched here (active / name / owner /
		member_count). Config defaults are seeded once for brand-new guilds by
		ServerTransactions.add(); backfilling newly-introduced config keys to
		existing guilds is handled separately by the daily sync_configs task.
		"""
		db_ids = set(await asyncio.to_thread(ServerTransactions().get_all))
		live_ids = {guild.id for guild in self.bot.guilds}

		new_ids = live_ids - db_ids          # guilds we don't have a row for yet
		removed_ids = db_ids - live_ids      # rows for guilds we're no longer in

		count = 0
		total = len(self.bot.guilds)

		for guild in self.bot.guilds :
			try :
				await blacklist_check(guild, self.bot)
			except Exception as e :
				# One server must not end the hourly sync for all the others.
				logging.error(f"Blacklist check failed for {guild.id}: {e}", exc_info=True)
			await asyncio.sleep(0)
			if count % 10 == 0 :
				logging.info(f"updating active servers: processed {count}/{total} guilds so far.")
			count += 1

			try :
				if guild.id in new_ids :
					# Brand-new server: full add() also seeds its default config.
					await asyncio.to_thread(ServerTransactions().add, guild.id,
					                        active=True,
					                        name=guild.name,
					                        owner=guild.owner,
					                        member_count=guild.member_count,
					                        reload=False,
					                        )
				else :
					# Existing server: lightweight state refresh only, no config churn.
					await asyncio.to_thread(ServerTransactions().update, guild.id,
					                        active=True,
					                        name=guild.name,
					                        owner=guild.owner.name if guild.owner else 'unknown',
					                        member_count=guild.member_count,
					                        owner_id=guild.owner_id if guild.owner_id else 0,
					                        reload=False,
					                        )
			except Exception as e :
				logging.exception(f"Error syncing guild {guild.name} ({guild.id}) to the database: error: {e}")
				continue

		# Deactivate (or delete) servers the bot is no longer a member of.
		logging.info(f"pending removal: {removed_ids}")
		for gid in removed_ids :
			try :
				guild = self.bot.get_guild(gid)
				if guild is None :
					guild = await self.bot.fetch_guild(gid)
			except discord.errors.NotFound :
				await asyncio.to_thread(ServerTransactions().delete, gid)
				continue
			except discord.Forbidden :
				# Discord still has the server, but the bot is no longer in it.
				await asyncio.to_thread(ServerTransactions().update, gid, active=False, reload=False)
				continue
			except discord.HTTPException as e :
				logging.info(f"Could not check server {gid}, trying again next hour: {e}")
				continue
			await asyncio.to_thread(ServerTransactions().update, gid,
			                        active=False,
			                        name=guild.name,
			                        owner=guild.owner.name if guild.owner else None,
			                        member_count=guild.member_count,
			                        owner_id=guild.owner.id if guild.owner else None,
			                        reload=False,
			                        )

		guilds = await asyncio.to_thread(ServerTransactions().get_all, id_only=False)

		await asyncio.to_thread(Queue().add, Servers().update_servers(guilds), 0)
		await asyncio.sleep(0)

		AccessControl().reload()

	@tasks.loop(hours=24)
	@keep_running
	async def sync_configs(self) :
		logging.info("Syncing config defaults across all guilds.")
		inserted = await asyncio.to_thread(ServerTransactions().backfill_config)
		if inserted :
			await ConfigData().load_all_guilds(guild.id for guild in self.bot.guilds)
		logging.info(f"Config sync complete. Inserted {inserted} missing config rows.")

	@tasks.loop(hours=24 * 3)
	@keep_running
	async def update_age_roles(self) :
		logging.info("Updating age roles.")
		if self.update_age_roles.current_loop == 0 :
			logging.info("Skipping age role update on startup.")
			return
		for guild in self.bot.guilds :
			await asyncio.sleep(0.001)
			if ConfigData().get_key_or_none(guild.id, "auto_update_age_roles") != "ENABLED" :
				logging.info(f"Skipping {guild.name} age role update.")
				continue
			rem_roles = (ConfigData().get_key_or_none(guild.id, "verification_remove_role") or []) + (
					ConfigData().get_key_or_none(guild.id, "server_join_role") or [])
			mod_lobby = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, "approval_channel"))
			if mod_lobby is None :
				logging.info(f"Mod lobby not found in {guild.name}, skipping age role update.")
				continue
			if not rem_roles :
				Queue().add(send_message(mod_lobby,
				                         f"Your server does not have any removal roles or on join roles setup, because of this automatic age role updates are disabled to prevent users in the lobby from getting age roles."),
				            priority=0)
				continue
			lobby_roles = {int(role) for role in rem_roles}
			for member in guild.members :
				try :
					member_data = UserTransactions().get_user(member.id)
					if member_data is None or member_data.date_of_birth is None :
						continue
					date_of_birth = Encryption().decrypt(member_data.date_of_birth)
					if "-" in date_of_birth :
						date_of_birth = date_of_birth.replace("-", "/")
						UserTransactions().update_user_dob(member.id, date_of_birth, guild.name)
					age = AgeCalculations.dob_to_age(date_of_birth)
					if any(role.id in lobby_roles for role in member.roles) :
						logging.info(f"User {member.name} still in the lobby")
						continue
					Queue().add(change_age_roles(guild, member, age, remove=True), priority=0)
				except Exception as e :
					logging.error(f"Error calculating age for {member.name}: {e}", exc_info=True)
					continue

	# Disabled, since the status page pings the bot every 5 minutes anyway.
	# @tasks.loop(minutes=1)
	# async def database_ping(self) :
	# 	"""pings the database to keep the connection alive"""
	# 	logging.debug("Pinging database.")
	# 	DatabaseTransactions().ping_db()

	@tasks.loop(hours=24)
	@keep_running
	async def anonymize_data(self) :
		logging.info("Starting data anonymization.")
		try :
			enforce_data_retention_policy()
		except Exception as e :
			logging.error(f"Data retention failed: {e}", exc_info=True)
		try :
			await delete_old_lobby_logs(self.bot)
		except Exception as e :
			# A failing run must not stop the rest of the retention work; tomorrow's run picks the rows up again.
			logging.error(f"Lobby log retention failed: {e}", exc_info=True)
		logging.info(f"Deleted {await asyncio.to_thread(quickleaves.prune)} expired quick leave files.")
		logging.info("Data anonymized.")

	@tasks.loop(hours=12)
	@keep_running
	async def update_invites(self) :
		if self.update_invites.current_loop == 0 :
			logging.info("Skipping invite update on startup.")
			return
		servers = ServerTransactions().get_invalid_invites()
		if not servers :
			logging.info("No invites to updates.")
			return
		server_count = len(servers)
		count = 0
		for server in servers :
			if count % 10 == 0 :
				logging.info(f"Updating {count}/{server_count} servers.")
				await asyncio.sleep(0)
			# Servers is keyed on `guild`; it has no `id` column (AGEVERIFIER-FQ).
			guild = self.bot.get_guild(server.guild)
			if guild is None :
				continue
			try :
				invite = await check_guild_invites(self.bot, guild, server.invite)
			except Exception as e :
				# check_guild_invites raises when no channel is accessible (AGEVERIFIER-JP);
				# one server must not stop the task for the rest.
				logging.warning(f"Could not update the invite for guild {guild.id}: {e}")
				continue
			ServerTransactions().update(server.guild, invite=invite, invite_date=datetime.now())
			count += 1
		logging.info(f"Updated {count}/{server_count} servers.")


	@tasks.loop(minutes=5)
	async def verification_reminders(self) :
		"""Reminds members who opened the online verification page but did not finish it."""
		try :
			await send_abandoned_reminders(self.bot)
		except Exception as e :
			# A failing run must not stop the loop; the next run picks the same links up again.
			logging.error(f"Abandoned verification reminders failed: {e}", exc_info=True)

	@tasks.loop(time=time(hour=WEEKLY_REPORT_HOUR, tzinfo=timezone.utc))
	async def weekly_report(self) :
		"""Posts the weekly developer stats report to the stats channel. Runs daily, only reports on Sundays."""
		if datetime.now(tz=timezone.utc).weekday() != 6 :
			return
		try :
			await weeklyreport.send(self.bot)
		except Exception as e :
			# A failing report must not stop the loop; next Sunday tries again.
			logging.error(f"Weekly stats report failed: {e}", exc_info=True)

	@tasks.loop(hours=1)
	async def expire_id_images(self) :
		"""Deletes ID images that waited longer than 7 days for review, as the member was promised."""
		try :
			await expire_id_messages(self.bot)
		except Exception as e :
			# A failing run must not stop the loop; the next run picks the same records up again.
			logging.error(f"ID image expiry failed: {e}", exc_info=True)

	@tasks.loop(minutes=10)
	async def release_quarantines(self) :
		"""Takes the quarantine role off members who failed a join requirement once their time is up."""
		try :
			released = await release_expired(self.bot)
			if released :
				logging.info(f"Released {released} member(s) from quarantine.")
		except Exception as e :
			# A failing run must not stop the loop; the next run picks the same members up again.
			logging.error(f"Quarantine release failed: {e}", exc_info=True)

	@tasks.loop(hours=1)
	async def post_topgg_stats(self) :
		"""Posts the server count to top.gg. Hourly, as top.gg blocks a token for an hour when it is rate limited."""
		try :
			await topgg.post_stats(self.bot)
		except Exception as e :
			# A failing run must not stop the loop; the next run tries again.
			logging.error(f"Posting stats to top.gg failed: {e}", exc_info=True)

	@tasks.loop(time=time(hour=INVITE_CLEANUP_HOUR, tzinfo=timezone.utc))
	@keep_running
	async def cleanup_invites(self) :
		"""Deletes unused invites in the premium servers that turned on the scheduled cleanup (/invites auto)."""
		for guild_id in AccessControl().premium_guilds :
			days = ConfigData().get_key_int_or_zero(guild_id, INVITE_CLEANUP_DAYS_KEY)
			guild = self.bot.get_guild(guild_id)
			if days <= 0 or guild is None :
				continue
			Queue().add(scheduled_cleanup(guild, days), 0)

	@app_commands.command(name="expirecheck")
	@app_commands.checks.has_permissions(administrator=True)
	async def expirecheck(self, interaction: discord.Interaction) :
		"""
		This command allows an administrator to manually start the process of checking for expired user data.
		Normally, this check runs automatically every 12 hours. This is useful if you want to force an immediate data cleanup.
		You must have Administrator permissions to use this command.
		"""
		# restart() only schedules the run; it finishes in the background, so there is no result to report here.
		self.check_users_expiration.restart()
		await send_response(interaction, "Started the expired-data check. It runs in the background and removes "
		                                 "records that are past their retention period.", ephemeral=True)

	@update_age_roles.before_loop
	async def before_update_age_roles(self) :
		"""stops event from starting before the bot has fully loaded"""
		await self.bot.wait_until_ready()

	@check_users_expiration.before_loop
	async def before_expire(self) :
		"""stops event from starting before the bot has fully loaded"""
		await self.bot.wait_until_ready()

	@config_reload.before_loop  # it's called before the actual task runs
	async def before_checkactiv(self) :
		"""stops event from starting before the bot has fully loaded"""
		await self.bot.wait_until_ready()

	@check_active_servers.before_loop
	async def before_serverhcheck(self) :
		await self.bot.wait_until_ready()

	@sync_configs.before_loop
	async def before_sync_configs(self) :
		await self.bot.wait_until_ready()

	# @database_ping.before_loop
	# async def before_ping(self) :
	# 	"""stops event from starting before the bot has fully loaded"""
	# 	await self.bot.wait_until_ready()

	@clean_guilds.before_loop
	async def before_cleanup(self) :
		"""stops event from starting before the bot has fully loaded"""
		await self.bot.wait_until_ready()

	@verification_reminders.before_loop
	async def before_verification_reminders(self) :
		await self.bot.wait_until_ready()

	@weekly_report.before_loop
	async def before_weekly_report(self) :
		await self.bot.wait_until_ready()

	@expire_id_images.before_loop
	async def before_expire_id_images(self) :
		await self.bot.wait_until_ready()

	@release_quarantines.before_loop
	async def before_release_quarantines(self) :
		await self.bot.wait_until_ready()

	@post_topgg_stats.before_loop
	async def before_post_topgg_stats(self) :
		await self.bot.wait_until_ready()

	@anonymize_data.before_loop
	async def before_dataanonymize(self) :
		"""stops event from starting before the bot has fully loaded"""
		await self.bot.wait_until_ready()

	@dev_guild_only
	@app_commands.command(name="sync_servers",
	                      description="[DEV] Forces all servers to be synced with the dashboard")
	@check_access()
	async def inspect_queue(self, interaction: discord.Interaction) :
		"""
		[DEV] Inspects the current state of the task queue for debugging.

		**Permissions:**
		- `Developer`
		"""
		self.check_active_servers.restart()
		await send_response(interaction, "Started syncing all servers with the dashboard in the background.", ephemeral=True)

	@dev_guild_only
	@app_commands.command(name="stats_report",
	                      description="[DEV] Posts the weekly stats report for the last 7 days to the stats channel now")
	@check_access()
	async def stats_report(self, interaction: discord.Interaction) :
		"""
		[DEV] Posts the weekly developer stats report now, covering the last 7 days, instead of waiting for Sunday.

		**Permissions:**
		- `Developer`
		"""
		await send_response(interaction, "Building the weekly stats report.", ephemeral=True)
		sent = await weeklyreport.send(self.bot)
		await interaction.followup.send("Report posted to the stats channel." if sent else
		                                "The report could not be posted, check the logs.", ephemeral=True)


async def setup(bot) :
	"""Adds the cog to the bot."""
	await bot.add_cog(Tasks(bot))
