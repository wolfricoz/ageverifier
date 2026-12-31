"""Answers an interaction without ever showing a private reply to the channel.

The library's send_response posts in the channel when the interaction already has an answer, also for ephemeral
replies: its `except NotFound or InteractionResponded` only catches NotFound. A second reply to the same command, a
warning meant for one staff member or a date of birth, was then readable by everyone in the channel. Here a second
reply goes out as a followup, and an ephemeral reply that can't be delivered in a server is logged and dropped.
"""
import logging

import discord
from discord.utils import MISSING
from discord_py_utilities.messages import handle_no_permission, send_message

MAX_LENGTH = 2000
# "Interaction has already been acknowledged": answered somewhere this process doesn't know about.
ALREADY_ACKNOWLEDGED = 40060


async def send_response(interaction: discord.Interaction, response, ephemeral=False, view=MISSING, embed=MISSING,
                        error_mode='error') :
	"""Answers the interaction, or sends a followup when it already has an answer.

	A text over Discord's limit is split, with the view and embed on the last part. When Discord refuses the reply (an
	expired interaction, say), a public one still goes to the channel. An ephemeral one only does so in DMs.
	"""
	text = response or " "
	parts = [text[i :i + MAX_LENGTH] for i in range(0, len(text), MAX_LENGTH)]
	message = None
	for index, part in enumerate(parts) :
		last = index == len(parts) - 1
		message = await _send_part(interaction, part, ephemeral, view if last else MISSING, embed if last else MISSING,
		                           error_mode)
	return message


async def _send_part(interaction, text, ephemeral, view, embed, error_mode) :
	try :
		try :
			return await interaction.response.send_message(text, ephemeral=ephemeral, view=view, embed=embed)
		except discord.InteractionResponded :
			pass
		except discord.HTTPException as e :
			if e.code != ALREADY_ACKNOWLEDGED :
				raise
		return await interaction.followup.send(text, ephemeral=ephemeral, view=view, embed=embed, wait=True)
	except discord.Forbidden :
		return await handle_no_permission(interaction.channel, error_mode=error_mode)
	except Exception as e :
		if ephemeral and interaction.guild is not None :
			logging.warning(f"Could not deliver a private reply in {interaction.guild.id}, dropped it: {e}")
			return None
		logging.info(f"Reply fell back to the channel: {e}")
		return await send_message(interaction.channel, text, view=None if view is MISSING else view,
		                          embed=None if embed is MISSING else embed)
