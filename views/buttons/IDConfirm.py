import logging

import discord

from classes.idcheck import IdCheck
from classes.idverify import verify
from classes.messagedestination import send_dm
from classes.responses import send_response
from classes.support.queue import Queue
from databases.exceptions.KeyNotFound import KeyNotFound
from databases.transactions.VerificationTransactions import VerificationTransactions


class IDConfirm(discord.ui.View) :
	def __init__(self, dob: str, member: discord.Member, ogmessage: discord.Message, reverify: bool = False) -> None :
		super().__init__(timeout=None)
		self.dateofbirth = dob
		self.member = member
		self.ogmessage = ogmessage
		self.reverify = reverify

	@discord.ui.button(label="Confirm & Proceed", style=discord.ButtonStyle.green, custom_id="confirmID")
	async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) :
		"""This is a button"""

		idcheck = VerificationTransactions().get_id_info(self.member.id)
		if not idcheck :
			await send_response(interaction, f"No ID verification request found for <@{self.member.id}>", ephemeral=True)
			return None
		try :
			if not await verify(self.member, interaction, self.dateofbirth, True, reverify=self.reverify) :
				# Refused, and staff were told why: the ID and the review stay, and the member hears nothing.
				return None
		except KeyNotFound as e :
			logging.info(f"ID confirm for {self.member.id} in {interaction.guild.id} stopped: {e.message}")
			await send_response(interaction, e.message, ephemeral=True)
			return None
		if idcheck.idmessage :
			try :

				await IdCheck.remove_idmessage(self.member, idcheck)

			except (discord.NotFound, discord.Forbidden) as e :
				logging.info(f"Could not delete previous ID message for {self.member.id}: {e}")

		Queue().add(self.ogmessage.delete())
		await send_response(interaction, "User's ID verification entry has been updated.", ephemeral=True)
		await send_dm(
			self.member,
			f"Your ID verification entry has been updated with the date of birth: {self.dateofbirth} and your ID has been removed from our system. Thank you for using AgeVerifier!")
		return None

	@discord.ui.button(label="Cancel Verification", style=discord.ButtonStyle.red, custom_id="declineID")
	async def decline(self, interaction: discord.Interaction, button: discord.ui.Button) :
		"""This is a button"""
		await send_response(interaction, "ID verification process has been cancelled. Thank you for double checking.",
		                    ephemeral=True)
		return None

	async def disable_buttons(self, interaction: discord.Interaction) :
		for item in self.children :
			item.disabled = True
		try :
			await interaction.message.edit(view=self)
		except Exception :
			pass
