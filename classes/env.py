import logging
import os


def env_int(name: str, default: int = 0) -> int :
	"""A number from .env, or the default when it is missing, empty or not a number.

	For optional settings that are read while the bot starts: int(os.getenv(name)) would stop the start-up there.
	"""
	try :
		return int(os.getenv(name) or default)
	except ValueError :
		logging.warning(f"{name} in .env is not a number, so {default} is used.")
		return default
