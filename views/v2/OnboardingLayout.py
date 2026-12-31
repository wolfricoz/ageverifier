import discord

from classes.responses import send_response
from classes.whitelist import check_whitelist
from views.v2.links import link_buttons

WELCOME = """## Thank you for inviting AgeVerifier! Let's get you started.

To get started with AgeVerifier there are a few ways to setup the bot:
1. Automatic Setup, this will setup the bot with the default settings, and create the required channels and roles for you. (Recommended for most servers)
2. Manual Setup (on discord), this will take you through the settings step by step, the same as `/config setup`.
3. Dashboard Setup, this will allow you to configure the bot using the web dashboard. (recommended for easier manual setup)

Below you'll see a button for each setup method, they will start the respective setup process for you.
"""
NOT_WHITELISTED = ("\n-# Note: This server is not yet whitelisted. To protect user privacy, the bot will display ages only "
                   "and hide specific birth dates. Premium servers may apply for whitelisting to unlock full details.\n")


class OnboardingLayout(discord.ui.LayoutView) :
	"""This is the 2.0 embed layout for onboarding messages."""

	container = discord.ui.Container(accent_colour=discord.Colour.purple())
	actions = discord.ui.ActionRow()
	links = discord.ui.ActionRow()

	def __init__(self, guild_id: int = None) :
		"""guild_id is the server being welcomed. main.py leaves it out: that one only routes the button clicks."""
		super().__init__(timeout=None)
		whitelisted = guild_id is not None and check_whitelist(guild_id)
		self.container.add_item(discord.ui.TextDisplay(WELCOME if whitelisted else WELCOME + NOT_WHITELISTED))
		self.container.add_item(discord.ui.Separator(visible=True))
		for button in link_buttons() :
			self.links.add_item(button)

	@actions.button(label="Automatic Setup", style=discord.ButtonStyle.primary, custom_id="onboarding_automatic_setup")
	async def onboarding_automatic_setup(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await self.start_setup(interaction, "auto")

	@actions.button(label="Manual Setup", style=discord.ButtonStyle.primary, custom_id="onboarding_manual_setup")
	async def onboarding_manual_setup(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await self.start_setup(interaction, "manual")

	async def start_setup(self, interaction: discord.Interaction, setup_type: str) :
		"""The same setup as the command, so its error handling, summary and permission check apply here too."""
		if not await self._can_run_setup(interaction) :
			return
		config = interaction.client.get_cog("config")
		if config is None :
			# Still starting up, or the cog failed to load.
			await send_response(interaction, "Setup isn't available right now. Please try `/config setup` in a minute.",
			                    ephemeral=True)
			return
		await config.start_setup(interaction, setup_type)

	@staticmethod
	async def _can_run_setup(interaction: discord.Interaction) -> bool :
		# The welcome falls back to the owner's DMs when no server channel is usable. There
		# is no guild (or guild_permissions) there, so setup has to happen in the server.
		if interaction.guild is None :
			await send_response(interaction,
			                    "Setup has to run inside your server. Use `/config setup` in any channel I can see there.",
			                    ephemeral=True)
			return False
		if not interaction.user.guild_permissions.manage_guild :
			await send_response(interaction, "You need the **Manage Server** permission to run setup.", ephemeral=True)
			return False
		return True
