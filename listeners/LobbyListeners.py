import logging

from discord import Member
from discord.ext.commands import Bot, Cog
from discord_py_utilities.exceptions import NoPermissionException
from discord_py_utilities.messages import send_message

from classes.lobby.JoinRequirements import JoinRequirements
from classes.messagedestination import send_dm, sends_to_channel, sends_to_dm
from classes.permissions_notice import PermissionNotice
from classes.templating import dm_footer, fit, member_context, render, stored_message
from databases.transactions.ConfigData import ConfigData
from resources.data.config_variables import DISCORD_MESSAGE_LIMIT


# A plain Cog: as a GroupCog without commands it registered an empty /lobby-listeners that failed when run.
class LobbyListeners(Cog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@Cog.listener("on_member_join")
	async def requirements_check(self, member: Member) -> None:
		"""Checks if the user has the minimum requirements to join the server, to improve user quality."""
		logging.info("LobbyListeners: Checking on join")

		checker = JoinRequirements(self.bot, member)
		await checker.evaluate()


	@Cog.listener("on_member_remove")
	async def on_member_remove(self, member: Member) -> None :
		"""Handles the user leaving the server."""
		enabled = ConfigData().get_toggle(member.guild.id, "SEND_LEAVE_MESSAGE")
		if not enabled :
			return
		template = stored_message(member.guild.id, "server_leave_message")
		# The leave log always records the leave; this opening is the log's own record, not part of the message.
		log_line = f"{member.name} ({member.id}) has left!"
		if sends_to_channel(member.guild.id, "server_leave_message") :
			log_line += f" {render(template, member_context(member, member.guild))}"
		if sends_to_dm(member.guild.id, "server_leave_message") :
			footer = dm_footer(member.guild)
			delivered = await send_dm(member, fit(render(template, member_context(member, member.guild, dm=True)),
			                                      DISCORD_MESSAGE_LIMIT - len(footer)) + footer)
			log_line += " The leave message was sent to them by DM." if delivered else " They couldn't be sent the leave message by DM."
		log_line = fit(log_line)
		channel = await ConfigData().get_channel(member.guild, "leave_log")
		if not channel:
			return
		try :
			await send_message(channel, log_line)
		except NoPermissionException :
			await PermissionNotice.notify(member.guild, channel=channel, purpose="post leave-log messages")





async def setup(bot: Bot) :
	await bot.add_cog(
		LobbyListeners(bot),
	)
