"""Config options for the bot."""
import asyncio
import datetime
import json
import logging
import os
import traceback

import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext import commands
from discord_py_utilities.exceptions import NoPermissionException
from discord_py_utilities.messages import send_message, send_response
from discord_py_utilities.permissions import check_missing_channel_permissions

from classes.access import AccessControl
from classes.config.utils import ConfigUtils
from classes.configsetup import ConfigSetup, defer_quietly, setup_response
from classes.membernotes import EMBED_FIELD_LIMIT
from classes.messagedestination import destination_key
from classes.support.queue import Queue
from databases.transactions.AgeRoleTransactions import AgeRoleTransactions
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ConfigTransactions import ConfigTransactions
from databases.transactions.DenialReasonTransactions import DenialReasonTransactions
from resources.data.config_variables import ID_NOTE_PLACEHOLDERS, MAX_DENIAL_REASONS, MAX_MESSAGE_LENGTH, \
	MAX_VERIFICATION_REMINDER_MINUTES, MESSAGE_DESTINATION_KEYS, MESSAGE_LENGTH_LIMITS, MESSAGE_PLACEHOLDERS, \
	MessageDestination, PREMIUM_VERIFICATION_METHODS, REVERIFICATION_KEY, VERIFICATION_KEY, \
	VERIFICATION_REMINDER_KEY, VerificationMethods, available_toggles, channelchoices, config_title, \
	lobby_approval_toggles, messagechoices, rolechoices
from views.buttons.confirm import Confirm
from views.modals.configinput import ConfigInputUnique
from views.modals.denialreasonmodal import DenialReasonModal
from views.v2.HelpLayout import HelpLayout

# Discord's limit on all text in one embed, with some room left for the field separators.
EMBED_TOTAL_LIMIT = 5800


class Config(commands.GroupCog, name="config",
             description="Commands for configuring the bot's settings in the server.") :
	"""
	Commands for configuring the bot's settings in the server.
	This includes setting up channels, roles, custom messages, and feature toggles.
	Most commands require 'Manage Server' permissions.
	"""

	def __init__(self, bot: commands.Bot) :
		self.bot = bot

	rolechoices = rolechoices
	channelchoices = channelchoices
	messagechoices = messagechoices
	available_toggles = available_toggles

	@app_commands.command(name="help", description="Are you stuck? This command will help you.")
	async def help(self, interaction: discord.Interaction) :
		"""
				If you're feeling stuck or need assistance with configuring the bot, this command will provide you with helpful information and guidance.

		"""
		await send_response(interaction, " ", view=HelpLayout())

	@app_commands.command(name='setup', description="Helps you get the bot set up on your server.")
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.choices(setup_type=[Choice(name=x, value=x) for x in ['dashboard', 'manual', 'auto']])
	async def configsetup(self, interaction: discord.Interaction, setup_type: Choice[str]) :
		"""
        This command helps you get the bot set up on your server. You have a few options to choose from:
        'dashboard' will give you a link to our web dashboard for an easy, graphical setup experience.
        'manual' will guide you step-by-step through the setup process using Discord commands, starting with the verification mode (Website or Basic).
        'auto' will automatically create the necessary roles and channels to get the bot running quickly, and sets the verification mode to Website.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        - The bot needs `Send Messages`, `Embed Links`, and `View Channel` permissions in the channel where you run this command.
        """
		# Setup must never end in "Command failed": anything unexpected is reported to Sentry and the
		# AUDIT channel here, and the user is told how to carry on instead.
		try :
			# Before anything else talks to Discord: the interaction has to be answered within 3 seconds,
			# and a channel message sent first was enough to miss that (AGEVERIFIER-G6).
			await defer_quietly(interaction)
			await self.run_setup(interaction, setup_type.value.lower())
		except Exception as error :
			await self.setup_failed(interaction, error)
		return None

	async def run_setup(self, interaction: discord.Interaction, setup_type: str) :
		if interaction.guild is None :
			return await setup_response(interaction, "Setup can only be run in a server.", ephemeral=True)
		dashboard_url = os.getenv("DASHBOARD_URL")
		if setup_type == 'dashboard' :
			return await setup_response(interaction, f"You can access the dashboard here: {dashboard_url}", ephemeral=True)
		if check_missing_channel_permissions(interaction.channel, ['send_messages', 'embed_links', 'view_channel']) :
			return await setup_response(interaction,
			                            "I do not have permission to send messages or embed links in this channel. "
			                            f"Please fix this and try again, or set the bot up on the dashboard: {dashboard_url}",
			                            ephemeral=True)
		try :
			await send_message(interaction.channel,
			                   "For more information about setting up the bot, visit our [Documentation](<https://wolfricoz.github.io/ageverifier/commands/Config.html>)")
		except Exception as e :
			# Only a pointer to the docs; setup itself can still go ahead.
			logging.info(f"Could not post the setup docs link in {interaction.guild.id}: {e}")
		logging.info(f"{interaction.guild.name} started {setup_type}")
		status: bool = True
		setup = ConfigSetup()
		match setup_type :
			case 'manual' :
				try :
					await send_message(interaction.channel, f"You can access the dashboard here for easier setup! {dashboard_url}")
				except Exception as e :
					logging.info(f"Could not post the dashboard link in {interaction.guild.id}: {e}")
				status = await setup.manual(self.bot, interaction, self.channelchoices, self.rolechoices,
				                            self.messagechoices)
			case 'auto' :
				status = await setup.auto(interaction, self.channelchoices, self.rolechoices, self.messagechoices)

		if not status :
			# Cancelled or timed out; the setup flow has already told the user.
			return None
		done = setup.done_message(interaction.guild, setup_type)
		await setup_response(interaction, done, ephemeral=True)
		await setup.check_channel_permissions(interaction.guild)
		return None

	async def setup_failed(self, interaction: discord.Interaction, error: Exception) :
		"""Tells the user setup stopped and how to carry on, and reports real bugs. Never raises."""
		try :
			dashboard_url = os.getenv("DASHBOARD_URL")
			if isinstance(error, (discord.Forbidden, NoPermissionException)) :
				# A server permission problem, not a bot bug: no Sentry, just tell staff what to fix.
				logging.info(f"Setup stopped on missing permissions in {interaction.guild_id}: {error}")
				text = ("Setup stopped because I'm missing a permission I need (for example to post in this channel, "
				        "or to create channels and roles). Everything you set so far is saved. "
				        f"Fix my permissions and run `/config setup` again, or finish on the dashboard: {dashboard_url}")
				return await setup_response(interaction, text, ephemeral=True)
			event_id = self.report_setup_error(interaction, error)
			text = ("Setup ran into a problem and stopped. Everything you set so far is saved, and the developer has been notified. "
			        f"Run `/config setup` again to carry on, or finish on the dashboard: {dashboard_url}")
			if event_id :
				text += f"\n-# ref: `{event_id}`"
			await setup_response(interaction, text, ephemeral=True)
		except Exception as e :
			logging.error(f"Could not report a setup failure in {interaction.guild_id}: {e}", exc_info=True)
		return None

	def report_setup_error(self, interaction: discord.Interaction, error: Exception) -> str | None :
		"""Reports through the error handler's own Sentry and AUDIT channel route, so a caught setup
		error shows up exactly like an uncaught one. Returns the Sentry event id."""
		logs = self.bot.get_cog("Logging")
		guild = interaction.guild
		if logs is None :
			logging.error(f"Setup failed in {interaction.guild_id}: {error}", exc_info=error)
			return None
		arguments = logs._format_options(interaction)
		event_id = logs._capture(error, guild=guild, user=interaction.user, command_name="setup", arguments=arguments)
		guild_label = f"{guild.name} {guild.id}" if guild else f"DM {interaction.user.id}"
		tb = "".join(traceback.format_exception(error))
		logging.warning(f"\n{guild_label} setup with arguments {arguments}: {tb}")
		Queue().add(logs._notify_audit(f"{guild_label}: {interaction.user}: setup with arguments {arguments} (handled)",
		                             event_id, tb), 0)
		return event_id

	@app_commands.command(description="Triggers a check to ensure the bot has all the necessary permissions.")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def permissioncheck(self, interaction: discord.Interaction) :
		"""
        This command triggers a check to ensure the bot has all the necessary permissions in the channels you've configured for it.
        It's a great way to diagnose problems if the bot isn't behaving as expected. Any issues found will be reported, usually in your log channel.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		await send_response(interaction, f"Starting to check permissions for all the channels!", ephemeral=True)
		await ConfigSetup().check_channel_permissions(interaction.guild)

	@app_commands.command(description="Lets you customize the various messages the bot sends.")
	@app_commands.choices(key=[Choice(name=x, value=x) for x, _ in messagechoices.items()])
	@app_commands.choices(action=[Choice(name=x, value=x) for x in ['set', 'Remove']])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def messages(self, interaction: discord.Interaction, key: Choice[str], action: Choice[str]) :
		"""
        Lets you customize the various messages the bot sends. You can either set a new custom message or remove an existing one to revert it back to the default.
        When you choose to 'set' a message, a pop-up will appear for you to enter your new text.

        Some of these are premium only, such as `verification_button_label`, which changes the text on the verification button itself.

        Every message can use these placeholders: `{user}` (the member's mention), `{user_name}`, `{user_id}`, `{server}`, `{member_count}`, `{lobby}` and `{min_age}`. `id_note_code` also takes `{server_word}` (the first word of the server name) and `{year}`. Messages can be up to 1500 characters.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		match action.value.lower() :
			case 'set' :
				# Only setting is gated: a server whose premium lapsed can still clear a value
				# it set earlier, even though the bot already falls back to the default for it.
				if key.value == "verification_button_label" and not AccessControl().is_premium(interaction.guild.id) :
					return await send_response(interaction,
					                           f"`{key.value}` is a premium setting. Without premium the default is used instead. "
					                           f"You can find out more about premium here: {os.getenv('DASHBOARD_URL')}",
					                           ephemeral=True)
				# Button labels and the note code have a much lower ceiling than a normal message; the modal
				# is capped so an over-long value can never reach Discord in the first place.
				max_length = MESSAGE_LENGTH_LIMITS.get(key.value, MAX_MESSAGE_LENGTH)
				placeholder = None
				if key.value != "verification_button_label" :
					names = list(MESSAGE_PLACEHOLDERS) + (list(ID_NOTE_PLACEHOLDERS) if key.value == "id_note_code" else [])
					placeholder = "You can use " + " ".join("{" + name + "}" for name in names)
				# noinspection PyUnresolvedReferences
				await interaction.response.send_modal(ConfigInputUnique(key=key.value, max_length=max_length,
				                                                        placeholder=placeholder))

			case 'remove' :
				await interaction.response.defer(ephemeral=True)
				result = ConfigTransactions().config_unique_remove(guild_id=interaction.guild.id, key=key.value)
				if result is False :
					await interaction.followup.send(f"{key.value} was not in database")
					return
				Queue().add(
					ConfigUtils.log_change(interaction.guild, {key : None}, user_name=interaction.user.mention,
					                       ))
				await interaction.followup.send(f"{key.value} has been removed from the database", ephemeral=True)
			case _ :
				raise NotImplementedError

	@app_commands.command(description="Choose whether a message is posted in its channel, sent to the member's DMs, or both.")
	@app_commands.choices(message=[Choice(name=x, value=x) for x in MESSAGE_DESTINATION_KEYS],
	                      destination=[Choice(name="Channel", value=MessageDestination.CHANNEL),
	                                   Choice(name="DMs", value=MessageDestination.DM),
	                                   Choice(name="Both", value=MessageDestination.BOTH)])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def message_destination(self, interaction: discord.Interaction, message: Choice[str],
	                              destination: Choice[str]) :
		"""
        Choose whether the join, verification completed or leave message is posted in its channel (the default), sent to the member's DMs, or both.
        - `server_join_message`: the DM links to your lobby, because the verify button doesn't work in DMs. With DMs only, post a verify button in the lobby with `/lobby button`; members with closed DMs get the message in the lobby as usual.
        - `verification_completed_message`: members with closed DMs don't get the DM.
        - `server_leave_message`: the member who left gets the DM if they still share a server with Ageverifier. Your leave log keeps recording leaves.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		key = destination_key(message.value)
		if destination.value == MessageDestination.CHANNEL :
			# CHANNEL is the default, so the row is removed instead of stored.
			ConfigTransactions().config_unique_remove(guild_id=interaction.guild.id, key=key)
		else :
			ConfigTransactions().config_unique_add(guildid=interaction.guild.id, key=key, value=destination.value,
			                                       overwrite=True)
		Queue().add(ConfigUtils.log_change(interaction.guild, {key : destination.value},
		                                   user_name=interaction.user.mention))
		where = {MessageDestination.CHANNEL : "its channel", MessageDestination.DM : "the member's DMs",
		         MessageDestination.BOTH : "its channel and the member's DMs"}[MessageDestination(destination.value)]
		reply = f"`{message.value}` will now be sent to {where}."
		if message.value == "server_join_message" and destination.value == MessageDestination.DM :
			reply += ("\n\nThe verify button only works in your server, so make sure your lobby has one: run `/lobby button` "
			          "in the lobby channel. Lobby clean-up looks for the join messages in the lobby, so it won't find members "
			          "who only got theirs by DM.")
		return await send_response(interaction, reply, ephemeral=True)

	@app_commands.command(description="Allows you to enable or disable various features of the bot.")
	@app_commands.choices(action=[Choice(name=x, value=x) for x in ["enabled", "disabled"]],
	                      key=[Choice(name=x, value=x) for x in available_toggles])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def toggles(self, interaction: discord.Interaction, key: Choice[str], action: Choice[str]) :
		"""
        This command allows you to enable or disable various features of the bot.
        You can turn things on or off to best suit your server's needs.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		match action.value.upper() :
			case "ENABLED" :
				ConfigTransactions().toggle(interaction.guild.id, key.value, action.value.upper())

			case "DISABLED" :
				ConfigTransactions().toggle(interaction.guild.id, key.value, action.value.upper())
				if key.value == "send_join_message" :
					return send_response(interaction,
					                     f"The lobby welcome message has been disabled. Users will no longer receive a welcome message or the verification button in the lobby channel. To allow users to verify, please use the /lobby command in the channel.",
					                     ephemeral=True)
		Queue().add(
			ConfigUtils.log_change(interaction.guild, {key.value : action.value.upper()}, user_name=interaction.user.mention,
			                       ))
		return await send_response(interaction, f"{key.value} has been set to {action.value}", ephemeral=True)

	@app_commands.command(description="Customize the buttons that appear on the verification approval message.")
	@app_commands.choices(action=[Choice(name=x, value=x) for x in ["enabled", "disabled"]],
	                      key=[Choice(name=x, value=x) for x in lobby_approval_toggles])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def approval_toggles(self, interaction: discord.Interaction, key: Choice[str], action: Choice[str]) :
		"""
        Use this command to customize the buttons that appear on the verification approval message in your log channel.
        This allows you to enable or disable specific actions your moderators can take, like banning or noting a user's ID.

        I highly recommend using the website, as it provides a more user-friendly interface for configuring these settings. You can see the changes in real-time and understand the impact of each toggle better.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		match action.value.upper() :
			case "ENABLED" :
				ConfigTransactions().toggle(interaction.guild.id, key.value, action.value.upper())
			case "DISABLED" :
				ConfigTransactions().toggle(interaction.guild.id, key.value, action.value.upper())
		Queue().add(
			ConfigUtils.log_change(interaction.guild, {key.value : action.value.upper()}, user_name=interaction.user.mention,
			                       ))
		return await send_response(interaction, f"{key.value} has been set to {action.value}", ephemeral=True)

	@app_commands.command(description="Assigning specific channels for the bot's functions.")
	@app_commands.choices(key=[Choice(name=f"{x} channel", value=x) for x, _ in channelchoices.items()])
	@app_commands.choices(action=[Choice(name=x, value=x) for x in ["set", "remove"]])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def channels(self, interaction: discord.Interaction, key: Choice[str], action: Choice[str],
	                   value: discord.TextChannel | discord.Thread = None) :
		"""
        This command is for assigning specific channels for the bot's functions, like a channel for logging or a lobby for new members.
        You can either 'set' a new channel or 'remove' an existing assignment. Threads work too.


        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		await interaction.response.defer(ephemeral=True)
		if value is not None :
			value = value.id
		elif action.value.lower() == 'set' :
			# Setting without a channel used to store the text "None".
			return await interaction.followup.send(f"Pick the channel to use as **{config_title(key.value)}** in the `value` option.")
		match action.value.lower() :
			case 'set' :
				ConfigTransactions().config_unique_add(guildid=interaction.guild.id, key=key.value, value=value,
				                                       overwrite=True)
				Queue().add(ConfigUtils.log_change(interaction.guild, {key.value : value}, user_name=interaction.user.mention))
				await interaction.followup.send(f"**{config_title(key.value)}** (`{key.value}`) is now set to <#{value}>.")
			case 'remove' :
				result = ConfigTransactions().config_unique_remove(guild_id=interaction.guild.id, key=key.value)
				if result is False :
					await interaction.followup.send(f"**{config_title(key.value)}** (`{key.value}`) was not set.")
					return
				Queue().add(ConfigUtils.log_change(interaction.guild, {key.value : None}, user_name=interaction.user.mention))
				await interaction.followup.send(f"**{config_title(key.value)}** (`{key.value}`) has been removed.")
			case _ :
				raise NotImplementedError

	@app_commands.command(description="Manage which roles the bot interacts with.")
	@app_commands.choices(key=[Choice(name=f"{ke} role", value=ke) for ke, val in rolechoices.items()])
	@app_commands.choices(action=[Choice(name=x, value=x) for x in ["add", 'remove']])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def roles(self, interaction: discord.Interaction, key: Choice[str], action: Choice[str], value: discord.Role,
	                minimum_age: int = 18, maximum_age: int = 200) :
		"""
        Use this command to manage which roles the bot interacts with. You can configure roles to be assigned upon verification,
        including setting minimum and maximum age requirements for specific roles.


        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		await interaction.response.defer(ephemeral=True)
		value = value.id
		# The choice values are the lowercase rolechoices keys, while config keys are stored
		# uppercase; comparing key.value directly never matched, so age roles lost their ages.
		config_key = key.value.upper()
		match action.value.lower() :
			case "add" :
				if config_key == "VERIFICATION_ADD_ROLE" and maximum_age and minimum_age :
					AgeRoleTransactions().add(guild_id=interaction.guild.id, role_id=value, role_type=config_key,
					                          minimum_age=minimum_age, maximum_age=maximum_age)
					Queue().add(ConfigUtils.log_change(interaction.guild, {
						key.value : f"role id: {value} minimum_age: {minimum_age} maximum age: {maximum_age}"},
					                                   user_name=interaction.user.mention))

					await interaction.followup.send(f"{key.name}: <@&{value}> has been added to the database")
					return
				Queue().add(ConfigUtils.log_change(interaction.guild, {
					key.value : f"role id: {value} minimum_age: {minimum_age} maximum age: {maximum_age}"},
				                                   user_name=interaction.user.mention))
				result = ConfigTransactions().config_key_add(guildid=interaction.guild.id, key=key.value.upper(),
				                                             value=value, overwrite=False)
				if result is False :
					await interaction.followup.send(f"{key.name}: <@&{value}> already exists")
					return
				await interaction.followup.send(f"{key.name}: <@&{value}> has been added to the database")
			case 'remove' :
				if config_key == "VERIFICATION_ADD_ROLE" :
					if not AgeRoleTransactions().permanentdelete(interaction.guild_id, value) :
						await interaction.followup.send(f"{key.name}: <@&{value}> could not be found in database")
						return
					Queue().add(ConfigUtils.log_change(interaction.guild, {key.value : f"role id: {value} removed"},
					                                   user_name=interaction.user.mention))
					await interaction.followup.send(f"{key.name}: <@&{value}> has been removed from the database")
					return

				result = ConfigTransactions().config_key_remove(guildid=interaction.guild.id, key=key.value.upper(),
				                                                value=value)
				if result is False :
					await interaction.followup.send(f"{key.name}: <@&{value}> could not be found in database")
					return
				Queue().add(ConfigUtils.log_change(interaction.guild, {key.value : f"role id: {value} removed"},
				                                   user_name=interaction.user.mention))
				await interaction.followup.send(f"{key.name}: <@&{value}> has been removed from the database")
			case _ :
				raise NotImplementedError

	@app_commands.command(name="cooldown", description="Set a cooldown for how often a user can attempt verification.")
	@app_commands.checks.has_permissions(manage_guild=True)

	async def cooldown(self, interaction: discord.Interaction, cooldown: int) :
		"""
        Set a cooldown period for how often a user can attempt verification in the lobby.
        This can help prevent spam. The cooldown is set in minutes. You can set it to 0 to disable the cooldown entirely.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		ConfigTransactions().config_unique_add(interaction.guild.id, "cooldown", cooldown, overwrite=True)
		Queue().add(
			ConfigUtils.log_change(interaction.guild, {"cooldown" : cooldown}, user_name=interaction.user.mention,
			                       ))
		await send_response(interaction, f"The cooldown has been set to {cooldown} minutes", ephemeral=True)

	@app_commands.command(name="verification_reminder",
	                      description="💎 Remind members who opened the online verification page but did not finish.")
	@app_commands.checks.has_permissions(manage_guild=True)
	@AccessControl().check_premium()
	async def verification_reminder(self, interaction: discord.Interaction,
	                                minutes: app_commands.Range[int, 0, MAX_VERIFICATION_REMINDER_MINUTES]) :
		"""
        💎 Premium: Sends a DM to members who opened the online verification page but did not finish it within the set number of minutes.
        The DM contains their verification link, so members who got distracted can pick up where they left off. Each link is only reminded once.
        Set it to 0 to turn the reminder off. Only applies when the verification method is Website verification.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		ConfigTransactions().config_unique_add(interaction.guild.id, VERIFICATION_REMINDER_KEY, minutes, overwrite=True)
		Queue().add(
			ConfigUtils.log_change(interaction.guild, {VERIFICATION_REMINDER_KEY : minutes}, user_name=interaction.user.mention,
			                       ))
		if minutes == 0 :
			await send_response(interaction, "The abandoned verification reminder has been turned off.", ephemeral=True)
			return
		await send_response(interaction,
		                    f"Members who open the verification page but don't finish will be reminded after {minutes} minutes.",
		                    ephemeral=True)

	@app_commands.command(name="verification_mode", description="Set the verification mode for the bot.")
	@app_commands.choices(verification_type=
	[
		Choice(name=VERIFICATION_KEY.replace("_", " ").title(), value=VERIFICATION_KEY),
		Choice(name=REVERIFICATION_KEY.replace("_", " ").title(), value=REVERIFICATION_KEY),

	],
		mode=[Choice(name=method.name, value=method.value) for method in VerificationMethods
	])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def verification_mode(self, interaction: discord.Interaction, verification_type: Choice['str'], mode: Choice['str']) -> None:
		"""
			Allows you to change the verification mode for the bot. Options:
			- Basic (dob)
			- ID verification
			- Basic + ID verification
			- Website verification

			You can set the verification mode for the following types:
			- Verification
			- Reverification

			**Permissions:**
			- You'll need the `Manage Server` permission to use this command.
			- premium required for Reverification, and for ID verification and Basic + ID verification

			Reverification always happens inside Discord, so it can't be set to Website verification.

		"""
		is_premium = AccessControl().is_premium(interaction.guild.id)
		if verification_type.value == REVERIFICATION_KEY :
			if not is_premium :
				return await send_response(interaction,
				                           f"Reverification is a premium feature. "
				                           f"You can find out more about premium here: {os.getenv('DASHBOARD_URL')}",
				                           ephemeral=True)
			# The dashboard has no reverify flow; TOSButton would silently fall back to basic anyway.
			if mode.value == VerificationMethods.WEBSITE :
				return await send_response(interaction,
				                           "Reverification always happens inside Discord, so it can't use Website verification. "
				                           "Please pick Basic, ID verification or Basic + ID verification.",
				                           ephemeral=True)
		if mode.value in PREMIUM_VERIFICATION_METHODS and not is_premium :
			return await send_response(interaction,
			                           f"ID verification and Basic + ID verification are premium features. Basic and Website verification are free. "
			                           f"You can find out more about premium here: {os.getenv('DASHBOARD_URL')}",
			                           ephemeral=True)
		ConfigTransactions().config_unique_add(interaction.guild.id, verification_type.value, mode.value, overwrite=True)
		Queue().add(
			ConfigUtils.log_change(interaction.guild, { verification_type.value: mode.value}, user_name=interaction.user.mention,
			                       ))
		await send_response(interaction, f"The verification mode has been set to {mode.value}", ephemeral=True)



	@app_commands.command(name="denial_reasons", description="Manage the reasons staff can pick when denying a verification.")
	@app_commands.choices(action=[Choice(name=x, value=x) for x in ["list", "add", "edit", "remove", "reset"]])
	@app_commands.checks.has_permissions(manage_guild=True)
	async def denial_reasons(self, interaction: discord.Interaction, action: Choice[str], reason: int = None) :
		"""
        Manage the reasons staff can pick after pressing **Deny** on an approval message. The member is sent the reason's message by DM, so it should explain what went wrong and what they can do next.
        Servers start with a few default reasons. `list` shows them, `add` and `edit` open a pop-up for the reason and its message, `remove` deletes one and `reset` puts the defaults back.
        Use `{user}` and `{server}` in a message for the member's mention and the server name. Up to 24 reasons; staff can always write a one-off custom reason as well.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		transactions = DenialReasonTransactions()
		reasons = transactions.get_for_guild(interaction.guild.id)
		selected = None
		if action.value in ("edit", "remove") :
			selected = transactions.get(interaction.guild.id, reason) if reason is not None else None
			if selected is None :
				return await send_response(interaction, f"Pick the reason to {action.value} with the `reason` option.",
				                           ephemeral=True)

		match action.value :
			case "list" :
				embed = discord.Embed(title="Denial reasons",
				                      description="Staff pick one of these after pressing **Deny** on an approval message.")
				# 24 full messages would pass Discord's 6000 character embed limit, so long ones are shortened.
				room = (EMBED_TOTAL_LIMIT - len(embed.title) - len(embed.description)
				        - sum(len(entry.label) for entry in reasons)) // max(len(reasons), 1)
				room = min(room, EMBED_FIELD_LIMIT)
				for entry in reasons :
					value = entry.message if len(entry.message) <= room else entry.message[:room - 1] + "…"
					embed.add_field(name=entry.label, value=value, inline=False)
				await send_response(interaction, " ", embed=embed, ephemeral=True)
			case "add" :
				if len(reasons) >= MAX_DENIAL_REASONS :
					return await send_response(interaction,
					                           f"A server can have up to {MAX_DENIAL_REASONS} denial reasons, remove one first.",
					                           ephemeral=True)
				# noinspection PyUnresolvedReferences
				await interaction.response.send_modal(DenialReasonModal())
			case "edit" :
				# noinspection PyUnresolvedReferences
				await interaction.response.send_modal(DenialReasonModal(selected))
			case "remove" :
				# Without a reason the deny flow would only offer a custom one; reset is the way back to the defaults.
				if len(reasons) <= 1 :
					return await send_response(interaction,
					                           "This is the last denial reason. Add another first, or use `reset` to restore the defaults.",
					                           ephemeral=True)
				transactions.remove(interaction.guild.id, selected.id)
				Queue().add(ConfigUtils.log_change(interaction.guild, {"denial reason removed" : selected.label},
				                                   user_name=interaction.user.mention))
				await send_response(interaction, f"Denial reason **{selected.label}** removed.", ephemeral=True)
			case "reset" :
				if not await Confirm().send_confirm(interaction, "This replaces all of your denial reasons with the defaults. Continue?") :
					return
				defaults = transactions.reset(interaction.guild.id)
				Queue().add(ConfigUtils.log_change(interaction.guild, {"denial reasons" : "reset to the defaults"},
				                                   user_name=interaction.user.mention))
				# The confirm prompt answered the interaction already.
				await interaction.followup.send(f"Denial reasons reset to the {len(defaults)} defaults.", ephemeral=True)
			case _ :
				raise NotImplementedError

	# Leading underscore keeps the docs generator from listing it as a command.
	@denial_reasons.autocomplete("reason")
	async def _denial_reasons_autocomplete(self, interaction: discord.Interaction, current: str) -> list[Choice[int]] :
		reasons = DenialReasonTransactions().get_for_guild(interaction.guild.id)
		return [Choice(name=entry.label[:100], value=entry.id) for entry in reasons
		        if current.lower() in entry.label.lower()][:25]

	@app_commands.command(description="Provides a complete overview of the bot's current configuration for your server.")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def view(self, interaction: discord.Interaction, guild: str = None) :
		"""
        This command provides a complete overview of the bot's current configuration for your server.
        It's a handy way to see all your settings at a glance. The configuration will be sent as a text file.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        - Only the bot developer can view the configuration of other guilds.
        """
		if guild and interaction.user.id != int(os.getenv('DEVELOPER')) :
			return await send_response(interaction, "You do not have permission to view other guilds' configs.",
			                           ephemeral=True)
		roles: list = [x for x in rolechoices.values()]
		other = ["FORUM", "SEARCH"]
		optionsall = list(messagechoices) + list(channelchoices) + list(available_toggles) + list(
			rolechoices)
		await interaction.response.defer()
		# utf-8: Windows' default codepage can't write emoji in configured messages (e.g. the default 👋 leave message).
		with open('config.txt', 'w', encoding='utf-8') as file :
			file.write(f"Config for {interaction.guild.name}: \n\n")
			for item in optionsall :
				info = ConfigData().get_key_or_none(interaction.guild.id if guild is None else int(guild), item)
				file.write(f"{item}: {info}\n")
		await interaction.followup.send(f"Config for {interaction.guild.name if guild is None else guild}",
		                                file=discord.File(file.name))
		os.remove(file.name)
		return None

	@commands.command()
	@commands.is_owner()
	async def cache(self, ctx: commands.Context) :
		"""
        Developer-only maintenance command. It caches a channel's message history for
        internal, one-time migration purposes (a legacy RMR utility) and is not intended
        for, or usable by, regular server administrators. It is hidden from the public
        command documentation.

        **Permissions:**
        - This command can only be used by the bot's owner.
        """
		if ctx.author.id != 188647277181665280 :
			return await ctx.send("This is a DEV command; you do not have permission to use it.")
		count = 0
		historydict = {}
		channel = self.bot.get_channel(454425835064262657)
		await ctx.send('creating cache...')
		time = datetime.datetime.now()
		async for h in channel.history(limit=None, oldest_first=True, before=time) :
			await asyncio.sleep(0.001)
			historydict[h.id] = {}
			historydict[h.id]["author"] = h.author.id
			historydict[h.id]["created"] = h.created_at.strftime('%m/%d/%Y')
			historydict[h.id]["content"] = h.content
			count += 1
		else :
			await ctx.send(f'Cached {count} message(s).')
			print(historydict)
		try :
			os.mkdir('config')
		except :
			pass
		with open('config/history.json', 'w') as f :
			json.dump(historydict, f, indent=4)
			return None


async def setup(bot: commands.Bot) :
	"""Adds the cog to the bot"""
	await bot.add_cog(Config(bot))
