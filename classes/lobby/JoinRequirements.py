import asyncio
import logging
from datetime import UTC, datetime, timedelta

import discord
from discord.ext.commands import Bot
from discord_py_utilities.messages import send_message
from discord_py_utilities.permissions import check_missing_guild_permissions

from classes.access import AccessControl
from classes.banwatch import BanWatch
from classes.lobby.Quarantine import apply_quarantine, quarantine_hours
from classes.messagedestination import send_dm
from classes.permissions_notice import PermissionNotice
from classes.support.queue import Queue
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ServerTransactions import ServerTransactions
from resources.data.config_variables import FAIL_ACTION


# Discord sends a new member's presence just after the join, so give it a moment before calling them offline.
PRESENCE_CHECKS = 5
PRESENCE_CHECK_DELAY = 2


class JoinRequirements :

	def __init__(self, bot: Bot, member: discord.Member) -> None :
		self.bot = bot
		self.member = member
		self.status = None
		self.reason = None
		self.presence = None

	# === Main functions ===

	async def evaluate(self) -> None :
		# Check is guild is premium
		if not AccessControl().is_premium(self.member.guild.id):
			return None
		# Refresh the member to fetch latest data from the api.
		await self.refresh_member()

		# setting up variables.
		self.status = None
		self.reason = None
		logging.info("JoinRequirements: Checking on join")
		# executing checks
		await self.execute_action(self.check_account_age)
		await self.execute_action(self.check_has_avatar)
		await self.execute_action(self.check_mutual_guilds)
		await self.execute_action(self.check_is_bot)
		await self.execute_action(self.check_has_bans)
		await self.execute_action(self.check_require_active_presence)
		await self.execute_action(self.check_filter_web_only_accounts)

		logging.info(f"JoinRequirements: result: {self.status}, reason: {self.reason}")

		if self.status and self.reason :
			logging.info(f"JoinRequirements: taking actions")
			# Setting up kick variables; these are only used when actually needing to kick.
			server = ServerTransactions().get(self.member.guild.id)
			lobby_channel = await ConfigData().get_channel(self.member.guild, "approval_channel")
			if not lobby_channel :
				# Only the report needs the channel; the member is still handled.
				logging.info(f"JoinRequirements: approval channel not set, the action is not reported.")
			invite = (server.invite if server else None) or "No invite set"
			removal_message = (
				f"**Removed from {self.member.guild.name}**\n\n"
				f"**Reason:** {self.reason}\n\n"
				f"If you'd like to rejoin once resolved, use this link: {invite}"
			)
			action = ConfigData().get_key(self.member.guild.id, FAIL_ACTION, "LOG").upper()

			if action == "KICK" :
				if not await self.kick(removal_message) :
					action = "LOG"

			if action == "QUARANTINE" and not await apply_quarantine(self.member) :
				# No role set, or Discord refused it: the member stays in without it, so staff see it as a log.
				action = "LOG"

			if lobby_channel :
				Queue().add(send_message(lobby_channel, " ", embed=self.create_embed(action)))
		return None

	async def kick(self, removal_message: str) -> bool :
		"""DMs and kicks the member. False when they are still in the server, so staff don't read that they were kicked."""
		purpose = "kick members who fail a join requirement"
		if missing := check_missing_guild_permissions(self.member.guild, ["kick_members"]) :
			await PermissionNotice.notify(self.member.guild, missing=missing, purpose=purpose)
			return False
		await send_dm(self.member, removal_message)
		try :
			await self.member.kick(reason=self.reason)
		except discord.NotFound :
			logging.info(f"JoinRequirements: {self.member.id} already left {self.member.guild.id}")
		except discord.Forbidden :
			# Kick Members is on, so the member's role is above AgeVerifier's; the notice covers that too.
			await PermissionNotice.notify(self.member.guild, missing=["kick_members"], purpose=purpose)
			return False
		except discord.HTTPException as e :
			logging.warning(f"JoinRequirements: could not kick {self.member.id} from {self.member.guild.id}: {e}")
			return False
		return True

	async def execute_action(self, check) -> None :
		if self.status :
			return
		await check()

	# === Check functions ===

	async def check_account_age(self) -> bool :
		# config
		days = ConfigData().get_key(self.member.guild.id, "MINIMUM_ACCOUNT_AGE", 7)
		enabled = ConfigData().get_toggle(self.member.guild.id, "ACCOUNT_AGE")
		if not enabled :
			return False

		# get_key returns the stored value as a str (e.g. '7'); timedelta needs an int
		# (AGEVERIFIER-F5). Coerce defensively, falling back to the 7-day default.
		try :
			days = int(days)
		except (TypeError, ValueError) :
			logging.warning(f"Invalid MINIMUM_ACCOUNT_AGE for guild {self.member.guild.id}: {days!r}; defaulting to 7.")
			days = 7

		created_at = self.member.created_at.astimezone(UTC)
		cut_off = datetime.now(UTC) - timedelta(days=days)
		if created_at > cut_off :
			self.status = True
			self.reason = f"Account is younger than {days} days."
			return True
		return False

	async def check_has_avatar(self) -> bool :
		enabled = ConfigData().get_toggle(self.member.guild.id, "HAS_AVATAR")
		if not enabled :
			return False

		if self.member.avatar is None or self.member.avatar == self.member.default_avatar :
			self.status = True
			self.reason = "Account does not have a profile avatar. If you recently updated your avatar, please wait up to 30 minutes before rejoining to allow Discord's API to sync."
			return True
		return False

	async def check_mutual_guilds(self) -> bool :
		enabled = ConfigData().get_toggle(self.member.guild.id, "MUTUAL_GUILDS")
		if not enabled :
			return False

		# min_mutuals = ConfigData().get_key(self.member.guild.id, "MINIMUM_MUTUAL_GUILDS", 1)
		min_mutuals = 1
		# mutual_guilds includes the server they just joined, which says nothing about them.
		others = [guild for guild in self.member.mutual_guilds if guild.id != self.member.guild.id]
		if len(others) < min_mutuals :
			self.status = True
			self.reason = f"Account shares fewer than {min_mutuals} other server(s) with the bot."
			return True
		return False

	async def check_is_bot(self) -> bool :
		enabled = ConfigData().get_toggle(self.member.guild.id, "IS_BOT")
		if not enabled :
			return False

		# If it's a normal user, they pass the check
		if not self.member.bot :
			return False

		inviter = None

		# Check audit logs to find who authorized the bot
		if self.member.guild.me.guild_permissions.view_audit_log :
			try :
				async for entry in self.member.guild.audit_logs(action=discord.AuditLogAction.bot_add, limit=5) :
					if entry.target.id == self.member.id :
						inviter = entry.user
						break
			except discord.Forbidden :
				pass

		if inviter :
			# Resolve the inviter to a Member object to accurately check guild permissions
			inviter_member = self.member.guild.get_member(inviter.id)

			# If the inviter is found and has Administrator permissions, allow the bot
			if inviter_member and inviter_member.guild_permissions.administrator :
				return False
			self.status = True
			self.reason = f"Unapproved Discord application. Added by a non-administrator: {inviter} ({inviter.id})."
		else :
			self.status = True
			self.reason = "Unapproved Discord application. Inviter could not be verified (Missing Audit Log permissions or not found)."

		return True  # Failed the check

	async def check_has_bans(self) -> bool :
		enabled = ConfigData().get_toggle(self.member.guild.id, "HAS_BANS")
		if not enabled :
			return False
		bans = await BanWatch().fetchBanCount(self.member.id)
		if bans and bans > 0 :
			self.status = True
			self.reason = f"User has {bans} ban(s) recorded in BanWatch."

		return False

	async def check_require_active_presence(self) -> bool :
		enabled = ConfigData().get_toggle(self.member.guild.id, "REQUIRE_ACTIVE_PRESENCE")
		if not enabled :
			return False
		if not self.bot.intents.presences:
			return False

		member = await self.presence_member()
		if member.status == discord.Status.offline :
			self.status = True
			self.reason = "Account is offline or invisible."
			return True
		return False

	async def check_filter_web_only_accounts(self) -> bool :
		enabled = ConfigData().get_toggle(self.member.guild.id, "FILTER_WEB_ONLY_ACCOUNTS")
		if not enabled :
			return False
		if not self.bot.intents.presences:
			return False
		# Fails if web client is active but mobile and desktop status are both offline
		member = await self.presence_member()
		if (member.web_status != discord.Status.offline and
				member.desktop_status == discord.Status.offline and
				member.mobile_status == discord.Status.offline) :
			self.status = True
			self.reason = "Account is connected via Web Client only."
			return True
		return False


	def create_embed(self, action)-> discord.Embed:
		# Determine color and dynamic title based on the action
		is_kick = action.upper() == "KICK"
		is_quarantine = action.upper() == "QUARANTINE"
		embed_color = discord.Color.red() if is_kick or is_quarantine else discord.Color.orange()
		embed_title = "🛑 Join Requirement Failure" if is_kick or is_quarantine else "⚠️ Join Requirement Warning"
		action_taken = "`LOGGED`"
		if is_kick :
			action_taken = "`KICKED`"
		if is_quarantine :
			action_taken = f"`QUARANTINED` for {quarantine_hours(self.member.guild.id)} hour(s)"

		# Create the embed
		embed = discord.Embed(
			title=embed_title,
			color=embed_color,
			timestamp=discord.utils.utcnow()  # Adds a clean timestamp at the bottom
		)

		# User information section
		embed.add_field(
			name="User",
			value=f"{self.member.mention}\n`{self.member.id}`",
			inline=True
		)

		# Action taken section
		embed.add_field(
			name="Action Taken",
			value=action_taken,
			inline=True
		)

		# Reason section (takes up the full width below the fields)
		embed.add_field(
			name="Reason",
			value=self.reason,
			inline=False
		)

		if self.member.avatar :
			embed.set_thumbnail(url=self.member.avatar.url)

		embed.set_footer(text="Security Log")
		return embed

	async def presence_member(self) -> discord.Member :
		"""The cached member, the only one with a presence: a member fetched from the API always reads as offline."""
		if self.presence is not None :
			return self.presence
		for check in range(PRESENCE_CHECKS) :
			if check :
				await asyncio.sleep(PRESENCE_CHECK_DELAY)
			self.presence = self.member.guild.get_member(self.member.id) or self.member
			if self.presence.status != discord.Status.offline :
				break
		return self.presence

	async def refresh_member(self):
		try:
			self.member = await self.member.guild.fetch_member(self.member.id)
		except:
			self.member = self.member