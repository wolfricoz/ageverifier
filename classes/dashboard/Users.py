"""Erasing a member's website account on the dashboard when their GDPR removal completes.

The dashboard (botdashboard) keeps its own account for anyone who logged in there with Discord. When the
30-day grace period of /gdpr removal ends, Tasks.clean_deleted_users calls erase_website_account so that
account goes too (DELETE /api/users/{id}, which needs the users:erase ability on DASHBOARD_KEY). A failure
is logged and doesn't stop the purge: the dashboard deletes accounts unused for a year anyway.
"""
import logging
import os

import aiohttp


async def erase_website_account(user_id: int) -> bool | None :
	"""True if the account was deleted, False if there was none to delete (or it was kept for billing),
	None if the dashboard couldn't be reached or refused. Never raises."""
	base_url = os.getenv("DASHBOARD_URL")
	key = os.getenv("DASHBOARD_KEY")
	if not base_url or not key :
		logging.warning("DASHBOARD_URL or DASHBOARD_KEY is not set, so the website account of a removed user was not erased.")
		return None

	try :
		async with aiohttp.ClientSession() as session :
			async with session.delete(f"{base_url.rstrip('/')}/api/users/{user_id}",
			                          headers={"Authorization" : f"Bearer {key}", "Accept" : "application/json"},
			                          timeout=aiohttp.ClientTimeout(total=10)) as response :
				if response.status != 200 :
					logging.error(f"The dashboard refused to erase a removed user's website account: HTTP {response.status}")
					return None
				result = await response.json()
				return bool(result.get("deleted"))
	except Exception as error :
		logging.error(f"Could not reach the dashboard to erase a removed user's website account: {error.__class__.__name__}")
		return None
