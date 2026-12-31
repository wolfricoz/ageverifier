"""Allowing and denying users based on age."""
import asyncio
import logging
import uuid

import discord
from discord_py_utilities.messages import send_message

from classes.alts import format_alts
from classes.banwatch import BanWatch
from classes.denialreasons import send_denial
from classes.encryption import Encryption
from classes.idcheck import IdCheck
from classes.lobbyprocess import LobbyProcess
from classes.membernotes import format_notes
from classes.responses import send_response
from classes.verification.idlistnotice import notify_added_to_id_list
from classes.whitelist import check_whitelist
from databases.enums.joinhistorystatus import JoinHistoryStatus
from databases.enums.loggedmessagetype import LoggedMessageType
from databases.exceptions.PendingRemoval import PendingRemoval
from databases.transactions.ButtonTransactions import LobbyDataTransactions
from databases.transactions.ConfigData import ConfigData
from databases.transactions.DenialReasonTransactions import DenialReasonTransactions
from databases.transactions.HistoryTransactions import JoinHistoryTransactions
from databases.transactions.LoggedMessageTransactions import LoggedMessageTransactions
from databases.transactions.MemberNoteTransactions import MemberNoteTransactions
from databases.transactions.UserTransactions import UserTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions
from resources.data.config_variables import APPROVAL_NOTES_SHOWN
from views.modals.inputmodal import send_modal
from views.select.denialreasonselect import DenialReasonView


def approval_ping(role_ids) -> str :
	"""The text that pings every APPROVAL_PING_ROLE on a new approval, or "" when none is set.
	The key is a list key, but a raw id (str or int) from an older cache is accepted too."""
	if role_ids is None :
		return ""
	if not isinstance(role_ids, list) :
		role_ids = [role_ids]
	mentions = []
	for role_id in role_ids :
		try :
			mentions.append(f"<@&{int(role_id)}>")
		except (TypeError, ValueError) :
			logging.warning(f"Skipping non-numeric approval ping role {role_id!r}")
	if not mentions :
		return ""
	return f"{' '.join(mentions)} a new verification has been submitted"


class ApprovalButtons(discord.ui.View) :
	def __init__(self, age: int = None, dob: str = None, user: discord.Member = None, reverify=False, alts=None, risk=None) :
		self.age = age
		self.dob = dob
		self.user = user
		self.reverify = reverify
		self.alts = alts
		# classes.verification.risk.RiskScore, only set for online verifications.
		self.risk = risk
		super().__init__(timeout=None)
		logging.debug(f"approval buttons: {self.reverify}")
		button = discord.ui.Button(label='Help', style=discord.ButtonStyle.url,
		                           url='https://wolfricoz.github.io/ageverifier/commands/lobby.html', emoji="❓")
		self.add_item(button)

	async def send_message(self, guild: discord.Guild, user: discord.Member, mod_channel, id_verified=None) :
		# prepare the data
		message = f"\n{user.mention} has given {self.age} and dob matches. You can let them through with the buttons below."
		whitelisted: bool = check_whitelist(guild.id)

		if whitelisted :
			message = f"\n{user.mention} has given {self.age} {self.dob}. You can let them through with the buttons below."
		# Generate the uuid
		footer = f"{uuid.uuid4()}"
		previous_guilds = None

		# loading the config, since some settings are used multiple times we do it here to prevent the same call being made multiple times

		approval_ping_roles = ConfigData().get_key_or_none(guild.id, "approval_ping_role")
		legacy_message: bool = ConfigData().get_toggle(guild.id, "legacy_message", default="DISABLED")
		show_previous_servers: bool = ConfigData().get_toggle(guild.id, "show_previous_servers",
		                                                      default="ENABLED")
		show_bans: bool = ConfigData().get_toggle(guild.id, "bans", default="ENABLED")
		show_joined_at: bool = ConfigData().get_toggle(guild.id, "joined_at", default="ENABLED")
		show_created_at: bool = ConfigData().get_toggle(guild.id, "created_at", default="ENABLED")
		show_user_id: bool = ConfigData().get_toggle(guild.id, "user_id", default="ENABLED")
		picture_large: bool = ConfigData().get_toggle(guild.id, "picture_large", default="DISABLED")
		picture_small: bool = ConfigData().get_toggle(guild.id, "picture_small", default="ENABLED")
		show_inline: bool = ConfigData().get_toggle(guild.id, "show_inline", default="DISABLED")
		show_risk_score: bool = ConfigData().get_toggle(guild.id, "risk_score", default="ENABLED")
		show_staff_notes: bool = ConfigData().get_toggle(guild.id, "staff_notes", default="ENABLED")
		debug: bool = ConfigData().get_toggle(guild.id, "debug", default="DISABLED")

		# fetching previous servers
		if show_previous_servers :
			previous_guilds = "\n".join([guild.get('name', 'Failed to fetch name') for guild in
			                             JoinHistoryTransactions().fetch_previous_verifications(user.id)])
		staff_notes = None
		if show_staff_notes :
			notes = MemberNoteTransactions().get_for_member(guild.id, user.id, limit=APPROVAL_NOTES_SHOWN)
			if notes :
				staff_notes = format_notes(notes, MemberNoteTransactions().count_for_member(guild.id, user.id))
		# filling the fields
		fields = {
			"Risk Score"             : self.risk.format() if self.risk is not None and show_risk_score else None,
			"ID Verified"            : id_verified,
			"Potential Alts"         : format_alts(self.alts),
			"Staff Notes"            : staff_notes,
			"Date of Birth"          : self.dob if whitelisted and legacy_message is False else None,
			"Age"                    : self.age if legacy_message is False else None,
			"BanWatch Bans"          : await BanWatch().fetchBanCount(user.id) if show_bans else None,  # Potentially premium?
			"Joined at"              : user.joined_at.strftime("%m/%d/%Y %I:%M %p") if show_joined_at else None,
			"Created at"             : user.created_at.strftime("%m/%d/%Y") if show_created_at else None,
			"Previous Verifications" : previous_guilds,  # Potentially premium?
			"User ID"                : user.id if show_user_id else None,
			"debug"                  : f"?approve {user.mention} {self.age} {self.dob}" if whitelisted and debug else None
		}

		profile_picture = None
		if user.avatar :
			profile_picture = user.avatar.url

		# Build the embed
		embed = discord.Embed(title=f"Date of Birth and Age submitted by: {user.name}", description=message if str(
			ConfigData().get_key(guild.id, "legacy_message",
			                     "DISABLED")).upper() == "ENABLED" else "You can modify this embed with `/config approval_toggles`",
		                      color=discord.Color.green())

		ping = approval_ping(approval_ping_roles)

		embed.set_footer(text=footer)
		try :
			if picture_large is True and picture_small is False :
				embed.set_image(url=profile_picture)
			if picture_small :
				embed.set_thumbnail(url=profile_picture)
		except :
			pass
		# Add the fields
		for key, value in fields.items() :
			if value is None :
				continue
			embed.add_field(name=key, value=value, inline=show_inline)
		# send the content and create the record
		approval_message = await send_message(mod_channel,
		                                      f"{user.mention} {ping}\n-# All timestamps are (mm/dd/yyyy) ",
		                                      embed=embed,
		                                      view=self)
		# Tracked for GDPR removal: this post carries the age and, on whitelisted guilds, the dob.
		LoggedMessageTransactions().track(approval_message, self.user.id, LoggedMessageType.APPROVAL)
		LobbyDataTransactions().create(footer, self.user.id, self.dob, self.age, reverify=self.reverify)

	@discord.ui.button(label="Approve User", style=discord.ButtonStyle.green, custom_id="allow")
	async def allow(self, interaction: discord.Interaction, button: discord.ui.Button) :
		"""starts approving process"""
		if not interaction.user.guild_permissions.manage_roles :
			return await send_response(interaction, "You must have the \"manage_roles\" permission to execute this action!",
			                           ephemeral=True)

		await self.disable_buttons(interaction, button)
		user, dob, age = await self.load_data(interaction)
		if age is None or dob is None or user is None :
			await send_response(interaction,
			                    'The bot has restarted and the data of this button is missing. Please use the command.',
			                    ephemeral=True)
			return
		await send_response(interaction, "User approval queue'd, please wait for AgeVerifier to process the user.",
		                    ephemeral=True)
		# Share this with the age commands
		try :
			await LobbyProcess.approve_user(interaction.guild, user, dob, age, interaction.user.name)
		except PendingRemoval as e :
			# followup, not send_response: the interaction is answered, and the fallback would post publicly.
			await interaction.followup.send(e.staff_message(user.mention), ephemeral=True)
		except discord.NotFound :
			await send_response(interaction, "User not found, please manually add them to the database.", ephemeral=True)

	@discord.ui.button(label="Deny", style=discord.ButtonStyle.red, custom_id="deny")
	async def deny(self, interaction: discord.Interaction, button: discord.ui.Button) :
		"""Lets staff pick a denial reason; the member is told by DM what went wrong and what to do next."""
		if not interaction.user.guild_permissions.manage_roles :
			return await send_response(interaction, "You must have the \"manage_roles\" permission to execute this action!",
			                           ephemeral=True)
		user, _, _ = await self.load_data(interaction)
		if user is None :
			await send_response(interaction,
			                    'The bot has restarted and the data of this button is missing, or the member can no longer be found.',
			                    ephemeral=True)
			return
		approval_message = interaction.message

		async def on_pick(pick_interaction: discord.Interaction, label: str, message: str) :
			await self.deny_user(pick_interaction, approval_message, user, label, message)

		reasons = DenialReasonTransactions().get_for_guild(interaction.guild.id)
		await send_response(interaction, f"Pick a reason to deny {user.mention}. They are sent the reason's message by DM.",
		                    view=DenialReasonView(reasons, on_pick), ephemeral=True)

	async def deny_user(self, interaction: discord.Interaction, approval_message: discord.Message,
	                    user: discord.User | discord.Member, label: str, message: str) :
		# Answer first: the DM and the message edit can take longer than Discord waits for a response.
		await interaction.response.edit_message(content=f"Denying {user.mention}…", view=None)
		delivered = await send_denial(user, interaction.guild, label, message)
		logging.info(f"[Deny] {interaction.user.id} denied {user.id} in {interaction.guild.id}, DM delivered: {delivered}")

		notified = "notified by DM" if delivered else "not notified, their DMs are closed"
		embed = approval_message.embeds[0] if approval_message.embeds else discord.Embed()
		embed.color = discord.Color.red()
		embed.add_field(name="Denied", value=f"{label}\n-# by {interaction.user.mention}, member {notified}", inline=False)
		try :
			await approval_message.edit(embed=embed, view=self.card_view(disabled=True))
		except discord.NotFound :
			pass
		await interaction.edit_original_response(content=f"{user.mention} was denied with **{label}** and {notified}.")

	@discord.ui.button(label="Flag for ID Check", style=discord.ButtonStyle.red, custom_id="ID")
	async def manual_id(self, interaction: discord.Interaction, button: discord.ui.Button) :
		"""Flags user for manual id."""
		if not interaction.user.guild_permissions.manage_roles :
			return await send_response(interaction, "You must have the \"manage_roles\" permission to execute this action!",
			                           ephemeral=True)
		await self.disable_buttons(interaction, button)
		user, _, _ = await self.load_data(interaction)
		if user is None :
			await send_response(interaction,
			                    'The bot has restarted and the data of this button is missing. Please manually report user to admins',
			                    ephemeral=True)
			return
		reason = await send_modal(interaction, confirmation="The user has been flagged",
		                          title="Why should the user be ID Checked?", max_length=1500)
		if reason is None :
			# Closed without a reason: nobody is flagged. "reactivate buttons" brings the card back.
			return
		await send_response(interaction, 'User flagged for manual ID.', ephemeral=True)
		flag_reason = f"manually flagged by {interaction.user.name} with reason: {reason}"
		if VerificationTransactions().set_idcheck_to_true(user.id, flag_reason, server=interaction.guild.name) :
			await notify_added_to_id_list(user, interaction.guild.name, flag_reason)
		JoinHistoryTransactions().update(user.id, interaction.guild.id, JoinHistoryStatus.IDCHECK)
		await IdCheck.send_id_log(interaction.guild, user, reason, interaction.client)
		await interaction.message.edit(view=self.card_view(disabled=True))

		return

	@discord.ui.button(label="NSFW Profile Warning", style=discord.ButtonStyle.danger, custom_id="NSFW")
	async def nsfw_warning(self, interaction: discord.Interaction, button: discord.ui.Button) :
		"""Flags user for nsfw warning."""
		if not interaction.user.guild_permissions.manage_roles :
			return await send_response(interaction, "You must have the \"manage_roles\" permission to execute this action!",
			                           ephemeral=True)
		await self.disable_buttons(interaction, button)
		user, _, _ = await self.load_data(interaction)
		if user is None :
			await send_response(interaction,
			                    'The bot has restarted and the data of this button is missing. Please manually report user to admins',
			                    ephemeral=True)
			return
		await send_response(interaction, 'User flagged for NSFW Warning.', ephemeral=True)
		warning = f"""**NSFW Warning**\n
Hello, this is the moderation team for {interaction.guild.name}. As Discord TOS prohibits NSFW content anywhere that can be accessed without an age gate, we will have to ask that you inspect your profile and remove any NSFW content. This includes but is not limited to: 
* NSFW profile pictures 
* NSFW display names
* NSFW Biographies
* NSFW status messages
* NSFW Banners
* NSFW Pronouns
* and NSFW game activity. 

Once you've made these changes you may resubmit your age and date of birth. Thank you for your cooperation."""
		await user.send(warning)
		await self.disable_buttons(interaction, button)

		return

	@discord.ui.button(label="User Left (stores DOB)", style=discord.ButtonStyle.primary,
	                   custom_id="store_dob_left")
	async def add_to_db(self, interaction: discord.Interaction, button: discord.ui.Button) :
		"""Adds user to db"""
		if not interaction.user.guild_permissions.manage_roles :
			return await send_response(interaction, "You must have the \"manage_roles\" permission to execute this action!",
			                           ephemeral=True)
		age_log = ConfigData().get_key_int(interaction.guild.id, "age_log")
		await self.disable_buttons(interaction, button)
		user, dob, _ = await self.load_data(interaction)
		if user is None :
			await send_response(interaction,
			                    'The bot has restarted and the data of this button is missing. Please add the user manually.',
			                    ephemeral=True)
			return
		if not dob :
			await send_response(interaction, "This card has no date of birth, so nothing was stored.", ephemeral=True)
			return
		try :
			UserTransactions().refuse_if_pending_removal(user.id)
		except PendingRemoval as e :
			await send_response(interaction, e.staff_message(user.mention), ephemeral=True)
			return
		UserTransactions().update_user_dob(user.id, dob, interaction.guild.name, guild_id=interaction.guild.id)
		await LobbyProcess.age_log(user.id, dob, interaction)
		await interaction.message.add_reaction("✅")
		await send_response(interaction, 'User added to database and this message will be deleted in 3 minutes.',
		                    ephemeral=True)
		await asyncio.sleep(180)
		try :
			await interaction.message.delete()
		except discord.NotFound :
			# Staff (or the lobby clean up) often removed it within the 3 minutes (AGEVERIFIER-12).
			pass
		return

	@discord.ui.button(label="reactivate buttons", custom_id="reactivate_buttons", style=discord.ButtonStyle.secondary)
	async def reactivate_buttons(self, interaction: discord.Interaction, button: discord.ui.button) :
		await interaction.message.edit(view=self.card_view(disabled=False))

	def card_view(self, disabled: bool) -> "ApprovalButtons" :
		"""A new view for one card. This view can be shared by every card, so its own buttons are never changed."""
		view = ApprovalButtons(age=self.age, dob=self.dob, user=self.user, reverify=self.reverify, alts=self.alts,
		                       risk=self.risk)
		for child in view.children :
			child.disabled = disabled and child.custom_id not in ("reactivate_buttons", "store_dob_left")
		return view

	async def disable_buttons(self, interaction, button: discord.ui.Button = None) :
		"""disables buttons"""
		await interaction.message.edit(view=self.card_view(disabled=True))

	async def load_data(self, interaction: discord.Interaction) -> tuple[discord.User | discord.Member | None, str | None, int | None] :
		"""The user, dob and age of the card that was pressed; the user is None when they can't be found.

		Returned, never stored on self: after a restart one view serves every card in every server, so
		another press can come in at any await. Callbacks keep the result in local variables."""
		if len(interaction.message.embeds) < 1 :
			return None, None, None

		embed = interaction.message.embeds[0]
		logging.debug(embed.footer.text)
		data = LobbyDataTransactions().read(embed.footer.text)
		if data is None :
			return None, None, None
		user = interaction.guild.get_member(data.uid)
		if user is None :
			try :
				user = await interaction.client.fetch_user(data.uid)
			except Exception :
				user = None
		return user, Encryption().decrypt(data.dob), data.age
