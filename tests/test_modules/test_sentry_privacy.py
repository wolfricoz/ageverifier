"""Dates of birth, ID check reasons, notes and usernames must not reach Sentry (classes/sentry_privacy.py).

The unit tests cover the scrubbers on hand-built payloads. The end-to-end test runs the real sentry-sdk client
with the same options as main.py and a transport that keeps envelopes in memory, so it also catches an SDK
upgrade that renames or ignores an option.
"""
import json
import logging
import unittest
from types import SimpleNamespace

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport

from classes.sentry_privacy import DATA_COLLECTION, FILTERED, scrub_breadcrumb, scrub_event, scrub_text
from modules.logs import Logging

# Built at runtime so the values never appear in this file: sentry-sdk sends source context lines, and a
# literal here would show up in the payload and fail the end-to-end assertions for the wrong reason.
DOB = "/".join(["03", "14", "1999"])
REASON_MARKER = "-".join(["q7x", "flagged", "k2"])
REASON = f"{REASON_MARKER} said they were 15"
USERNAME = "".join(["sample", "member", "42"])


class ScrubText(unittest.TestCase) :
	def test_dates_in_any_accepted_shape_are_filtered(self) :
		for date in (DOB, "3-14-99", "1999-03-14", "14.03.1999") :
			with self.subTest(date=date) :
				scrubbed = scrub_text(f"Lobby Debug] Age: 27 {date} userid: 1")
				self.assertNotIn(date, scrubbed)
				self.assertIn(FILTERED, scrubbed)

	def test_everything_after_a_marker_is_filtered(self) :
		for text in (f"flagged with reason: {REASON}", f"note={REASON}", f"is on the ID list with the reason:\n{REASON}",
		             f"dob {DOB} given") :
			with self.subTest(text=text) :
				scrubbed = scrub_text(text)
				self.assertNotIn(REASON_MARKER, scrubbed)
				self.assertNotIn(DOB, scrubbed)

	def test_text_without_personal_data_is_untouched(self) :
		self.assertEqual(scrub_text("Could not reach guild 123: Forbidden"), "Could not reach guild 123: Forbidden")
		self.assertEqual(scrub_text("a reasonable timeout"), "a reasonable timeout")

	def test_non_strings_pass_through(self) :
		self.assertEqual(scrub_text(42), 42)
		self.assertIsNone(scrub_text(None))


class ScrubEvent(unittest.TestCase) :
	def test_user_is_reduced_to_the_id(self) :
		event = scrub_event({"user" : {"id" : 1, "username" : USERNAME, "ip_address" : "203.0.113.7"}}, {})
		self.assertEqual(event["user"], {"id" : 1})

	def test_request_body_cookies_and_query_are_dropped(self) :
		event = scrub_event({"request" : {"url" : "https://x/age", "data" : {"dob" : DOB}, "cookies" : "s=1",
		                                  "query_string" : f"dob={DOB}"}}, {})
		self.assertEqual(event["request"], {"url" : "https://x/age"})

	def test_frame_variables_keep_names_but_only_safe_values(self) :
		event = {"exception" : {"values" : [{"stacktrace" : {"frames" : [{"vars" : {
			"user_id" : "1", "guild_id" : "2", "count" : "3", "id" : "4",
			"dob" : DOB, "entry" : f"<Member name='{USERNAME}'>", "message" : REASON, "valid" : "x"}}]}}]}}
		frame_vars = scrub_event(event, {})["exception"]["values"][0]["stacktrace"]["frames"][0]["vars"]
		self.assertEqual({k : frame_vars[k] for k in ("user_id", "guild_id", "count", "id")},
		                 {"user_id" : "1", "guild_id" : "2", "count" : "3", "id" : "4"})
		for name in ("dob", "entry", "message", "valid") :
			self.assertEqual(frame_vars[name], FILTERED)

	def test_messages_exceptions_breadcrumbs_and_contexts_are_scrubbed(self) :
		event = {
			"message"     : f"failed for dob {DOB}",
			"logentry"    : {"message" : f"reason: {REASON}", "formatted" : f"reason: {REASON}", "params" : [DOB]},
			"exception"   : {"values" : [{"value" : f"Invalid date {DOB}"}]},
			"breadcrumbs" : {"values" : [{"message" : f"flagged with reason {REASON}"}]},
			"contexts"    : {"command" : {"arguments" : f"user: 1, note: {REASON}"}},
			"extra"       : {"x" : f"dob={DOB}"},
		}
		payload = json.dumps(scrub_event(event, {}))
		self.assertNotIn(REASON_MARKER, payload)
		self.assertNotIn(DOB, payload)

	def test_an_event_without_those_parts_is_returned_as_is(self) :
		event = {"level" : "error", "platform" : "python"}
		self.assertEqual(scrub_event(dict(event), {}), event)

	def test_breadcrumb_data_is_scrubbed(self) :
		crumb = scrub_breadcrumb({"message" : "ok", "data" : {"arguments" : f"reason: {REASON}"}}, {})
		self.assertNotIn(REASON_MARKER, json.dumps(crumb))


class CommandArguments(unittest.TestCase) :
	"""The command log and Sentry's command context both come from _format_options."""

	def test_free_text_and_dates_of_birth_are_redacted(self) :
		interaction = SimpleNamespace(data={"options" : [
			{"type" : 1, "name" : "create", "options" : [
				{"type" : 6, "name" : "user", "value" : "123"},
				{"type" : 3, "name" : "reason", "value" : REASON},
				{"type" : 3, "name" : "note", "value" : REASON},
				{"type" : 3, "name" : "dob", "value" : DOB},
			]}]})
		arguments = Logging._format_options(interaction)
		self.assertIn("user: 123", arguments)
		self.assertNotIn(REASON_MARKER, arguments)
		self.assertNotIn(DOB, arguments)


class MemoryTransport(Transport) :
	def __init__(self, options=None) :
		super().__init__(options)
		self.envelopes = []

	def capture_envelope(self, envelope) :
		self.envelopes.append(envelope.serialize().decode("utf-8", errors="replace"))

	def flush(self, timeout=None, callback=None) :
		return None


class EndToEnd(unittest.TestCase) :
	"""Same options as main.py, through the real client."""

	def setUp(self) :
		self._init(before_send=scrub_event, before_breadcrumb=scrub_breadcrumb)
		self.logger = logging.getLogger("sentry_privacy_test")

	def _init(self, **hooks) :
		self.transport = MemoryTransport()
		sentry_sdk.init(
			dsn="https://public@o0.ingest.de.sentry.io/0",
			transport=self.transport,
			data_collection=DATA_COLLECTION,
			default_integrations=False,
			integrations=[LoggingIntegration(breadcrumb_level=logging.WARNING, level=None, event_level=logging.ERROR)],
			**hooks,
		)

	def tearDown(self) :
		sentry_sdk.get_client().close()
		sentry_sdk.init()

	def _payload(self) -> str :
		sentry_sdk.flush()
		return "\n".join(self.transport.envelopes)

	def _raise_with_personal_data_in_locals(self) :
		user_id = 987654321
		date_of_birth = DOB
		entry = {"name" : USERNAME, "reason" : REASON}
		raise ValueError(f"could not verify {user_id}")

	def test_no_personal_data_in_an_error_event(self) :
		self.logger.info(f"{USERNAME} verified with dob {DOB}")        # INFO: no breadcrumb at all
		self.logger.warning(f"Retrying ID check, reason: {REASON}")    # WARNING: scrubbed breadcrumb
		try :
			self._raise_with_personal_data_in_locals()
		except ValueError as error :
			with sentry_sdk.new_scope() as scope :
				scope.set_user({"id" : 1, "username" : USERNAME})
				sentry_sdk.capture_exception(error)

		payload = self._payload()
		self.assertIn("ValueError", payload, "the event itself must still arrive")
		self.assertIn("987654321", payload, "ids stay, so the event can still be traced")
		for value in (REASON_MARKER, DOB, USERNAME) :
			self.assertNotIn(value, payload)

	def test_data_collection_alone_filters_frame_variables(self) :
		"""Layer 1 without the scrub_event backstop: the SDK itself must drop the values of unsafe locals."""
		sentry_sdk.get_client().close()
		self._init()
		try :
			self._raise_with_personal_data_in_locals()
		except ValueError as error :
			sentry_sdk.capture_exception(error)

		payload = self._payload()
		self.assertIn("date_of_birth", payload, "variable names are kept")
		self.assertIn("987654321", payload, "safe values are kept")
		for value in (REASON_MARKER, DOB, USERNAME) :
			self.assertNotIn(value, payload)


if __name__ == "__main__" :
	unittest.main()
