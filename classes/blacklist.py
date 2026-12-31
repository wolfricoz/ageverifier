import logging

import discord

from classes.devroom import notify_audit
from classes.jsonmaker import Configer
from classes.support.queue import Queue


async def blacklist_check(guild: discord.Guild, bot) -> bool:
    """Leaves a blacklisted server. The notice names the server and owner, so it goes to the staff-only AUDIT channel."""

    if await Configer.is_blacklisted(guild.id):
        logging.info(f"Leaving {guild.name} because it is blacklisted")
        Queue().add(notify_audit(bot, f"Leaving {guild}({guild.id}) because it is blacklisted"))
        await guild.leave()
        # await log.send(f"[DEV MODE] Leaving disabled for testing")
        return True

    # owner is None when the owner isn't in the member cache; owner_id is always known.
    if await Configer.is_user_blacklisted(guild.owner_id):
        logging.info(f"Leaving {guild.name} because the {guild.owner}({guild.owner_id}) is blacklisted")
        Queue().add(notify_audit(bot, f"Leaving {guild}({guild.id}) because the {guild.owner}({guild.owner_id}) is blacklisted"))
        await Configer.add_to_blacklist(guild.id)
        # await log.send(f"[DEV MODE] Leaving disabled for testing")
        await guild.leave()
        return True
    return False
