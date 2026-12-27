"""Everything the bot says to a server about premium: "premium only" replies, hints, the setup offer and /premium.

Rules that keep these from feeling like ads:
- Only staff see them, in a private reply or in the approval channel; members never do.
- A hint comes after a command's result, never in a confirmation or an error.
- Each hint shows at most once every HINT_INTERVAL_DAYS per server, the setup offer once every SETUP_OFFER_INTERVAL_DAYS.
- The PREMIUM_SUGGESTIONS toggle turns hints and the setup offer off. "Premium only" replies stay: they answer a command.

Every offer shown and opened is recorded (databases.transactions.PremiumOfferTransactions) for the weekly report.
Nothing here may break the command it is attached to, so hints and recording log their errors instead of raising.
"""
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import discord

from classes.access import AccessControl
from classes.dashboard import StorePurchases
from databases.transactions.ConfigData import ConfigData
from databases.transactions.PremiumOfferTransactions import OfferEvent, PremiumOfferTransactions
from databases.transactions.ServerTransactions import ServerTransactions
from resources.data.config_variables import HINT_INTERVAL_DAYS, INVITE_CLEANUP_DAYS_KEY, JoinRequirementsToggles, PREMIUM_SUGGESTIONS_KEY, \
	PREMIUM_TRIAL_DAYS, SETUP_OFFER_INTERVAL_DAYS, VERIFICATION_KEY, VERIFICATION_REMINDER_KEY, VerificationMethods

# The trial is one per person, and only the dashboard knows who used theirs.
TRIAL_LINE = f"New subscribers get a {PREMIUM_TRIAL_DAYS}-day free trial."
SETUP_SOURCE = "setup"
COMMAND_SOURCE = "premium_command"

CLEANUP = "🧹 **Automatic lobby cleanup:** removes members who never finish verifying, every day."
JOIN_GUARD = "🛡️ **Join Guard:** checks accounts as they join, and can log, kick or quarantine the ones that fail."
REMINDERS = "⏰ **Verification reminders:** message members who left the verification page unfinished."
ID_REQUESTS = "🪪 **ID requests:** the bot asks the member for their ID, so your staff don't have to."
REVERIFICATION = "🔁 **Reverification:** ask existing members to verify again for restricted areas."


def cleanup_on(guild_id: int) -> bool :
	return ConfigData().get_key_int_or_zero(guild_id, "clean_lobby_days") > 0


def invite_cleanup_on(guild_id: int) -> bool :
	return ConfigData().get_key_int_or_zero(guild_id, INVITE_CLEANUP_DAYS_KEY) > 0


def join_guard_on(guild_id: int) -> bool :
	return any(ConfigData().get_toggle(guild_id, toggle.value) for toggle in JoinRequirementsToggles)


def reminders_on(guild_id: int) -> bool :
	return ConfigData().get_key_int_or_zero(guild_id, VERIFICATION_REMINDER_KEY) > 0


@dataclass(frozen=True)
class Hint :
	"""The small text under a command that premium automates."""
	# Shown to servers without premium.
	offer: str
	# Shown to premium servers that have the feature turned off; None when there is nothing to turn on.
	tip: str | None = None
	is_on: Callable[[int], bool] | None = None


HINTS = {
	"lobby_purge"    : Hint("Premium can clean your lobby like this automatically, every day.",
	                        "You have premium, so this can run every day by itself. Set *Clean Lobby Days* on the dashboard.",
	                        cleanup_on),
	"raid_purge"     : Hint("Premium's Join Guard can check accounts as they join, for example on account age.",
	                        "You have premium, so Join Guard can check accounts as they join. "
	                        "Turn its checks on with `/joinguard requirements`.",
	                        join_guard_on),
	"invites_cleanup" : Hint("Premium can delete unused invites like this automatically, every day.",
	                         "You have premium, so this can run every day by itself. Turn it on with `/invites auto`.",
	                         invite_cleanup_on),
	"idcheck_create" : Hint("With premium, `/idcheck send` asks the member for their ID for you."),
	"stats_graph"    : Hint("Premium's `/stats verification` shows where members drop out of website verification."),
}


def is_staff(user) -> bool :
	permissions = getattr(user, "guild_permissions", None)
	return permissions is not None and bool(permissions.manage_guild or permissions.manage_messages)


def checkout_url(guild_id: int) -> str | None :
	"""The server's own premium page on the dashboard, or None when the dashboard isn't set up."""
	base = os.getenv("DASHBOARD_URL")
	return f"{base.rstrip('/')}/ageverifier/guilds/{guild_id}/premium" if base else None


def record(guild_id: int, source: str, event: OfferEvent) -> None :
	try :
		PremiumOfferTransactions().record(guild_id, source, event)
	except Exception as e :
		logging.error(f"Could not record the premium offer {source}/{event} in {guild_id}: {e}", exc_info=True)


def offer_view(source: str) -> discord.ui.View :
	from views.buttons.premiumbutton import PremiumOfferButton  # it imports this module
	view = discord.ui.View(timeout=None)
	view.add_item(PremiumOfferButton(source))
	return view


def checkout_view(guild_id: int, label: str) -> discord.ui.View | None :
	url = checkout_url(guild_id)
	if url is None :
		return None
	view = discord.ui.View()
	view.add_item(discord.ui.Button(label=label, style=discord.ButtonStyle.link, url=url))
	return view


async def send_private(interaction: discord.Interaction, text: str = None, **kwargs) -> None :
	"""Answers only the person who used the command, whether or not the interaction was answered already."""
	kwargs = {key : value for key, value in kwargs.items() if value is not None}
	if interaction.response.is_done() :
		await interaction.followup.send(text, ephemeral=True, **kwargs)
	else :
		await interaction.response.send_message(text, ephemeral=True, **kwargs)


async def premium_only(interaction: discord.Interaction, feature: str, source: str, note: str = "") -> None :
	"""The one reply for everything that needs premium. `feature` starts the sentence "... is a premium feature"."""
	text = f"💎 {feature} is a premium feature.{f' {note}' if note else ''}"
	if not is_staff(interaction.user) :
		return await send_private(interaction, text)
	await send_private(interaction, f"{text}\n{TRIAL_LINE}", view=offer_view(source))
	record(interaction.guild.id, source, OfferEvent.SHOWN)
	return None


def suggestions_allowed(guild_id: int, source: str, days: int) -> bool :
	if not ConfigData().get_toggle(guild_id, PREMIUM_SUGGESTIONS_KEY, default="ENABLED") :
		return False
	return not PremiumOfferTransactions().seen_since(guild_id, source, datetime.now(tz=UTC) - timedelta(days=days))


def pick_hint(guild_id: int, source: str) -> tuple[str, OfferEvent] | None :
	"""The text to show under a command right now, or None when the server shouldn't see one."""
	hint = HINTS[source]
	if AccessControl().is_premium(guild_id) :
		if hint.tip is None or hint.is_on(guild_id) :
			return None
		text, event = hint.tip, OfferEvent.TIP
	else :
		text, event = f"{hint.offer} {TRIAL_LINE}", OfferEvent.SHOWN
	return (f"-# 💎 {text}", event) if suggestions_allowed(guild_id, source, HINT_INTERVAL_DAYS) else None


async def show_hint(source: str, interaction: discord.Interaction = None, channel=None) -> None :
	"""Shows a command's hint: privately to the staff member who ran it, or in `channel`, which must be staff only."""
	try :
		target = channel if channel is not None else interaction
		if target.guild is None or (channel is None and not is_staff(interaction.user)) :
			return
		guild_id = target.guild.id
		picked = pick_hint(guild_id, source)
		if picked is None :
			return
		text, event = picked
		view = offer_view(source) if event == OfferEvent.SHOWN else None
		if channel is not None :
			await channel.send(text, **({"view" : view} if view else {}))
		else :
			await send_private(interaction, text, view=view)
		record(guild_id, source, event)
	except discord.HTTPException as e :
		logging.info(f"Could not show the {source} premium hint: {e}")
	except Exception as e :
		logging.error(f"The {source} premium hint failed: {e}", exc_info=True)


def setup_offer_text(guild_id: int) -> str :
	"""The offer after setup, with the features that fit the verification mode the server picked."""
	website = ConfigData().get_key(guild_id, VERIFICATION_KEY, VerificationMethods.WEBSITE) == VerificationMethods.WEBSITE
	features = [REMINDERS if website else ID_REQUESTS, CLEANUP, JOIN_GUARD]
	return "\n".join(["### 💎 You're set up. Want the bot to do more of the work?", *features, TRIAL_LINE,
	                  "-# Verification stays free without premium. Turn these suggestions off with `/config toggles`."])


async def show_setup_offer(interaction: discord.Interaction) -> None :
	"""Offers the trial after a finished setup. Setup can outlive the interaction; then the approval channel gets it."""
	try :
		guild = interaction.guild
		if guild is None or AccessControl().is_premium(guild.id) \
				or not suggestions_allowed(guild.id, SETUP_SOURCE, SETUP_OFFER_INTERVAL_DAYS) :
			return
		text, view = setup_offer_text(guild.id), offer_view(SETUP_SOURCE)
		if not interaction.is_expired() :
			await send_private(interaction, text, view=view)
		else :
			channel = guild.get_channel_or_thread(ConfigData().get_key_int_or_zero(guild.id, "approval_channel"))
			if channel is None :
				return
			await channel.send(text, view=view)
		record(guild.id, SETUP_SOURCE, OfferEvent.SHOWN)
	except discord.HTTPException as e :
		logging.info(f"Could not show the premium offer after setup in {interaction.guild_id}: {e}")
	except Exception as e :
		logging.error(f"The premium offer after setup failed in {interaction.guild_id}: {e}", exc_info=True)


def overview(guild_id: int) -> tuple[discord.Embed, discord.ui.View | None] :
	"""What /premium and the offer buttons show: the server's status, and what premium does or would do for it."""
	if not AccessControl().is_premium(guild_id) :
		embed = discord.Embed(title="💎 AgeVerifier Premium", color=discord.Color.purple(),
		                      description=f"This server uses the free plan. Premium adds:\n\n" + "\n".join(
			                      (CLEANUP, JOIN_GUARD, REMINDERS, ID_REQUESTS, REVERIFICATION)))
		embed.add_field(name="Try it first", inline=False,
		                value=f"{TRIAL_LINE} Plans and prices are on the dashboard; "
		                      "you need the Administrator permission there.")
		view = checkout_view(guild_id, "See plans and free trial")
		if sku_id := StorePurchases.for_sale() :
			# Discord puts the name and the price on its own buy button.
			view = view or discord.ui.View()
			view.add_item(discord.ui.Button(style=discord.ButtonStyle.premium, sku_id=sku_id))
		return embed, view

	server = ServerTransactions().get(guild_id)
	until = f"\nThe current period ends {discord.utils.format_dt(server.premium, 'D')}." \
		if server is not None and server.premium is not None else ""
	embed = discord.Embed(title="💎 AgeVerifier Premium", color=discord.Color.purple(),
	                      description=f"This server has premium.{until}")
	features = (("Automatic lobby cleanup", cleanup_on, "set *Clean Lobby Days* on the dashboard"),
	            ("Automatic invite cleanup", invite_cleanup_on, "`/invites auto`"),
	            ("Join Guard", join_guard_on, "`/joinguard requirements`"),
	            ("Verification reminders", reminders_on, "`/config verification_reminder`"))
	embed.add_field(name="Your premium features", inline=False, value="\n".join(
		f"✅ {name}" if is_on(guild_id) else f"⬜ {name}: turn it on with {how}" if how.startswith("`")
		else f"⬜ {name}: {how}" for name, is_on, how in features))
	return embed, checkout_view(guild_id, "Open the dashboard")


async def show_overview(interaction: discord.Interaction) -> None :
	embed, view = overview(interaction.guild.id)
	await send_private(interaction, embed=embed, view=view)
