"""The developer's log channel (DEV in .env).

bot.get_channel only reads the cache, which can be missing the channel (right after a reconnect, for
instance). on_guild_remove then crashed on None.send (AGEVERIFIER-K1), and that also skipped the
quick-leave capture scheduled after it. These helpers fall back to the API and never raise.
"""
import logging

import discord


async def get_dev_channel(bot) -> discord.abc.Messageable | None :
	"""The DEV channel from the cache, else from the API. None when it can't be reached."""
	channel = bot.get_channel(bot.DEV)
	if channel is not None :
		return channel
	try :
		return await bot.fetch_channel(bot.DEV)
	except (discord.HTTPException, discord.InvalidData) as e :
		logging.warning(f"DEV channel {bot.DEV} is unavailable: {e}")
		return None


async def notify_dev(bot, text: str) -> None :
	"""Posts a notice in the DEV channel. A notice that can't be delivered is logged, not raised."""
	try :
		channel = await get_dev_channel(bot)
		if channel is None :
			logging.info(f"DEV notice not delivered: {text}")
			return
		await channel.send(text)
	except Exception as e :
		logging.warning(f"DEV notice failed ({e}): {text}")
