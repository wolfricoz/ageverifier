"""The link buttons that the help and welcome messages share."""
import os

import discord

from classes.env import env_int
from databases.transactions.ServerTransactions import ServerTransactions

DOCUMENTATION_URL = "https://wolfricoz.github.io/ageverifier/"


def link_buttons() -> list[discord.ui.Button] :
	"""Dashboard, documentation and support server. A link without an address is left out: Discord refuses the whole
	message over it (AGEVERIFIER-CR). Read on every call, because the support server's invite is replaced now and then."""
	support_server = ServerTransactions().get(env_int("SUPPORTGUILD"))
	links = {
		"Dashboard Setup" : os.getenv("DASHBOARD_URL"),
		"Documentation"   : DOCUMENTATION_URL,
		"Support Server"  : support_server.invite if support_server is not None else None,
	}
	return [discord.ui.Button(label=label, style=discord.ButtonStyle.link, url=url)
	        for label, url in links.items() if url and url.startswith("http")]
