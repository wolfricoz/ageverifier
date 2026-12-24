"""Tests for the task queue's fastlane (classes/support/queue.py).

The fastlane (overhaul item 01-8) starts urgent tasks beside the queue, at most three at once. Forum Manager and
Banwatch carry the same code and the same tests, so fixes move between the bots.
"""
import asyncio
import logging
import unittest

from classes.support.queue import FASTLANE_LIMIT, Queue


def run(coro) :
	return asyncio.run(coro)


class QueueTestCase(unittest.TestCase) :

	def setUp(self) :
		Queue().clear()

	def tearDown(self) :
		Queue().clear()


class TestFastlane(QueueTestCase) :

	def test_runs_while_a_long_queued_task_is_running(self) :
		order = []

		async def scenario() :
			release = asyncio.Event()

			async def long_task() :
				order.append("long started")
				await release.wait()
				order.append("long finished")

			async def urgent() :
				order.append("urgent")

			Queue().add(long_task())
			queue_run = asyncio.create_task(Queue().start())
			await asyncio.sleep(0)
			self.assertFalse(Queue().task_finished, "the long task holds the queue")
			await asyncio.wait_for(Queue().fastlane(urgent()), timeout=1)
			release.set()
			await queue_run

		run(scenario())
		self.assertEqual(order, ["long started", "urgent", "long finished"])

	def test_never_more_than_the_limit_at_once(self) :
		peak = []

		async def scenario() :
			release = asyncio.Event()

			async def urgent() :
				peak.append(Queue().fastlane_active)
				await release.wait()

			started = [Queue().fastlane(urgent()) for _ in range(FASTLANE_LIMIT + 2)]
			for _ in range(5) :
				await asyncio.sleep(0)
			self.assertEqual(Queue().fastlane_active, FASTLANE_LIMIT)
			release.set()
			await asyncio.wait_for(asyncio.gather(*started), timeout=1)

		run(scenario())
		self.assertEqual(FASTLANE_LIMIT, 3)
		self.assertEqual(len(peak), FASTLANE_LIMIT + 2, "the waiting tasks still ran")
		self.assertLessEqual(max(peak), FASTLANE_LIMIT)
		self.assertEqual(Queue().fastlane_active, 0)
		self.assertEqual(Queue().fastlane_running, set())

	def test_errors_are_handled_like_queued_tasks(self) :
		async def broken() :
			raise ValueError("boom")

		async def scenario() :
			await Queue().fastlane(broken())

		with self.assertLogs(level=logging.ERROR) as logs :
			run(scenario())
		self.assertIn("boom", "\n".join(logs.output))
		self.assertEqual(Queue().fastlane_active, 0)

	def test_queue_is_untouched(self) :
		async def urgent() :
			pass

		async def scenario() :
			await Queue().fastlane(urgent())

		run(scenario())
		self.assertTrue(Queue().empty())
		self.assertTrue(Queue().task_finished)
