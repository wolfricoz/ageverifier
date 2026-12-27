import discord

from classes import premium
from databases.transactions.PremiumOfferTransactions import OfferEvent


class PremiumOfferButton(discord.ui.DynamicItem[discord.ui.Button], template=r"premium:offer:(?P<source>[a-z0-9_]{1,64})") :
	"""Sits under every premium offer; counts the click and shows what premium does for the server."""

	# A link button would open the dashboard directly, but Discord doesn't tell a bot about clicks on those.

	def __init__(self, source: str) :
		super().__init__(discord.ui.Button(label="See premium", emoji="💎", style=discord.ButtonStyle.secondary,
		                                   custom_id=f"premium:offer:{source}"))
		self.source = source

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(match["source"])

	async def callback(self, interaction: discord.Interaction) :
		if interaction.guild is None or not premium.is_staff(interaction.user) :
			return await premium.send_private(interaction, "Only this server's staff can open this.")
		await premium.show_overview(interaction)
		premium.record(interaction.guild.id, self.source, OfferEvent.CLICKED)
		return None
