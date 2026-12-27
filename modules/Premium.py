from discord import Interaction, app_commands
from discord.ext import commands

from classes import premium
from classes.access import AccessControl
from databases.transactions.PremiumOfferTransactions import OfferEvent


class Premium(commands.Cog) :
	"""See whether your server has premium, and what premium adds."""

	def __init__(self, bot: commands.Bot) :
		self.bot = bot

	@app_commands.command(name="premium", description="See this server's premium status and what premium adds.")
	@app_commands.guild_only()
	@app_commands.checks.has_permissions(manage_guild=True)
	async def premium(self, interaction: Interaction) :
		"""
        Shows whether this server has premium. Without premium you see what it adds, with a link to the plans and the free trial.
        With premium you see when the current period ends, and which premium features you haven't turned on yet.

        **Permissions:**
        - You'll need the `Manage Server` permission to use this command.
        """
		await premium.show_overview(interaction)
		if not AccessControl().is_premium(interaction.guild.id) :
			premium.record(interaction.guild.id, premium.COMMAND_SOURCE, OfferEvent.SHOWN)


async def setup(bot: commands.Bot) :
	"""Adds the cog to the bot."""
	await bot.add_cog(Premium(bot))
