"""Lets staff admit a member who was ID verified in another server.

The target member's id is stored in the embed footer so the view can be registered with bot.add_view() and
keep working after a restart. load_data() reads the member back from that footer, which is why the view's
member argument is optional: it is only used to build the outgoing embed. One view serves every notice in
every server, so load_data() returns the member instead of storing it on the view: another press can come
in at any await.
"""
import discord
from discord_py_utilities.messages import send_response

from classes.AgeCalculations import AgeCalculations
from classes.encryption import Encryption
from classes.lobbyprocess import LobbyProcess
from classes.support.queue import Queue
from databases.exceptions.PendingRemoval import PendingRemoval
from databases.transactions.UserTransactions import UserTransactions


class CrossServerAccessButton(discord.ui.View) :
	"""Persistent button to admit a member who was ID verified in another server."""

	def __init__(self, member: discord.Member = None, text: str = "Missing Text") -> None :
		super().__init__(timeout=None)
		self.member = member
		self.text = text

	@discord.ui.button(label="Approve User", style=discord.ButtonStyle.green, custom_id="cross_server_allow")
	async def allow(self, interaction: discord.Interaction, button: discord.ui.Button) :
		"""Admits the member referenced in the embed footer."""
		if not interaction.user.guild_permissions.manage_roles :
			return await send_response(interaction, "You must have the \"manage_roles\" permission to execute this action!", ephemeral=True)

		member = await self.load_data(interaction)
		if member is None :
			return await send_response(interaction, "Can't load message data.", ephemeral=True)

		record = UserTransactions().get_user(member.id, deleted=True)
		if record is None :
			return await send_response(interaction, f"No verification record found for {member.name}.", ephemeral=True)

		# Checked here as well as in approve_user: the approval is queued, so its refusal would go unseen.
		try :
			UserTransactions().refuse_if_pending_removal(member.id)
		except PendingRemoval as e :
			return await send_response(interaction, e.staff_message(member.mention), ephemeral=True)

		date_of_birth = Encryption().decrypt(record.date_of_birth)
		age = AgeCalculations.dob_to_age(date_of_birth)

		Queue().add(LobbyProcess().approve_user(interaction.guild, member, date_of_birth, age, interaction.user.name))
		await self.disable_buttons(interaction)
		return await send_response(interaction, f"Approved {member.name}", ephemeral=True)

	async def load_data(self, interaction: discord.Interaction) -> discord.Member | None :
		"""Resolve the target member from the embed footer (survives restarts)."""
		if len(interaction.message.embeds) < 1 :
			return None
		user_id = interaction.message.embeds[0].footer.text
		if not isinstance(user_id, str) or not user_id.isnumeric() :
			return None
		user_id = int(user_id)

		member = interaction.guild.get_member(user_id)
		if member is None :
			try :
				member = await interaction.guild.fetch_member(user_id)
			except discord.NotFound :
				return None

		return member

	async def disable_buttons(self, interaction: discord.Interaction) :
		"""Prevents the same notice being approved more than once."""
		view = CrossServerAccessButton(self.member, self.text)
		for child in view.children :
			child.disabled = True
		try :
			await interaction.message.edit(view=view)
		except discord.HTTPException :
			pass

	def create_embed(self) -> discord.Embed :
		embed = discord.Embed(
			title="Cross-server ID verification Notice",
			description=self.text,
			colour=discord.Colour.blue()
		)
		embed.set_footer(text=self.member.id)

		return embed
