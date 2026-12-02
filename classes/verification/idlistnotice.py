"""Tells a member they were put on the ID check list, which server did it and why.

The list is shared: once a member is on it, every server that uses AgeVerifier asks them for an ID check.
Telling them who flagged them and why lets them sort it out with that server (Art. 13/14 GDPR), instead of
running into an unexplained ID check everywhere. It goes out only when the flag is first set, not when a
server edits the reason of a flag that is already on, and never to a member whose DMs are closed.

Mistakes are for the flagging server's owner to fix, so the message points there first; the support server
is for questions about AgeVerifier itself. No email address: those questions end up in the support server.
"""
import logging

import discord
from discord_py_utilities.messages import send_message


def id_list_message(server_name: str, reason: str | None, support_invite: str | None) -> str :
	reason = reason or "No reason given."
	lines = [
		"**You were added to AgeVerifier's ID check list**",
		f"**Server:** {server_name}",
		f"**Reason:** {reason}",
		"",
		"While you are on this list, servers that use AgeVerifier will ask you for an ID check when you verify.",
		f"- To be taken off the list, verify your age with the staff of {server_name}.",
		f"- If this is a mistake, explain it to the owner of {server_name} and ask them to remove the entry.",
	]
	if support_invite :
		lines.append(f"-# Questions about AgeVerifier itself? Join the [support server]({support_invite}).")
	return "\n".join(lines)


async def notify_added_to_id_list(user: discord.abc.User, server_name: str, reason: str | None) -> None :
	"""DMs the member; never raises, so a closed DM can't break the flow that set the flag."""
	from modules.Support import support_invite
	try :
		await send_message(user, id_list_message(server_name, reason, support_invite()), error_mode='ignore')
	except Exception as e :
		logging.info(f"Could not tell {user.id} they were added to the ID check list: {e}")
