"""DEV channel notices must not crash the event that sends them (AGEVERIFIER-K1)."""
import unittest
from unittest import mock

import discord

from classes.devroom import get_dev_channel, notify_dev


def make_bot(cached=None, fetched=None, fetch_error=None) :
	bot = mock.MagicMock(DEV=123)
	bot.get_channel.return_value = cached
	bot.fetch_channel = mock.AsyncMock(return_value=fetched, side_effect=fetch_error)
	return bot


def channel() :
	return mock.MagicMock(send=mock.AsyncMock())


class TestDevRoom(unittest.IsolatedAsyncioTestCase) :

	async def test_cached_channel_is_used(self) :
		cached = channel()
		bot = make_bot(cached=cached)
		self.assertIs(await get_dev_channel(bot), cached)
		bot.fetch_channel.assert_not_awaited()

	async def test_uncached_channel_is_fetched(self) :
		fetched = channel()
		bot = make_bot(fetched=fetched)
		await notify_dev(bot, "Left `x(1)`")
		bot.fetch_channel.assert_awaited_once_with(123)
		fetched.send.assert_awaited_once_with("Left `x(1)`")

	async def test_unreachable_channel_does_not_raise(self) :
		bot = make_bot(fetch_error=discord.NotFound(mock.MagicMock(status=404), "Unknown Channel"))
		with mock.patch("classes.devroom.logging") :
			self.assertIsNone(await get_dev_channel(bot))
			self.assertIsNone(await notify_dev(bot, "Left `x(1)`"))

	async def test_failed_send_does_not_raise(self) :
		cached = channel()
		cached.send.side_effect = discord.Forbidden(mock.MagicMock(status=403), "Missing Access")
		with mock.patch("classes.devroom.logging") :
			self.assertIsNone(await notify_dev(make_bot(cached=cached), "Left `x(1)`"))
