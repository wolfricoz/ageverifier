import asyncio
import logging

import discord
from discord.utils import get
from discord_py_utilities.exceptions import NoChannelException, NoPermissionException
from discord_py_utilities.messages import send_message
from discord_py_utilities.permissions import check_missing_channel_permissions, check_missing_guild_permissions, \
	find_first_accessible_text_channel

from classes.config.utils import ConfigUtils, format_config_value, is_unset
from classes.permissions_notice import AGEVERIFIER_PERMISSIONS_DOCS, DISCORD_PERMISSIONS_DOCS, PermissionNotice, \
	default_channel_perms, describe_permission
from classes.support.queue import Queue
from databases.transactions.AgeRoleTransactions import AgeRoleTransactions
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ConfigTransactions import ConfigTransactions
from resources.data.config_variables import MAX_MESSAGE_LENGTH, MESSAGE_DESTINATION_KEYS, MESSAGE_LENGTH_LIMITS, \
	MESSAGE_PLACEHOLDERS, SETUP_MESSAGES, \
	VERIFICATION_KEY, VerificationMethods, available_toggles, channelchoices, config_title, is_required_key, \
	messagechoices, rolechoices
from views.buttons.confirmButtons import confirmAction
from views.select.configselectroles import ConfigSelectChannels, ConfigSelectRoles, ConfigSelectVerificationMode


def is_issue(check: dict) -> bool :
	"""Whether a permission check entry needs fixing; an optional setting left unset is a choice, not a problem."""
	return check["status"] != "ok" and not (check["status"] == "not_set" and check.get("optional"))


def check_mark(check: dict) -> str :
	if check["status"] == "ok" :
		return "✅"
	return "❌" if is_issue(check) else "⚪"


async def delete_quietly(msg: discord.Message) -> None :
	"""Deletes a setup prompt; staff often delete it themselves (or the channel) first (AGEVERIFIER-C7)."""
	try :
		await msg.delete()
	except (discord.NotFound, discord.Forbidden) :
		pass


async def defer_quietly(interaction: discord.Interaction) -> bool :
	"""Acknowledges a setup interaction so Discord doesn't drop it after its 3-second deadline.
	Returns False when Discord already dropped it (Unknown interaction, AGEVERIFIER-G6); setup
	then carries on and setup_response answers in the channel instead. Never raises."""
	if interaction.response.is_done() :
		return True
	try :
		await interaction.response.defer(ephemeral=True, thinking=True)
		return True
	except discord.HTTPException as e :
		logging.info(f"Setup interaction in {interaction.guild_id} could not be deferred: {e}")
		return False


async def setup_response(interaction: discord.Interaction, text: str, ephemeral: bool = False) :
	"""Answers the user who ran setup, and never raises. Setup waits up to 30 minutes per step, but the
	interaction token expires after 15 (Invalid Webhook Token, AGEVERIFIER-JM) and can be dead from the
	start when the defer missed Discord's deadline (AGEVERIFIER-G6); then the answer goes to the channel."""
	if not interaction.is_expired() :
		try :
			if interaction.response.is_done() :
				# After the defer only the followup reaches the user; send_response would post in the channel.
				return await interaction.followup.send(text, ephemeral=ephemeral)
			return await interaction.response.send_message(text, ephemeral=ephemeral)
		except discord.HTTPException as e :
			logging.info(f"Setup reply via the interaction failed in {interaction.guild_id}, using the channel: {e}")
		except Exception as e :
			logging.error(f"Setup reply via the interaction crashed in {interaction.guild_id}, using the channel: {e}",
			              exc_info=True)
	if interaction.guild is None or interaction.guild.me is None :
		# Removed from the server mid-setup: there is nobody left to tell (AGEVERIFIER-JT).
		logging.info(f"Setup ended after the bot left guild {interaction.guild_id}")
		return None
	try :
		return await send_message(interaction.channel, f"{interaction.user.mention} {text}")
	except Exception as e :
		logging.info(f"Could not post the setup reply in {interaction.guild.name}: {e}")
		return None


class ConfigSetup :
	"""This class is used to setup the configuration for the bot"""
	rolechoices = rolechoices
	channelchoices = channelchoices
	messagechoices = messagechoices
	available_toggles = available_toggles
	# Automatic setup always picks website verification, even over a method the server chose earlier.
	AUTO_VERIFICATION_METHOD = VerificationMethods.WEBSITE
	# Auto setup creates the Lobby category, its channels and a Verified role.
	AUTO_SETUP_PERMISSIONS = ["manage_channels", "manage_roles"]
	VERIFICATION_METHOD_LABELS = {
		VerificationMethods.BASIC    : "Basic",
		VerificationMethods.IDVERIFY : "ID verification",
		VerificationMethods.ALL      : "Basic + ID verification",
		VerificationMethods.WEBSITE  : "Website",
	}
	VERIFICATION_MODE_PROMPT = (
		"How should new members verify?\n"
		"**Website** (recommended): members verify on our online verification page.\n"
		"**Basic**: members enter their date of birth and age inside Discord.\n"
		"Currently set to **{current}**. 💎 ID verification can be set afterwards with `/config verification_mode`."
	)

	def __init__(self) :
		# Per instance: a class-level dict was shared by every server's setup, leaking
		# one server's channel ids into another server's config-change log.
		self.changes = {}
		self.verify_button_channel = None
		# Set when auto setup made its own lobby because the existing one is private.
		self.lobby_note = None

	async def manual(self, bot, interaction: discord.Interaction, channelchoices: dict, rolechoices: dict,
	                 messagechoices: dict) :
		logging.info("Manual setup started")
		# /config setup defers first thing; this only matters when manual() is called on its own.
		await defer_quietly(interaction)
		if await self.choose_verification_method(interaction) is False :
			return False
		for channelkey, channelvalue in channelchoices.items() :
			if not await self.prompt_choice(interaction, channelkey, channelvalue, "channel") :
				return False
		for key, value in rolechoices.items() :
			# Niche roles, set with /config roles; setup only asks for the ones verification uses.
			if key in ("return_remove_role", "invite_exempt_role") :
				continue
			if not await self.prompt_choice(interaction, key, value, "role") :
				return False
		# Only the three main messages: the others are niche (ID, premium) and are set with /config messages.
		for messagekey, messagevalue in messagechoices.items() :
			if messagekey not in MESSAGE_DESTINATION_KEYS :
				continue
			limit = MESSAGE_LENGTH_LIMITS.get(messagekey, MAX_MESSAGE_LENGTH)
			msg = await interaction.channel.send(f"Please set the message for {messagekey} (at most {limit} characters)\n"
			                                     f"{messagevalue}\n"
			                                     f"You can use {' '.join('{' + name + '}' for name in MESSAGE_PLACEHOLDERS)}\n"
			                                     f"Type `cancel` to cancel, or `next` to go to the next message")
			try :
				# Only this user in this channel: otherwise their next message anywhere,
				# even in another server, was taken as the answer and deleted.
				while True :
					result = await bot.wait_for('message', timeout=1800,
					                            check=lambda m : m.author == interaction.user and m.channel == interaction.channel)
					if len(result.content) <= limit :
						break
					# Their text stays in the channel, so they can copy and shorten it.
					await interaction.channel.send(f"That message has {len(result.content)} characters and the limit is "
					                               f"{limit}. Please send a shorter one.")
			except asyncio.TimeoutError :
				await delete_quietly(msg)
				await setup_response(interaction, "Setup timed out, run `/config setup` to try again.")
				return False
			if result.content.lower() == "cancel" :
				await delete_quietly(msg)
				await setup_response(interaction, "Setup has been cancelled")
				return False
			if result.content.lower() == "next" :
				# Staff sometimes delete their own answer first (AGEVERIFIER-FW).
				await delete_quietly(result)
				await delete_quietly(msg)
				continue
			self.changes[messagekey] = result.content
			ConfigTransactions().config_unique_add(interaction.guild.id, messagekey, result.content, overwrite=True)
			await delete_quietly(result)
			await delete_quietly(msg)
		Queue().add(ConfigUtils.log_change(interaction.guild, self.changes, user_name=interaction.user.name), 1)
		return True

	async def auto(self, interaction: discord.Interaction, channelchoices: dict, rolechoices: dict,
	               messagechoices: dict) :
		logging.info("Auto setup started")
		# Checked before confirming; otherwise setup stops halfway with a generic error.
		if missing := check_missing_guild_permissions(interaction.guild, self.AUTO_SETUP_PERMISSIONS) :
			await PermissionNotice.respond(interaction, missing=missing, purpose="create the lobby channels and roles")
			return False
		confirmation = confirmAction()
		await confirmation.send_message(interaction,
		                                "Are you sure you want to automatically setup the configuration for this server? You may see new channels and roles created and some configuration still needs to be done manually. Verification will be set to **Website** verification.",
		                                ephemeral=True)
		await confirmation.wait()

		if not confirmation.confirmed :
			await setup_response(interaction, "Setup has been cancelled")
			return False
		self.set_verification_method(interaction.guild.id, self.AUTO_VERIFICATION_METHOD)
		category = get(interaction.guild.categories, name="Lobby")
		if not category :
			category: discord.CategoryChannel = await interaction.guild.create_category(name="Lobby", overwrites={
				interaction.guild.default_role : discord.PermissionOverwrite(read_messages=False),
				interaction.guild.me           : discord.PermissionOverwrite(read_messages=True)
			})
		# False means the user cancelled a step and has already been told so.
		completed = await self.create_channels(interaction.guild, category, interaction) is not False
		if completed :
			# No interaction: auto setup only creates the Verified role; the optional roles stay on /config roles.
			completed = await self.create_roles(interaction.guild, rolechoices) is not False
		if completed :
			await self.set_messages(interaction.guild, messagechoices)
			self.verify_button_channel = await self.post_verify_button(interaction.guild)
		Queue().add(ConfigUtils.log_change(interaction.guild, self.changes, user_name=interaction.user.name), 1)
		return completed

	AUTO_VERIFY_BUTTON_TEXT = "Welcome! Click the button below to verify your age and get access to the server."

	async def post_verify_button(self, guild: discord.Guild) -> discord.TextChannel | None :
		"""Auto setup ends with the verify button in the lobby, so members can start straight away.
		Returns the lobby, or None when it has no lobby or the button could not be posted."""
		# Lazy import: the button's module pulls in the whole verification flow.
		from views.buttons.verifybutton import GDPR_DISCLOSURE, VerifyButton
		lobby = guild.get_channel_or_thread(ConfigData().get_channel_id(guild.id, "server_join_channel") or 0)
		if lobby is None :
			return None
		try :
			# Running auto setup again shouldn't stack a second button on the first.
			async for message in lobby.history(limit=50) :
				if message.author == guild.me and message.components :
					return lobby
			await lobby.send(f"{self.AUTO_VERIFY_BUTTON_TEXT}\n{GDPR_DISCLOSURE}", view=VerifyButton(guild.id))
		except discord.Forbidden :
			await PermissionNotice.notify(guild, channel=lobby, purpose="post the verify button in the lobby")
			return None
		return lobby

	async def choose_verification_method(self, interaction: discord.Interaction) :
		"""Manual setup's verification mode step. Returns False when the user cancelled."""
		current = ConfigData().get_key(interaction.guild.id, VERIFICATION_KEY, VerificationMethods.WEBSITE)
		view = ConfigSelectVerificationMode()
		prompt = self.VERIFICATION_MODE_PROMPT.format(current=self.VERIFICATION_METHOD_LABELS.get(current, current))
		msg = await interaction.channel.send(prompt, view=view)
		await view.wait()
		await delete_quietly(msg)
		if view.value == "next" :
			return True
		if view.value is None :
			await setup_response(interaction, "Setup has been cancelled")
			return False
		self.set_verification_method(interaction.guild.id, view.value)
		return True

	def set_verification_method(self, guild_id: int, method: VerificationMethods) :
		self.changes[VERIFICATION_KEY] = str(method)
		ConfigTransactions().config_unique_add(guild_id, VERIFICATION_KEY, method, overwrite=True)

	async def add_roles_to_channel(self, channel, roles) :
		for r in roles :
			await channel.set_permissions(r, read_messages=True, send_messages=True)

	async def create_channels(self, guild, category, interaction=None) :
		channelchoices = self.channelchoices
		logging.info(channelchoices)
		if guild is None :
			logging.warning("Guild is None, cannot create channels")
			return None

		for channelkey, channelvalue in channelchoices.items() :
			channel = None
			logging.info("setting up channel: " + channelkey)
			try :
				match channelkey :
					case 'invite_log' :
						print("setting up invite info")
						channel = await self.create_staff_channel(guild, category, "invite-info",
						                                    "This channel shows you additional join "
						                                    "information about the user.")

					case 'verification_completed_channel' :
						verification_completed_channel: discord.TextChannel = get(guild.text_channels, name="general")
						if verification_completed_channel :
							logging.info("setting up verification_completed_channel channel: ")
							self.changes[channelkey] = verification_completed_channel.id
							ConfigTransactions().config_unique_add(guild.id, channelkey, verification_completed_channel.id,
							                                       overwrite=True)
							continue
						if interaction is None :
							logging.info("Automated Setup, skipping verification_completed_channel channel")
							continue
						if not await self.prompt_choice(interaction, channelkey, channelvalue, "channel") :
							return False
						continue
					# This is your general channel, where the welcome message will be posted
					case "server_join_channel" :
						# This is your lobby channel, where the lobby welcome message will be posted.
						# This is also where the verification process will start; this is where new users should interact with the bot.
						# this channel should be open to everyone.
						channel = await self.create_lobby(guild, category)

					case "age_log" :
						# This is the channel where the lobby logs will be posted.
						# This channel has to be hidden from the users; failure to do so will result in the bot leaving.
						channel = await self.create_staff_channel(guild, category, "lobby-log",
						                                    "This is where the ages of the users are logged, this channel should never be public.")
					# await self.add_roles_to_channel(channel, roles)

					case "approval_channel" :
						# This is where the verification approval happens.
						# This channel should be hidden from the users.
						channel = await self.create_staff_channel(guild, category, "lobby-moderation",
						                                    "This channel is where you approve your users and receive AgeVerifier-related information. This channel should never be public.")
					# await self.add_roles_to_channel(channel, roles)

					case "verification_failure_log" :
						# This is where failed verification logs will be posted.
						# This channel should be hidden from the users.
						channel = await self.create_staff_channel(guild, category, "id-check",
						                                    "This channel is where age discrepancies are flagged for ID verification. This channel should never be public.")
					# await self.add_roles_to_channel(channel, roles)
					case _ :
						continue


				try :
					if channel is None :
						if interaction is not None :
							await send_message(interaction.channel, f"Failed to create or find channel for {channelkey}, please set it up manually.")
						continue

					self.changes[channelkey] = channel.id
					ConfigTransactions().config_unique_add(guild.id, channelkey, channel.id, overwrite=True)
					# create_channels also runs on the automatic setup path where interaction
					# is None; only announce when a user triggered it (AGEVERIFIER-BJ).
					if interaction is not None :
						await send_message(interaction.channel, f"Channel for {channelkey} set to {channel.mention}")
					continue
				except Exception as e :
					logging.error(e, exc_info=True)
					continue
			except Exception as e :
				logging.error(e, exc_info=True)
				continue
		return True

	async def create_roles(self, guild, rolechoices, interaction=None) :
		skip_roles = ["RETURN_REMOVE_ROLE", "VERIFICATION_ADD_ROLE"]
		for key, value in rolechoices.items() :
			key = key.upper()
			if key == "RETURN_REMOVE_ROLE" :
				continue
			if key in skip_roles :
				if key == "VERIFICATION_ADD_ROLE" :
					if verified := [r for r in guild.roles if r.name.lower() == "verified"] :
						self.changes["VERIFICATION_ADD_ROLE"] = verified[0].id
						ConfigTransactions().config_unique_add(guild.id, "VERIFICATION_ADD_ROLE", verified[0].id, overwrite=True)
						continue
					verified = get(guild.roles, name="Verified")
					if verified is None :
						verified = await guild.create_role(name="Verified", reason="Setup")
					self.changes["VERIFICATION_ADD_ROLE"] = verified.id
					ConfigTransactions().config_unique_add(guild.id, "VERIFICATION_ADD_ROLE", verified.id, overwrite=True)
					continue

				continue
			if interaction is None :
				logging.info("Automated Setup, skipping role setup")
				continue
			if not await self.prompt_choice(interaction, key, value, "role") :
				return False
		return True

	@staticmethod
	def setup_prompt(guild_id: int, key: str, description: str, kind: str) -> str :
		"""One setup step: what it is, whether it's needed, and what Skip does with the current value."""
		current = ConfigData().get_key_or_none(guild_id, key)
		lines = [f"**{config_title(key)}** ({'required' if is_required_key(key) else 'optional'})", description]
		if is_unset(current) :
			lines.append(f"Not set yet. Pick a {kind}, or **Skip** to leave it unset.")
		else :
			lines.append(f"Current: {format_config_value(key, current)}. **Skip** keeps it, **Clear** removes it.")
		return "\n".join(lines)

	async def prompt_choice(self, interaction: discord.Interaction, key: str, description: str, kind: str) -> bool :
		"""Asks for one channel or role during setup. Returns False when the user cancelled."""
		guild = interaction.guild
		can_clear = not is_unset(ConfigData().get_key_or_none(guild.id, key))
		view = ConfigSelectChannels(can_clear) if kind == "channel" else ConfigSelectRoles(can_clear)
		# The current role is shown as a mention; it must not ping that role.
		msg = await interaction.channel.send(self.setup_prompt(guild.id, key, description, kind), view=view,
		                                     allowed_mentions=discord.AllowedMentions.none())
		await view.wait()
		await delete_quietly(msg)
		if view.value == "next" :
			return True
		if view.value is None :
			await setup_response(interaction, "Setup has been cancelled")
			return False
		if view.value == "clear" :
			ConfigTransactions().config_unique_remove(guild.id, key)
			self.changes[key] = None
			return True
		self.changes[key] = int(view.value[0])
		ConfigTransactions().config_unique_add(guild.id, key, int(view.value[0]), overwrite=True)
		return True

	async def set_messages(self, guild, messagechoices) :
		for messagekey, messagevalue in messagechoices.items() :
			default = SETUP_MESSAGES.get(messagekey)
			if default is None :
				# Not every message has a starting text worth writing during setup; the
				# verification button label, for instance, already falls back on its own.
				continue
			self.changes[messagekey] = default
			ConfigTransactions().config_unique_add(guild.id, messagekey, default, overwrite=True)

	async def create_staff_channel(self, guild, category, name, description=None) :
		"""A channel @everyone can't see, also when the category or an existing channel of that name is public.

		Hidden before it is used: these channels receive ages, dates of birth and ID checks."""
		hidden = {
			guild.default_role : discord.PermissionOverwrite(view_channel=False),
			guild.me           : discord.PermissionOverwrite(view_channel=True, send_messages=True),
		}
		existing = get(guild.text_channels, name=name)
		if existing and existing.permissions_for(guild.default_role).view_channel :
			# The bot's own access first, or hiding the channel would lock it out.
			await existing.set_permissions(guild.me, view_channel=True, send_messages=True)
			await existing.set_permissions(guild.default_role, view_channel=False)
		return await self.create_channel(guild, category, name, description, overwrites=hidden)

	async def create_lobby(self, guild, category) :
		"""The channel new members see: an existing lobby that @everyone can already see, or else a new one.

		A private channel named lobby is never opened: it can hold anything, and its history would become public."""
		names = ("lobby", "verification-lobby")
		existing = [channel for name in names for channel in guild.text_channels if channel.name == name]
		for channel in existing :
			if channel.permissions_for(guild.default_role).view_channel :
				return channel
		name = names[0]
		if existing :
			name = names[1]
			self.lobby_note = "Your existing lobby channel is private, so it was left alone and a new lobby was made."
		channel = await category.create_text_channel(
			name=name, topic="This is where the users enter your server and are welcomed.")
		await channel.set_permissions(guild.default_role, read_messages=True, send_messages=True)
		return channel

	async def create_channel(self, guild, category, name, description=None, overwrites=None) :
		channel = get(guild.text_channels, name=name)
		if not channel :
			# Without overwrites a new channel copies the category's permissions.
			options = {"overwrites" : overwrites} if overwrites else {}
			channel = await category.create_text_channel(name=name, **options)
		try :
			await channel.edit(topic=description)
		except discord.Forbidden :
			pass
		except Exception as e :
			logging.error(e, exc_info=True)
		return channel

	async def api_auto_setup(self, guild: discord.Guild) :
		self.set_verification_method(guild.id, self.AUTO_VERIFICATION_METHOD)
		category = get(guild.categories, name="Lobby")
		if not category :
			category: discord.CategoryChannel = await guild.create_category(name="Lobby", overwrites={
				guild.default_role : discord.PermissionOverwrite(read_messages=False),
				guild.me           : discord.PermissionOverwrite(read_messages=True)
			})
		# Run in order on this instance so self.changes is filled before it is logged and
		# the moderation channel exists before the completion notice is sent to it.
		await self.create_channels(guild, category)
		await self.create_roles(guild, rolechoices)
		await self.set_messages(guild, messagechoices)
		await self.post_verify_button(guild)
		lobby_mod = guild.get_channel_or_thread(ConfigData().get_key_int(guild.id, "approval_channel"))
		text = f"## Auto Setup for {guild.name} has been completed!"
		if self.lobby_note :
			text += f"\n{self.lobby_note}"
		Queue().add(send_message(lobby_mod, text), 0)
		Queue().add(send_message(guild.owner, text), 0)
		Queue().add(ConfigUtils.log_change(guild, self.changes, user_name="Dashboard"), 1)

	def done_message(self, guild: discord.Guild, setup_type: str) -> str :
		"""Tells staff what setup did, where the permission check lands, and what is left to do."""
		lines = ["✅ The config has been set up."]
		if self.lobby_note :
			lines.append(self.lobby_note)
		if self.verify_button_channel is not None :
			lines.append(f"The verify button is posted in {self.verify_button_channel.mention}.")
		else :
			lines.append("Next: post the verify button in your lobby with `/lobby button`.")
		report = self.permission_report_channel(guild)
		if isinstance(report, discord.abc.GuildChannel) :
			lines.append(f"The permission check is being posted in {report.mention}.")
		elif report is not None :
			lines.append("The permission check is being sent to the server owner's DMs.")
		if setup_type == 'auto' :
			lines.append("Optional roles (like roles to remove after verification) can be set with `/config roles`.")
		lines.append("Toggles for the bot's features are in `/config toggles`.")
		return "\n".join(lines)

	@staticmethod
	def permission_report_channel(guild: discord.Guild) :
		"""Where the permission check is posted, so setup can tell staff where to look."""
		channel = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, "approval_channel"))
		if channel is None :
			logging.warning("Mod channel is None, cannot check permissions")
			channel = find_first_accessible_text_channel(guild)
		if channel is None :
			# No approval channel and no channel the bot can post in (AGEVERIFIER-FY); the owner is the last resort.
			channel = guild.owner
		return channel

	async def check_channel_permissions(self, guild: discord.Guild) :
		"""Posts the permission check. Runs at the end of setup, so it never raises: a report that
		can't be delivered must not turn a finished setup into a failed command."""
		try :
			channel = self.permission_report_channel(guild)
			if channel is None :
				return None
			reports = [
				("-# Make sure AgeVerifier has the right permissions to operate", self.create_permission_channels_embed),
				("-# Make sure AgeVerifier has the right permissions to assign roles", self.create_permission_roles_embed),
			]
			for text, build in reports :
				embed = await build(guild)
				channel = await self.post_report(guild, channel, text, embed)
				if channel is None :
					return None
		except Exception as e :
			logging.error(f"Permission check failed in {getattr(guild, 'id', '?')}: {e}", exc_info=True)
		return None

	@staticmethod
	async def post_report(guild: discord.Guild, channel, text: str, embed: discord.Embed) :
		"""Posts one permission report, falling back to any channel the bot can post in.
		Returns where it landed, or None when there is nowhere left to post."""
		try :
			await send_message(channel, text, embed=embed)
			return channel
		except (discord.HTTPException, NoPermissionException, NoChannelException) :
			fallback = find_first_accessible_text_channel(guild)
		if fallback is None or fallback == channel :
			logging.info(f"Nowhere to post the permission check in {guild.id}")
			return None
		try :
			await send_message(fallback, text, embed=embed)
			return fallback
		except (discord.HTTPException, NoPermissionException, NoChannelException) :
			logging.info(f"Could not post the permission check in {guild.id}")
			return None

	# Shown under the embeds and on the dashboard, so both tell staff the same thing.
	# Only the steps for the problems the check found are shown, so an unset channel isn't sent to the permission settings.
	CHANNEL_PERMISSION_STEPS = [
		"Open the channel → **Edit Channel → Permissions**, add the **AgeVerifier** role, and enable the missing permissions.",
		"Or grant them server-wide: **Server Settings → Roles → AgeVerifier**.",
	]
	CHANNEL_NOT_SET_STEP = "Set the channels marked *Required, not set* with `/config channels`."
	ROLE_MANAGE_ROLES_STEP = "Enable **Manage Roles** for the **AgeVerifier** role in **Server Settings → Roles → AgeVerifier**."
	ROLE_ABOVE_BOT_STEP = "Drag the **AgeVerifier** role **above** every role it needs to assign — a bot can only manage roles below its own."
	ROLE_NOT_SET_STEP = "Set the roles marked *Required, not set* with `/config roles`."
	ROLE_NOT_FOUND_STEP = "The roles marked *Unable to retrieve role* no longer exist in this server. Set a replacement with `/config roles`."
	RERUN_STEP = "Re-run this check afterwards to confirm everything is green."

	@classmethod
	def channel_fix_steps(cls, checks: list[dict]) -> list[str] :
		statuses = {check["status"] for check in checks if is_issue(check)}
		if not statuses :
			return []
		steps = []
		if "missing" in statuses :
			steps += cls.CHANNEL_PERMISSION_STEPS
		if "not_set" in statuses :
			steps.append(cls.CHANNEL_NOT_SET_STEP)
		return steps + [cls.RERUN_STEP]

	@classmethod
	def role_fix_steps(cls, can_manage_roles: bool, checks: list[dict]) -> list[str] :
		statuses = {check["status"] for check in checks if is_issue(check)}
		if can_manage_roles and not statuses :
			return []
		steps = []
		if not can_manage_roles :
			steps.append(cls.ROLE_MANAGE_ROLES_STEP)
		if "above_bot" in statuses :
			steps.append(cls.ROLE_ABOVE_BOT_STEP)
		if "not_set" in statuses :
			steps.append(cls.ROLE_NOT_SET_STEP)
		if any(entry["status"] == "not_found" for check in checks for entry in check["roles"]) :
			steps.append(cls.ROLE_NOT_FOUND_STEP)
		return steps + [cls.RERUN_STEP]

	def audit_permissions(self, guild: discord.Guild) -> dict :
		"""The permission check as data. The Discord embeds and the dashboard API both render this."""
		channels = self.audit_channel_permissions(guild)
		roles = self.audit_role_permissions(guild)
		issue_count = sum(1 for check in channels["checks"] + roles["checks"] if is_issue(check))
		if not roles["manage_roles"]["granted"] :
			issue_count += 1
		return {
			"guild"       : {"id" : str(guild.id), "name" : guild.name},
			"ok"          : issue_count == 0,
			"issue_count" : issue_count,
			"channels"    : channels,
			"roles"       : roles,
			"docs"        : {"ageverifier" : AGEVERIFIER_PERMISSIONS_DOCS, "discord" : DISCORD_PERMISSIONS_DOCS},
		}

	def audit_channel_permissions(self, guild: discord.Guild) -> dict :
		checks = []
		for key in self.channelchoices.keys() :
			check = {"key" : key, "title" : config_title(key), "optional" : not is_required_key(key), "status" : "ok",
			         "channel_id" : None, "channel_name" : None, "missing" : []}
			try :
				channel = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, key))
				if channel is None :
					check["status"] = "not_set"
				else :
					check["channel_id"] = str(channel.id)
					check["channel_name"] = channel.name
					missing = check_missing_channel_permissions(channel, default_channel_perms(channel))
					if missing :
						check["status"] = "missing"
						check["missing"] = [describe_permission(perm) for perm in missing]
			except Exception as e :
				logging.error(e, exc_info=True)
				check["status"] = "error"
			check["message"] = self.channel_check_text(check)
			checks.append(check)
		return {
			"ok"        : not any(is_issue(check) for check in checks),
			"checks"    : checks,
			"fix_steps" : self.channel_fix_steps(checks),
		}

	@staticmethod
	def channel_check_text(check: dict, channel_ref: str | None = None) -> str :
		"""``channel_ref`` names the channel; the embed passes a mention, the dashboard gets #name."""
		if check["status"] == "not_set" :
			if check.get("optional") :
				return "Optional, not set. Set it with `/config channels` if you want to use it."
			return "Required, not set (or the channel no longer exists) — set it with `/config channels`"
		if check["status"] == "error" :
			return "Error checking permissions"
		if check["status"] == "missing" :
			channel_ref = channel_ref or f"#{check['channel_name']}"
			return f"{channel_ref} is missing: {', '.join(perm['label'] for perm in check['missing'])}"
		return "All required permissions are set"

	def audit_role_permissions(self, guild: discord.Guild) -> dict :
		top_role = guild.me.top_role
		can_manage_roles = guild.me.guild_permissions.manage_roles
		checks = [self.audit_role_key(guild, key, ConfigData().get_key_or_none(guild.id, key), top_role)
		          # The bot never gives invite exempt roles, so their place in the hierarchy doesn't matter.
		          for key in self.rolechoices.keys() if key != "invite_exempt_role"]
		for age_role in AgeRoleTransactions().get_all_guild(guild.id) :
			checks.append(self.audit_role_key(guild, "age role", age_role.role_id, top_role))
		checks = [check for check in checks if check is not None]
		return {
			"ok"           : can_manage_roles and not any(is_issue(check) for check in checks),
			"manage_roles" : {
				**describe_permission("manage_roles"),
				"granted" : can_manage_roles,
				"message" : "I have permission to give roles" if can_manage_roles else "I don't have permission to give roles",
			},
			"top_role"     : {"id" : str(top_role.id), "name" : top_role.name},
			"checks"       : checks,
			"fix_steps"    : self.role_fix_steps(can_manage_roles, checks),
		}

	def audit_role_key(self, guild: discord.Guild, key: str, data, top_role: discord.Role) -> dict | None :
		"""Checks every role stored under one config key (or one age role) against the bot's top role."""
		check = {"key" : key, "title" : config_title(key), "optional" : key != "age role" and not is_required_key(key),
		         "type" : "age role" if key == "age role" else "role", "status" : "ok", "roles" : []}
		if is_unset(data) :
			check["status"] = "not_set"
			check["message"] = "Optional, not set" if check["optional"] else "Required, not set — set it with `/config roles`"
			return check
		if isinstance(data, str | int) :
			data = [data]
		if not isinstance(data, list) :
			return None
		for role_id in data :
			entry = {"id" : str(role_id), "name" : None, "status" : "ok"}
			try :
				# Keys outside ConfigData.LIST_KEYS are cached as the raw database
				# string, and get_role only matches int keys.
				role = guild.get_role(int(role_id))
				if role is None :
					raise ValueError("Role is None")
				entry["name"] = role.name
				if role.position >= top_role.position :
					entry["status"] = "above_bot"
			except ValueError :
				entry["status"] = "not_found"
				entry["message"] = "Unable to retrieve role"
			except Exception as e :
				logging.error(e, exc_info=True)
				entry["status"] = "error"
				entry["message"] = "Error checking permissions"
			check["roles"].append(entry)

		above_bot = [entry for entry in check["roles"] if entry["status"] == "above_bot"]
		if above_bot :
			check["status"] = "above_bot"
			check["message"] = f"I don't have permission to assign roles: {', '.join(entry['name'] for entry in above_bot)}"
		elif any(entry["status"] != "ok" for entry in check["roles"]) :
			check["status"] = "error"
			check["message"] = "; ".join(f"{entry['id']}: {entry['message']}" for entry in check["roles"] if entry["status"] != "ok")
		else :
			check["message"] = f"I can assign {', '.join(entry['name'] for entry in check['roles'])}"
		return check

	async def create_permission_channels_embed(self, guild: discord.Guild) :
		audit = self.audit_channel_permissions(guild)
		embed = discord.Embed(title="Permissions Check (channels)", color=0x00ff00 if audit["ok"] else 0xff0000)
		embed.description = f"Checking channel permissions in {guild.name}:"
		for check in audit["checks"] :
			mention = f"<#{check['channel_id']}>" if check["channel_id"] else None
			embed.add_field(name=f"**{check['title']}** (`{check['key']}`)",
			                value=f"{check_mark(check)} {self.channel_check_text(check, mention)}", inline=False)
		if not audit["ok"] :
			self.add_fix_steps_field(embed, audit["fix_steps"])
		return embed

	async def create_permission_roles_embed(self, guild: discord.Guild) :
		audit = self.audit_role_permissions(guild)
		ement = discord.Embed(title="Permissions Check (roles)", color=0x00ff00 if audit["ok"] else 0xff0000)
		ement.description = f"Checking role permissions in {guild.name}:"
		mark = "✅" if audit["manage_roles"]["granted"] else "❌"
		ement.add_field(name=f"role giving permission", value=f"{mark} {audit['manage_roles']['message']}", inline=False)
		for check in audit["checks"] :
			# Leave room for the fix steps under Discord's 25 field limit.
			if len(ement.fields) > 20 :
				break
			self.add_role_check_fields(ement, check)
		if not audit["ok"] :
			self.add_fix_steps_field(ement, audit["fix_steps"])
		return ement

	@staticmethod
	def add_role_check_fields(embed: discord.Embed, check: dict) :
		key = check["key"]
		name = f"**{check['title']}**" if check["type"] == "age role" else f"**{check['title']}** (`{key}`)"
		if check["status"] in ("ok", "not_set", "above_bot") :
			embed.add_field(name=name, value=f"{check_mark(check)} {check['message']}", inline=False)
			if check["status"] != "above_bot" :
				return
		# Roles we could not look up get their own field, so staff can see which id is stale.
		for entry in check["roles"] :
			if entry["status"] in ("not_found", "error") :
				embed.add_field(name=f"**{check['title']} - {entry['id']}**", value=f"❌ {entry['message']}", inline=False)

	@staticmethod
	def add_fix_steps_field(embed: discord.Embed, steps: list[str]) :
		embed.add_field(
			name="How to fix",
			value="\n".join(f"{i}. {step}" for i, step in enumerate(steps, start=1)),
			inline=False,
		)
