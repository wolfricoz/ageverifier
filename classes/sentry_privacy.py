"""What AgeVerifier lets Sentry see (sentry-sdk 3.x). Used by main.py's sentry_sdk.init().

Dates of birth are encrypted at rest, and ID check reasons and staff notes are free text about identifiable
people. None of them belong in Sentry, which is for stack traces. The same three layers as Banwatch keep them
out:

1. DATA_COLLECTION turns off what the SDK collects on its own: user identity and IP, HTTP bodies and IP
   headers. Stack-frame variables are allowlisted: every variable name is kept, but only names that mark an
   id, count or status keep their value. A denylist is not enough: a discord.Member or a message string in a
   variable called `entry` or `message` carries names and dates under any name.
2. main.py sends only WARNING+ log records as breadcrumbs and turns Sentry Logs off, so the routine INFO
   stream (which names users and servers and quotes command arguments) never leaves the machine.
3. scrub_event / scrub_breadcrumb are the backstop for whatever still reaches an event. In strings
   (exception messages, log lines) anything shaped like a date is replaced, and so is everything after a
   "reason", "note" or "dob" marker. The user is reduced to their id, request bodies, cookies and query
   strings are dropped, and frame variables go through the same allowlist again, in case an SDK upgrade
   stops honouring DATA_COLLECTION. Over-filtering a debugging string is fine; leaking a date of birth is not.
"""
import re
from typing import Any

FILTERED = "[Filtered]"

# Matched partially and case-insensitively against the variable name, by the SDK and by the backstop; the
# SDK's built-in denylist (auth, token, secret, password, key, session, ...) applies on top, even in allowlist
# mode. Careful with short terms: "id" would also match "valid" and "idcheck", so ids are matched as "_id",
# "uid" and "gid". The SDK has no exact-name match, so it filters a variable called just "id";
# _SAFE_VARIABLE_NAMES only applies to the backstop.
_SAFE_VARIABLE_TERMS = ["_id", "uid", "gid", "count", "status", "index", "priority", "attempt", "total",
                        "page", "limit", "maximum", "level", "retries"]
_SAFE_VARIABLE_NAMES = {"id"}
# Header, cookie and query-parameter names that carry a client IP or a proxy's view of the user.
_IP_TERMS = ["forwarded", "-ip", "remote-", "via", "-user"]

DATA_COLLECTION = {
	"user_info"            : False,
	"http_bodies"          : [],
	"http_headers"         : {"request" : {"mode" : "denylist", "terms" : _IP_TERMS}},
	"cookies"              : {"mode" : "denylist", "terms" : _IP_TERMS},
	"url_query_params"     : {"mode" : "denylist", "terms" : _IP_TERMS},
	"queues"               : False,
	"gen_ai"               : {"inputs" : False, "outputs" : False},
	"mcp"                  : {"inputs" : False, "outputs" : False},
	"stack_frame_variables": {"mode" : "allowlist", "terms" : _SAFE_VARIABLE_TERMS},
}

# 01/31/2000, 1-31-00, 2000-01-31, 31.01.2000: a date of birth in any of the shapes the bot accepts.
_DATE = re.compile(r"\b(\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4})\b")
# "reason: x", "reason x", "reason=x", "with reason:\nx", same for note and dob. Everything after the
# marker goes, newlines included, because the free text is usually the last and longest part of the line.
_MARKER = re.compile(r"(\b(?:reason|notes?|dob|date of birth)\b\s*[:=]?\s*)\S.*", re.IGNORECASE | re.DOTALL)


# ============================================================
def scrub_text(text: Any) -> Any :
	"""Replaces dates and whatever follows a reason/note/dob marker. Non-strings are returned unchanged."""
	if not isinstance(text, str) :
		return text
	text = _MARKER.sub(lambda match : match.group(1) + FILTERED, text)
	return _DATE.sub(FILTERED, text)


# ============================================================
def _scrub(value: Any) -> Any :
	"""scrub_text applied to every string in a nested dict/list, as found in contexts and breadcrumb data."""
	if isinstance(value, str) :
		return scrub_text(value)
	if isinstance(value, dict) :
		return {key : _scrub(item) for key, item in value.items()}
	if isinstance(value, list) :
		return [_scrub(item) for item in value]
	return value


# ============================================================
def _is_safe_variable(name: str) -> bool :
	lowered = name.lower()
	return lowered in _SAFE_VARIABLE_NAMES or any(term in lowered for term in _SAFE_VARIABLE_TERMS)


def _filter_frame_vars(variables: dict) -> dict :
	"""Keeps every name, but only the values of names that mark an id, count or status."""
	return {name : (value if _is_safe_variable(name) else FILTERED) for name, value in variables.items()}


def _scrub_frames(stacktrace: dict | None) -> None :
	for frame in (stacktrace or {}).get("frames") or [] :
		if isinstance(frame.get("vars"), dict) :
			frame["vars"] = _filter_frame_vars(frame["vars"])


# ============================================================
def scrub_breadcrumb(crumb: dict, hint: dict) -> dict :
	"""before_breadcrumb hook."""
	if "message" in crumb :
		crumb["message"] = scrub_text(crumb["message"])
	if "data" in crumb :
		crumb["data"] = _scrub(crumb["data"])
	return crumb


# ============================================================
def scrub_event(event: dict, hint: dict) -> dict :
	"""before_send hook: scrubs the user, request, messages, exceptions, frames, breadcrumbs and contexts."""
	user = event.get("user")
	if isinstance(user, dict) :
		# The id is what ties an error to a support ticket; the name, email and IP add nothing to that.
		event["user"] = {"id" : user["id"]} if "id" in user else {}

	request = event.get("request")
	if isinstance(request, dict) :
		for key in ("data", "cookies", "query_string", "env") :
			request.pop(key, None)

	if "message" in event :
		event["message"] = scrub_text(event["message"])
	logentry = event.get("logentry")
	if isinstance(logentry, dict) :
		for key in ("message", "formatted") :
			if key in logentry :
				logentry[key] = scrub_text(logentry[key])
		if "params" in logentry :
			logentry["params"] = _scrub(logentry["params"])

	for exception in (event.get("exception") or {}).get("values") or [] :
		if "value" in exception :
			exception["value"] = scrub_text(exception["value"])
		_scrub_frames(exception.get("stacktrace"))

	for thread in (event.get("threads") or {}).get("values") or [] :
		_scrub_frames(thread.get("stacktrace"))

	breadcrumbs = event.get("breadcrumbs")
	if isinstance(breadcrumbs, dict) and "values" in breadcrumbs :
		breadcrumbs["values"] = [scrub_breadcrumb(crumb, {}) for crumb in breadcrumbs["values"]]

	for key in ("contexts", "extra") :
		if key in event :
			event[key] = _scrub(event[key])
	return event
