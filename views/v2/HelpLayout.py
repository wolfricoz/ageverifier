"""The help message: a text, link buttons and a menu with every command.

The menu keeps nothing in memory. The page is in the custom ids and the text is read back from the message, so it also
works after a restart and for several people at once. main.py registers HelpSelect and HelpPageButton.
"""
import json
import logging
import os

import discord

from project.data import CACHE
from views.v2.links import link_buttons

COMMANDS_PER_PAGE = 25  # The most options a Discord menu can have.

GUIDE = (
	"## AgeVerifier Configuration Guide\n\n"
	"Welcome to AgeVerifier! This guide will walk you through setting up the bot on your server. "
	"For the easiest experience, we recommend using our dashboard\n\n"
	"### Quick Start: Automatic Setup\n"
	"The fastest way to get started is with the automatic setup command. This will create the necessary channels and roles for you.\n"
	"```\n"
	"/config setup type:auto\n"
	"```\n"
	"After running this, you will have a basic working configuration.\n\n"
	"### Manual Configuration\n"
	"If you prefer to use your existing channels and roles, you can configure the bot manually. Here are the essential steps:\n\n"
	"**1. Set Up Channels**\n"
	"You need to tell the bot which channels to use for its functions. Verification needs these four: the `server_join_channel` (where new users land), the `approval_channel` (where staff approve them), the `age_log` (where verified ages are logged) and the `verification_failure_log` (for failed verifications). Hide the last three from members.\n"
	"```\n"
	"/config channels key:server_join_channel action:set value:<#your-lobby-channel>\n"
	"/config channels key:approval_channel action:set value:<#your-staff-channel>\n"
	"/config channels key:age_log action:set value:<#your-log-channel>\n"
	"/config channels key:verification_failure_log action:set value:<#your-id-check-channel>\n"
	"```\n\n"
	"**2. Set Up Roles**\n"
	"Next, define the roles for verified and unverified users. The `server_join_role` is given to new members, and the `verification_add_role` is given after they successfully verify.\n"
	"```\n"
	"/config roles key:server_join_role action:add value:<@your-unverified-role>\n"
	"/config roles key:verification_add_role action:add value:<@your-verified-role>\n"
	"```\n"
	"You can also add roles that are assigned based on age:\n"
	"```\n"
	"/config roles key:verification_add_role action:add value:<@your-age-specific-role> minimum_age:18 maximum_age:25\n"
	"```\n\n"
	"**3. Check Permissions**\n"
	"After setting up channels and roles, run the permission check to ensure the bot can operate correctly.\n"
	"```\n"
	"/config permissioncheck\n"
	"```\n"
	"The bot will report any missing permissions in your approval channel.\n\n"
	"### Customization (Optional)\n"
	"You can further customize the bot to fit your server's needs:\n\n"
	"*   **Custom Messages**: Change the text of the messages the bot sends.\n"
	"    `/config messages key:<message_key> action:set`\n\n"
	"*   **Toggles**: Enable or disable features like the welcome message in the lobby.\n"
	"    `/config toggles key:send_join_message action:disabled`\n\n"
	"*   **Verification Cooldown**: Set a time limit between verification attempts for a user.\n"
	"    `/config cooldown cooldown:5` (sets a 5-minute cooldown)\n\n"
	"### View Your Configuration\n"
	"To see all your current settings at a glance, use the `view` command. It will send the configuration as a text file.\n"
	"```\n"
	"/config view\n"
	"```\n\n"
	"For more detailed information on every command and feature, click the documentation button!"
)


def command_docs() -> dict[str, str] :
	"""Every command with its documentation, as docsGenerator.py stored them."""
	try :
		with open(CACHE, "r", encoding="utf-8") as cachefile :
			docs = json.load(cachefile)
	except (FileNotFoundError, json.JSONDecodeError) as e :
		logging.error(f"The command documentation can't be read: {e}")
		return {"No Commands Found" : "The command documentation cache is missing or corrupted."}
	# The few old text commands are stored by their bare name; show them as they are typed.
	return {name if name.startswith("/") else f"{os.getenv('PREFIX') or ''}{name}" : text for name, text in docs.items()}


def page_count(docs: dict[str, str]) -> int :
	return max(1, -(-len(docs) // COMMANDS_PER_PAGE))


class HelpSelect(discord.ui.DynamicItem[discord.ui.Select], template=r"help:select:(?P<page>\d+)") :
	"""Shows the documentation of the chosen command."""

	def __init__(self, docs: dict[str, str], page: int) :
		names = list(docs)[page * COMMANDS_PER_PAGE :(page + 1) * COMMANDS_PER_PAGE]
		super().__init__(discord.ui.Select(
			placeholder="Select the command you want to know more about!", custom_id=f"help:select:{page}",
			options=[discord.SelectOption(label=name, description=docs[name][:100]) for name in names]))
		self.page = page

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Select, match) :
		docs = command_docs()
		return cls(docs, min(int(match["page"]), page_count(docs) - 1))

	async def callback(self, interaction: discord.Interaction) :
		name = interaction.data["values"][0]
		text = command_docs().get(name, "Documentation not found for this command.")
		await interaction.response.edit_message(view=HelpLayout(f"## {name}\n\n{text}", self.page))


class HelpPageButton(discord.ui.DynamicItem[discord.ui.Button], template=r"help:(?P<way>previous|next):(?P<page>\d+)") :
	"""Goes to the previous or next page of the command menu."""

	def __init__(self, way: str, page: int, disabled: bool = False) :
		super().__init__(discord.ui.Button(label="◀ Previous" if way == "previous" else "Next ▶", disabled=disabled,
		                                   style=discord.ButtonStyle.primary, custom_id=f"help:{way}:{page}"))
		self.target = page - 1 if way == "previous" else page + 1

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(match["way"], int(match["page"]))

	async def callback(self, interaction: discord.Interaction) :
		shown = discord.ui.LayoutView.from_message(interaction.message)
		text = next((item.content for item in shown.walk_children() if isinstance(item, discord.ui.TextDisplay)), None)
		await interaction.response.edit_message(view=HelpLayout(text, self.target))


class HelpLayout(discord.ui.LayoutView) :
	"""The help message; without a text it shows the configuration guide."""

	def __init__(self, content: str = None, page: int = 0) :
		super().__init__(timeout=None)
		docs = command_docs()
		pages = page_count(docs)
		page = min(max(page, 0), pages - 1)

		self.add_item(discord.ui.Container(
			discord.ui.TextDisplay(content or GUIDE),
			discord.ui.Separator(visible=True),
			accent_colour=discord.Colour.purple()
		))
		self.add_item(discord.ui.ActionRow(*link_buttons()))
		self.add_item(discord.ui.ActionRow(HelpSelect(docs, page)))
		if pages > 1 :
			self.add_item(discord.ui.ActionRow(
				HelpPageButton("previous", page, disabled=page == 0),
				discord.ui.Button(label=f"Page {page + 1}/{pages}", style=discord.ButtonStyle.secondary, disabled=True),
				HelpPageButton("next", page, disabled=page >= pages - 1),
			))
