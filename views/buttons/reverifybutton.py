import logging

import discord

from classes.AgeCalculations import AgeCalculations
from classes.encryption import Encryption
from classes.gdpr import confirm_removal_cancellation
from classes.helpers import fetch_member
from classes.lobbyprocess import LobbyProcess
from classes.lobbytimers import LobbyTimers
from classes.responses import send_response
from classes.verification.setup_check import member_message, missing_verification_settings, notify_staff
from databases.transactions.ConfigData import ConfigData
from databases.transactions.UserTransactions import UserTransactions
from databases.transactions.VerificationTransactions import VerificationTransactions
from views.buttons.approvalbuttons import ApprovalButtons
from views.buttons.tosbutton import TOSButton


class ReVerifyButton(discord.ui.View) :
	def __init__(self) :
		super().__init__(timeout=None)
	custom_id = "Reverification_button_view"

	@discord.ui.button(label="Start ReVerification here!", style=discord.ButtonStyle.green,
	                   custom_id="Reverification_button_start")
	async def verify(self, interaction: discord.Interaction, button: discord.ui.Button) :
		logging.info(f"Reverification button pressed by {interaction.user.name}")

		if cooldown := LobbyTimers().check_cooldown(interaction.guild.id, interaction.user.id) :
			await send_response(interaction,
			                    f"{interaction.user.mention} You are on cooldown for verification. Please wait {discord.utils.format_dt(cooldown, style='R')} before trying again.",
			                    ephemeral=True)
			return

		# Before id_verified_check: that path can approve the user outright, which would clear a
		# pending removal without ever asking them.
		proceed, interaction = await confirm_removal_cancellation(interaction)
		if not proceed :
			return

		idcheck = await self.id_verified_check(interaction, True)
		if idcheck :
			return

		logging.info(f"Preparing TOSButton for {interaction.user.name} with True")

		await send_response(interaction,
		                    f"{interaction.user.mention} To verify using AgeVerifier, you must accept our [Privacy Policy](https://wolfricoz.github.io/ageverifier/privacypolicy.html). By accepting, you consent to your date of birth being stored for verification purposes. Please review the policy and if you accept our privacy policy, please click 'I accept.'",
		                    view=TOSButton(interaction.guild_id, reverify=True), ephemeral=True)

	def get_user_data(self, user_id: int) :
		user = UserTransactions().get_user(user_id)
		dob = Encryption().decrypt(user.date_of_birth)
		age = AgeCalculations.dob_to_age(dob)
		return dob, age

	async def id_verified_check(self, interaction: discord.Interaction, reverify= False) -> bool :
		try :
			# Stop before the modal: a member shouldn't fill it in only to be told the server isn't set up.
			if missing := missing_verification_settings(interaction.guild.id) :
				await notify_staff(interaction.guild, missing)
				await send_response(interaction, member_message(missing), ephemeral=True)
				logging.info(f"{interaction.guild.name} is missing verification settings: {missing}")
				return True
			modlobby = interaction.guild.get_channel_or_thread(
				ConfigData().get_key_int_or_zero(interaction.guild.id, "approval_channel"))
			if modlobby is None :
				await send_response(interaction, "AgeVerifier can't find this server's Approval channel (`approval_channel`). Please let the server staff know.",
				                    ephemeral=True)
				logging.info(f"{interaction.guild.name} has an approval_channel that can't be found.")
				return False
			# User is ID verified, so the user does not need to input their dob and age again.
			userinfo = VerificationTransactions().get_id_info(interaction.user.id)
			if userinfo is None :
				return False
			member = await fetch_member(interaction.guild, interaction.user.id)
			if member is None :
				return False

			if userinfo.idverified :
				logging.info("user is id verified")
				dob, age = self.get_user_data(interaction.user.id)
				# Lazy import: idcheck pulls in the ID buttons.
				from classes.idcheck import IdCheck
				if await IdCheck.stop_below_minimum_age(interaction, dob, age) :
					return True
				message = f'Due to prior ID verification, you do not need to re-enter your date of birth and age. You will be granted access once the staff completes the verification process.'
				LobbyTimers().add_cooldown(interaction.guild.id, interaction.user.id,
				                           ConfigData().get_key_int_or_zero(interaction.guild.id, 'COOLDOWN'))
				automatic_status = ConfigData().get_key_or_none(interaction.guild.id, "automatic_verification")
				if automatic_status and automatic_status == "enabled".upper() or reverify:
					await LobbyProcess.approve_user(interaction.guild, interaction.user, dob, age, "automatic_verification",
					                                reverify=reverify)
					await send_response(interaction,
					                    f'Thank you for submitting your age and dob! You will be let through immediately!',
					                    ephemeral=True)
					return True
				mod_lobby = ConfigData().get_key_int(interaction.guild.id, "approval_channel")
				mod_channel = interaction.guild.get_channel_or_thread(mod_lobby)

				# Ensure we are working with a Member object, this reduces issues with guild-specific actions
				approval_buttons = ApprovalButtons(age=age, dob=dob, user=member)
				await send_response(interaction, message,
				                    ephemeral=True)
				await approval_buttons.send_message(interaction.guild, interaction.user , mod_channel, id_verified=True, )

				return True
			return False
		except Exception as e :
			logging.error(e, exc_info=True)
			return False
