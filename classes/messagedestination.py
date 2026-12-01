"""Where a server's join, verification completed and leave messages are sent.

Each of those messages goes to its channel by default. A server can send it to the member's DMs instead, or to
both, with `/config message_destination` or the destination picker on the dashboard's Messages page. The choice is
stored as CHANNEL, DM or BOTH under the message's key in MESSAGE_DESTINATION_KEYS; anything else, or no row, means
CHANNEL.

What a DM means for each message:
- server_join_message: the DM links to the lobby, where a verify button starts verification (a verify button doesn't
  work in DMs). With DM only, staff post that button with `/lobby button`, and a member whose DMs are closed gets the
  message in the lobby as usual so they can still verify.
- verification_completed_message: sent by DM; members with closed DMs don't get it.
- server_leave_message: the member who left gets it by DM, if they still share a server with the bot. The leave
  log keeps recording the leave either way.

Before BOTH existed, DM_VERIFICATION_COMPLETED_MESSAGE added a DM copy of the verification completed message;
migration a7c3e9f1d2b4 turned that toggle into this destination.
"""
import discord
from discord_py_utilities.messages import send_message

from databases.transactions.ConfigData import ConfigData
from resources.data.config_variables import MESSAGE_DESTINATION_KEYS, MessageDestination


def destination_key(message_key: str) -> str :
	return MESSAGE_DESTINATION_KEYS[message_key.lower()]


def get_destination(guild_id: int, message_key: str) -> MessageDestination :
	value = ConfigData().get_key_or_none(guild_id, destination_key(message_key))
	if isinstance(value, str) and value.strip().upper() in (MessageDestination.DM, MessageDestination.BOTH) :
		return MessageDestination(value.strip().upper())
	return MessageDestination.CHANNEL


def sends_to_dm(guild_id: int, message_key: str) -> bool :
	return get_destination(guild_id, message_key) in (MessageDestination.DM, MessageDestination.BOTH)


def sends_to_channel(guild_id: int, message_key: str) -> bool :
	return get_destination(guild_id, message_key) in (MessageDestination.CHANNEL, MessageDestination.BOTH)


async def send_dm(user: discord.User | discord.Member, content: str, view: discord.ui.View = None) -> bool :
	"""DMs the member and says whether it arrived. Closed DMs, or no shared server, aren't a config problem,
	so they are not reported to staff."""
	try :
		message = await send_message(user, content, view=view, error_mode="ignore")
	except discord.HTTPException :
		return False
	return message is not None


def lobby_link(channel: discord.abc.GuildChannel | discord.Thread | None) -> discord.ui.View | None :
	"""A link button to the lobby, for a join message sent by DM. Channel mentions don't render outside their
	server, so a jump link is the only way to point at the lobby from a DM."""
	if channel is None :
		return None
	view = discord.ui.View(timeout=None)
	view.add_item(discord.ui.Button(label=f"Go to #{channel.name}"[:80], style=discord.ButtonStyle.url,
	                                url=channel.jump_url))
	return view
