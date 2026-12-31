"""Keeps background tasks running after an error."""
import asyncio
import functools
import logging

import aiohttp
import discord

# discord.py retries a loop on these by itself, sooner than its next run.
RETRIED_BY_DISCORD = (OSError, discord.GatewayNotFound, discord.ConnectionClosed, aiohttp.ClientError, asyncio.TimeoutError)


def keep_running(task) :
	"""Goes under @tasks.loop. Any other error than the ones above ends a loop until the bot restarts, so it is
	logged here instead and the task tries again on its next run."""

	@functools.wraps(task)
	async def run(*args, **kwargs) :
		try :
			return await task(*args, **kwargs)
		except RETRIED_BY_DISCORD :
			raise
		except Exception as e :
			logging.error(f"Background task {task.__name__} failed, it runs again on schedule: {e}", exc_info=True)

	return run
