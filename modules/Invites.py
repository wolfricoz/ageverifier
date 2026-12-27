"""/invites: keeps a server's invite list tidy by deleting invites nobody uses.

See classes.invitecleanup for what counts as unused and what is never deleted. The cleanup itself, keeping
invites and the status are free; the daily scheduled cleanup (/invites auto) is premium.
"""
import discord
from discord import app_commands
from discord.ext import commands
from discord_py_utilities.invites import extract_invite_code
from discord_py_utilities.permissions import check_missing_guild_permissions

from classes.access import AccessControl
from classes.config.utils import ConfigUtils
from classes.invitecleanup import delete_invites, describe_all, find_unused, log_cleanup, own_invite_code
from classes.permissions_notice import PermissionNotice
from classes.premium import show_hint
from classes.support.queue import Queue
from databases.transactions.ConfigData import ConfigData
from databases.transactions.ConfigTransactions import ConfigTransactions
from databases.transactions.InviteUsageTransactions import InviteUsageTransactions
from resources.data.config_variables import DEFAULT_INVITE_CLEANUP_DAYS, INVITE_CLEANUP_DAYS_KEY, \
	INVITE_EXEMPT_ROLE_KEY, MAX_INVITE_CLEANUP_DAYS, MIN_INVITE_CLEANUP_DAYS
from views.buttons.confirmButtons import confirmAction

PERMISSION_PURPOSE = "list and delete the server's invites"


async def live_invite(interaction: discord.Interaction, code: str) -> discord.Invite | None :
	"""The server's invite with this code or link, or None after telling staff it doesn't exist."""
	code = extract_invite_code(code.strip())
	invite = discord.utils.get(await interaction.guild.invites(), code=code)
	if invite is None :
		await interaction.followup.send(f"This server has no invite `{code}`.", ephemeral=True)
	return invite


class Invites(commands.GroupCog, name="invites", description="Clean up unused invites and choose which to keep.") :
	"""Commands to clean up unused invites. Requires 'Manage Server' permissions."""

	def __init__(self, bot: commands.Bot) :
		self.bot = bot

	@app_commands.command(name="cleanup", description="Preview and delete invites that nobody uses.")
	@app_commands.describe(days="How long an invite has to go unused before it is deleted (default 30).",
	                       only_left="Only delete invites made by people who left the server.")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def cleanup(self, interaction: discord.Interaction,
	                  days: app_commands.Range[int, MIN_INVITE_CLEANUP_DAYS, MAX_INVITE_CLEANUP_DAYS] = DEFAULT_INVITE_CLEANUP_DAYS,
	                  only_left: bool = False) :
		"""
		Lists the invites nobody uses and deletes them once you confirm. An invite counts as unused when it is older
		than `days` and was never used, or hasn't been used for `days` days.

		Never deleted: invites kept with `/invites keep`, invites made by members with an invite exempt role
		(`/config roles key:invite_exempt_role`), AgeVerifier's own invite and the vanity URL.

		**Permissions:**
		- Requires `Manage Server` permission, for you and for AgeVerifier.
		"""
		await interaction.response.defer(ephemeral=True)
		if check_missing_guild_permissions(interaction.guild, ["manage_guild"]) :
			await PermissionNotice.respond(interaction, missing=["manage_guild"], purpose=PERMISSION_PURPOSE)
			return
		candidates = await find_unused(interaction.guild, days, only_left)
		if not candidates :
			await interaction.followup.send(f"No unused invites found (threshold: {days} days).", ephemeral=True)
			return
		count = f"{len(candidates)} invite{'s' if len(candidates) != 1 else ''}"
		confirmation = confirmAction()
		await confirmation.send_message(interaction, f"Delete these {count}?\n{describe_all(candidates, days)}"[:4096],
		                                ephemeral=True)
		await confirmation.wait()
		if not confirmation.confirmed :
			return
		deleted, failed = await delete_invites(interaction.guild, candidates, interaction.user.name)
		await log_cleanup(interaction.guild, interaction.user.mention, deleted, failed, days)
		result = f"Deleted {len(deleted)} of {count}."
		if failed :
			result += f" {len(failed)} could not be deleted; they are listed in the log."
		await interaction.followup.send(result, ephemeral=True)
		await show_hint("invites_cleanup", interaction)

	@app_commands.command(name="keep", description="Never let the invite cleanup delete this invite.")
	@app_commands.describe(code="The invite code or link.")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def keep(self, interaction: discord.Interaction, code: str) :
		"""
		Marks an invite so the invite cleanup never deletes it, for example a permanent invite on your website.

		**Permissions:**
		- Requires `Manage Server` permission.
		"""
		await interaction.response.defer(ephemeral=True)
		invite = await live_invite(interaction, code)
		if invite is None :
			return
		InviteUsageTransactions().set_keep(interaction.guild.id, invite.code, True, invite.uses)
		Queue().add(ConfigUtils.log_change(interaction.guild, {"invite kept" : invite.code}, user_name=interaction.user.mention))
		await interaction.followup.send(f"The invite cleanup will never delete `{invite.code}`.", ephemeral=True)

	@app_commands.command(name="unkeep", description="Let the invite cleanup delete this invite again.")
	@app_commands.describe(code="The invite code or link.")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def unkeep(self, interaction: discord.Interaction, code: str) :
		"""
		Undoes `/invites keep`, so the invite cleanup can delete the invite again once it goes unused.

		**Permissions:**
		- Requires `Manage Server` permission.
		"""
		await interaction.response.defer(ephemeral=True)
		invite = await live_invite(interaction, code)
		if invite is None :
			return
		InviteUsageTransactions().set_keep(interaction.guild.id, invite.code, False, invite.uses)
		Queue().add(ConfigUtils.log_change(interaction.guild, {"invite no longer kept" : invite.code},
		                                   user_name=interaction.user.mention))
		await interaction.followup.send(f"`{invite.code}` is no longer kept.", ephemeral=True)

	@app_commands.command(name="auto", description="💎 Premium: delete unused invites every day (0 turns it off).")
	@app_commands.describe(days="How long an invite has to go unused before it is deleted; 0 turns it off.")
	@app_commands.checks.has_permissions(manage_guild=True)
	@AccessControl().check_premium()
	async def auto(self, interaction: discord.Interaction, days: app_commands.Range[int, 0, MAX_INVITE_CLEANUP_DAYS]) :
		"""
		Runs the invite cleanup once a day with this threshold, without asking. Every run that deletes
		something is logged in the invite log. Set `days` to 0 to turn it off.

		**Permissions:**
		- Requires `Manage Server` permission.
		- Premium only.
		"""
		await interaction.response.defer(ephemeral=True)
		if 0 < days < MIN_INVITE_CLEANUP_DAYS :
			await interaction.followup.send(f"Pick at least {MIN_INVITE_CLEANUP_DAYS} days, or 0 to turn it off.",
			                                ephemeral=True)
			return
		ConfigTransactions().config_unique_add(interaction.guild.id, INVITE_CLEANUP_DAYS_KEY, days, overwrite=True)
		Queue().add(ConfigUtils.log_change(interaction.guild, {INVITE_CLEANUP_DAYS_KEY : days},
		                                   user_name=interaction.user.mention))
		if days == 0 :
			await interaction.followup.send("The scheduled invite cleanup is off.", ephemeral=True)
			return
		message = f"Every day, invites unused for {days} days are deleted and logged in the invite log."
		if check_missing_guild_permissions(interaction.guild, ["manage_guild"]) :
			message += " AgeVerifier needs the Manage Server permission for this."
		await interaction.followup.send(message, ephemeral=True)

	@app_commands.command(name="status", description="Show the invite cleanup settings and kept invites.")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def status(self, interaction: discord.Interaction) :
		"""
		Shows whether the scheduled cleanup is on, which roles are exempt and which invites are kept.

		**Permissions:**
		- Requires `Manage Server` permission.
		"""
		await interaction.response.defer(ephemeral=True)
		guild = interaction.guild
		days = ConfigData().get_key_int_or_zero(guild.id, INVITE_CLEANUP_DAYS_KEY)
		if not AccessControl().is_premium(guild.id) :
			scheduled = "💎 premium only"
		else :
			scheduled = f"every day, {days} days" if days > 0 else "off"
		roles = ConfigData().get_key(guild.id, INVITE_EXEMPT_ROLE_KEY, []) or []
		kept = sorted(code for code, row in InviteUsageTransactions().get_for_guild(guild.id).items() if row.keep)
		own = own_invite_code(guild.id)
		embed = discord.Embed(title="Invite cleanup", color=discord.Color.blurple())
		embed.add_field(name="Scheduled cleanup", value=scheduled, inline=False)
		embed.add_field(name="Exempt roles", value=", ".join(f"<@&{role}>" for role in roles) or "none", inline=False)
		embed.add_field(name="Kept invites", value=", ".join(f"`{code}`" for code in kept)[:1024] or "none", inline=False)
		if own :
			embed.add_field(name="AgeVerifier's own invite (always kept)", value=f"`{own}`", inline=False)
		await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) :
	"""Adds the cog to the bot."""
	await bot.add_cog(Invites(bot))
