from enum import StrEnum

DEFAULT_VERIFICATION_BUTTON_LABEL = "Start Age Verification!"
# Discord rejects the whole message when a button label is longer than this.
MAX_BUTTON_LABEL_LENGTH = 80

GDPR_REMOVAL_GRACE_DAYS = 30

# The member's ID image waits for review in AgeVerifier's DM to them for at most this long
# (classes.verification.idmessages); the DM and the privacy policy both promise it.
ID_MESSAGE_RETENTION_DAYS = 7

# The weekly developer stats report (classes.support.weeklyreport) posts on Sundays at this hour, UTC.
WEEKLY_REPORT_HOUR = 12
REPORT_TOP_SERVERS = 5

# A server that removes the bot within QUICK_LEAVE_DAYS of adding it, after using at least QUICK_LEAVE_MIN_COMMANDS
# commands, gets its log trail saved to QUICK_LEAVE_DIR (classes.support.quickleaves). The files hold user names
# and ids from the logs, so they are deleted after QUICK_LEAVE_RETENTION_DAYS.
QUICK_LEAVE_DAYS = 7
QUICK_LEAVE_MIN_COMMANDS = 1
QUICK_LEAVE_DIR = "logs/quick_leaves"
QUICK_LEAVE_RETENTION_DAYS = 90

# Premium offers (classes.premium). The trial length has to match trialDays() in the dashboard's SubscriptionController.
PREMIUM_TRIAL_DAYS = 31
# Turns the hints and the setup offer off for a server.
PREMIUM_SUGGESTIONS_KEY = "PREMIUM_SUGGESTIONS"
HINT_INTERVAL_DAYS = 7
SETUP_OFFER_INTERVAL_DAYS = 30
# How far back the weekly report looks for servers that got premium after an offer.
OFFER_CONVERSION_DAYS = 30
OFFER_RETENTION_DAYS = 365

# How long a recorded IP stays useful for correlation. Dynamic addresses have
# rotated well before this, so the digests are cleared here rather than being
# carried for the full 365 day record retention.
IP_RETENTION_DAYS = 30

# Join history is unlinked from the user after 90 days but keeps the lobby-log message id for the lobby cleanup.
# After LOBBY_LOG_RETENTION_DAYS the retention task deletes that message and clears the id, so the row becomes
# anonymous. LOBBY_LOG_DELETES_PER_RUN caps each daily run, so the first run works through the backlog over
# several days instead of firing thousands of deletes at Discord at once.
LOBBY_LOG_RETENTION_DAYS = 365
LOBBY_LOG_DELETES_PER_RUN = 500

# Records of API reads of a decrypted date of birth (databases.current.DobAccessLog) are kept this long.
DOB_ACCESS_LOG_RETENTION_DAYS = 365

# Risk score shown on online verification approvals, see classes.verification.risk.
# Each signal adds its points once; the total is capped at RISK_MAX. A device-only
# alt scores lower than an IP alt because identical phone models can share a
# fingerprint, while an alt matching on both is the strongest signal of all.
RISK_MAX = 100
RISK_VPN_POINTS = 35
RISK_IP_ALT_POINTS = 30
RISK_DEVICE_ALT_POINTS = 20
RISK_IP_AND_DEVICE_ALT_POINTS = 40
# (maximum account age in days, points), checked in order.
RISK_ACCOUNT_AGE_POINTS = ((7, 25), (30, 15), (90, 5))
# Lowest score for each band, highest band first.
RISK_BANDS = ((60, "High", "🔴"), (30, "Medium", "🟡"), (0, "Low", "🟢"))

# Placeholders every editable message can use, filled in by classes.templating. Anything else in braces is left as typed.
MESSAGE_PLACEHOLDERS = {
	"user"         : "The member, as a mention",
	"user_name"    : "The member's username",
	"user_id"      : "The member's Discord id",
	"server"       : "The server's name",
	"member_count" : "How many members the server has",
	"lobby"        : "The lobby channel",
	"min_age"      : "The server's minimum age",
}
# Extra placeholders for id_note_code only.
ID_NOTE_PLACEHOLDERS = {
	"server_word" : "The first word of the server's name",
	"year"        : "The current year",
}

messagechoices = {
	"verification_completed_message" : "The welcome message members get once they are verified, in the verification_completed_channel or by DM. Default: `Welcome to {server} {user}!`",
	"server_join_message"            : "The first message new members see, in the lobby or by DM, with the verify button. Default: `Welcome {user}!`",
	"server_leave_message"           : "The message sent when a member leaves: in the leave log after `name (id) has left!`, or to the member by DM.",
	"verification_button_label"      : "💎 Premium: The text on the verification button itself (max 80 characters).",
	"id_verification_message"        : "Your own instructions, added to the ID verification message members get by DM when they are asked to ID.",
	"website_verification_message"   : "The reply members get when they press the verify button and your server uses website verification.",
	"verification_reminder_message"  : "The DM 💎 premium servers send members who left the website verification unfinished (/config verification_reminder).",
	"id_note_code"                   : "The code members write on the note next to their ID. Default: `{server_word}{year}`.",
}

# The longest message text a server can set. Discord caps a message at 2000 characters, and the bot adds its own
# lines (the privacy notice under the verify button, the "Sent from" line in a DM), so this leaves room for those.
# Rendering can still grow a message ({server} alone can be 100 characters); classes.templating.fit trims it then.
MAX_MESSAGE_LENGTH = 1500
DISCORD_MESSAGE_LIMIT = 2000
# The ID verification DM (resources.data.IDVerificationMessage) is an embed, whose description Discord caps at
# 4096 characters. The bot's own text takes about 1400 of those, so a server's instructions get the rest with room.
MAX_ID_INSTRUCTIONS_LENGTH = 1500
MAX_ID_NOTE_CODE_LENGTH = 50
# Modal length limit per message key; anything not listed gets MAX_MESSAGE_LENGTH.
MESSAGE_LENGTH_LIMITS = {
	"verification_button_label" : 80,
	"id_verification_message"   : MAX_ID_INSTRUCTIONS_LENGTH,
	"id_note_code"              : MAX_ID_NOTE_CODE_LENGTH,
}

# What the bot sends when a server never set the message. Join and verification completed used to put a fixed
# "Welcome …!" in front of the stored text; migration a7c3e9f1d2b4 moved it into the stored text instead.
DEFAULT_MESSAGES = {
	"server_join_message"            : "Welcome {user}! Lobby message not setup, please use `/config messages key:server_join_message action:set` to set it up. You can click the button below to verify!",
	"verification_completed_message" : "Welcome to {server} {user}!",
	"server_leave_message"           : "...",
	"website_verification_message"   : "This server uses our online verification system. Please use the button below to visit our verification page.",
	"verification_reminder_message"  : "You opened the age verification page for **{server}** but didn't finish. Your verification link is still valid, use the button below to pick up where you left off.",
	"id_note_code"                   : "{server_word}{year}",
}
# Written by setup (classes.configsetup.set_messages) for a new server.
SETUP_MESSAGES = {
	"server_join_message"            : "Welcome {user}! Please read the rules in the rules channel and click the verify button below to get started.",
	"verification_completed_message" : "Welcome to {server} {user}! Be sure to get some roles in the roles channel and if you need help be sure to ask the staff!",
	"server_leave_message"           : "Thanks for hanging out with us! 👋",
}


class MessageDestination(StrEnum) :
	"""Where a server's message is sent; CHANNEL when nothing is set."""
	CHANNEL = "CHANNEL"
	DM = "DM"
	BOTH = "BOTH"


# Each message that can go to the member's DMs instead of (or as well as) its channel, and the config key that says
# where it goes. See classes.messagedestination. Manual setup asks for these three messages.
MESSAGE_DESTINATION_KEYS = {
	"server_join_message"            : "SERVER_JOIN_MESSAGE_DESTINATION",
	"verification_completed_message" : "VERIFICATION_COMPLETED_MESSAGE_DESTINATION",
	"server_leave_message"           : "SERVER_LEAVE_MESSAGE_DESTINATION",
}
channelchoices = {
	'invite_log'                     : 'This channel will be used to log invite information',
	'verification_completed_channel' : 'This is your verification_completed_channel channel, where the welcome message will be posted',
	"server_join_channel"            : 'This is your lobby channel, where the lobby welcome message will be posted. This is also where the verification process will start; this is where new users should interact with the bot.',
	"age_log"                        : 'This is the channel where the lobby logs will be posted, this channel has to be hidden from the users; failure to do so will result in the bot leaving.',
	"approval_channel"               : 'This is where the verification approval happens, this channel should be hidden from the users.',
	"verification_failure_log"       : 'This is where failed verification logs will be posted, this channel should be hidden from the users.',
	"reverify_age_log"               : 'This is the channel where the reverification logs will be posted, this channel has to be hidden from the users; failure to do so will result in the bot leaving.',
	'leave_log': "This channel is where the leaves will be logged."
}
rolechoices = {
	"verification_add_role"      : 'These roles will be added to the user after a successful verification',
	"verification_remove_role"   : 'These roles will be removed from the user after a successful verification',
	"return_remove_role"         : "These roles will be removed from the user when running the /lobby returnlobby command.",
	"server_join_role"           : "These roles will be added to the user when they join the server and removed when they verify their age.",
	"auto_update_excluded_roles" : "These roles are excluded from the automated age update system, ensuring the bot does not assign unnecessary roles to users.",
	"reverification_role"        : "These roles are added to the user when they reverify their age.",
	"approval_ping_role"         : "These roles are pinged when a user successfully submits their verification and awaits approval. Not compatible with the automatic mode.",
	"invite_exempt_role"         : "Invites made by members with these roles are never deleted by the invite cleanup (/invites cleanup)."
}

# Verification can't run without these; everything else in channelchoices and rolechoices is optional.
REQUIRED_CHANNEL_KEYS = {"server_join_channel", "approval_channel", "age_log", "verification_failure_log"}
REQUIRED_ROLE_KEYS = {"verification_add_role"}

# What staff see instead of the raw config key, in setup prompts, the permission check and config logs.
CONFIG_TITLES = {
	"invite_log"                     : "Invite log",
	"verification_completed_channel" : "Welcome channel (after verification)",
	"server_join_channel"            : "Lobby channel",
	"age_log"                        : "Lobby log",
	"approval_channel"               : "Approval channel (staff only)",
	"verification_failure_log"       : "Failed verification log",
	"reverify_age_log"               : "Reverification log",
	"leave_log"                      : "Leave log",
	"verification_add_role"          : "Roles given after verification",
	"verification_remove_role"       : "Roles removed after verification",
	"return_remove_role"             : "Roles removed when returning to the lobby",
	"server_join_role"               : "Roles given on join (removed after verification)",
	"auto_update_excluded_roles"     : "Roles excluded from automatic age updates",
	"reverification_role"            : "Roles given after reverification",
	"approval_ping_role"             : "Roles pinged for new approvals",
	"invite_exempt_role"             : "Roles whose invites the invite cleanup keeps",
}


def config_title(key: str) -> str :
	return CONFIG_TITLES.get(key.lower(), key.replace("_", " ").capitalize())


def is_required_key(key: str) -> bool :
	return key.lower() in REQUIRED_CHANNEL_KEYS | REQUIRED_ROLE_KEYS

# Verification choices
VERIFICATION_KEY = "VERIFICATION_METHOD"
REVERIFICATION_KEY = "REVERIFICATION_METHOD"


class VerificationMethods(StrEnum) :
	BASIC = "BASIC"
	IDVERIFY = "IDVERIFY"
	ALL = "ALL"
	WEBSITE = "WEBSITE"

# Verification methods that need premium; the others are free to pick.
PREMIUM_VERIFICATION_METHODS = (VerificationMethods.IDVERIFY, VerificationMethods.ALL)

FAIL_ACTION = "JOIN_FAIL_ACTION"

# The QUARANTINE fail action gives the member this role, and a task in classes.lobby.Quarantine takes it
# off again once QUARANTINE_HOURS have passed since they joined (checked every 10 minutes).
QUARANTINE_ROLE_KEY = "QUARANTINE_ROLE"
QUARANTINE_HOURS_KEY = "QUARANTINE_HOURS"
DEFAULT_QUARANTINE_HOURS = 24
MAX_QUARANTINE_HOURS = 30 * 24

class JoinRequirementsToggles(StrEnum) :
	ACCOUNT_AGE = "ACCOUNT_AGE"
	HAS_AVATAR = "HAS_AVATAR"
	MUTUAL_GUILDS = "MUTUAL_GUILDS"
	IS_BOT = "IS_BOT"
	HAS_BANS = "HAS_BANS"
	REQUIRE_ACTIVE_PRESENCE = "REQUIRE_ACTIVE_PRESENCE"
	FILTER_WEB_ONLY_ACCOUNTS = "FILTER_WEB_ONLY_ACCOUNTS"



# Staff notes on a member (classes.membernotes). Notes are capped so a handful fits in one
# 1024 character embed field; the approval message shows the newest few.
MAX_NOTE_LENGTH = 500
APPROVAL_NOTES_SHOWN = 3

# Denial reason presets (classes.denialreasons): staff pick one in the approval message's deny flow
# and the member gets the preset's message by DM. A select menu holds at most 25 options and one
# is kept for a one-off custom reason. Labels double as select option labels, which Discord caps
# at 100 characters; messages leave room for the DM's header and footer under the 2000 limit.
MAX_DENIAL_REASONS = 24
MAX_DENIAL_LABEL_LENGTH = 100
MAX_DENIAL_MESSAGE_LENGTH = 1500
# A server that has no presets gets these, see DenialReasonTransactions.get_for_guild.
# {user} and {server} in a message are replaced with the member's mention and the server name.
DEFAULT_DENIAL_REASONS = (
	("Age and date of birth don't match",
	 "The age you entered doesn't match your date of birth. Please check both and submit your verification again, "
	 "with your date of birth as mm/dd/yyyy."),
	("Invalid date of birth",
	 "The date of birth you entered isn't a valid date. Please submit your verification again and write your date "
	 "of birth as mm/dd/yyyy, for example 01/31/2000."),
	("Inappropriate profile",
	 "Your profile has content that isn't allowed here, such as an NSFW avatar, name, bio, status, banner or "
	 "pronouns. Please update your profile and then submit your verification again."),
	("Suspected alternate account",
	 "Your account looks linked to another account in {server}. If you believe this is a mistake, please contact "
	 "the server's staff."),
	("Contact staff",
	 "Your verification needs a closer look. Please contact the staff of {server} for the next steps."),
)

lobby_approval_toggles = {
	'picture_large'         : 'Show large profile picture in approval modal',
	'picture_small'         : 'Show small profile picture (hides large)',
	'bans'                  : 'Display user’s ban records before approving',
	'joined_at'             : 'Show when user joined this server',
	'created_at'            : 'Show when the account was created',
	'legacy_message'        : 'Use the old approval message style',
	'user_id'               : 'Show the user id of the account',
	'show_previous_servers' : 'Show previous servers',
	'risk_score'            : 'Show the risk score on online verifications',
	'staff_notes'           : 'Show staff notes on the member (/notes)',
	'debug'                 : 'shows debug approval message'
}

# Abandoned online verification reminder (premium). 0 or unset disables it.
VERIFICATION_REMINDER_KEY = "VERIFICATION_REMINDER_MINUTES"
# Also how far back the reminder looks, so links opened before this are never reminded.
MAX_VERIFICATION_REMINDER_MINUTES = 7 * 24 * 60

# Invite cleanup (classes.invitecleanup). An invite counts as unused when it was never used and is older than the
# threshold, or when its use count hasn't gone up for that long. The scheduled cleanup (premium) runs once a day
# with the server's INVITE_CLEANUP_DAYS; 0 or unset turns it off.
INVITE_CLEANUP_DAYS_KEY = "INVITE_CLEANUP_DAYS"
INVITE_EXEMPT_ROLE_KEY = "INVITE_EXEMPT_ROLE"
DEFAULT_INVITE_CLEANUP_DAYS = 30
# The scheduled cleanup runs at this hour, UTC.
INVITE_CLEANUP_HOUR = 4
MIN_INVITE_CLEANUP_DAYS = 7
MAX_INVITE_CLEANUP_DAYS = 365
# How many invites the preview and the log list by name; the rest is a count.
INVITE_CLEANUP_LISTED = 15

int_options = {
	'CLEAN_LOBBY_DAYS' : 'Inactive member cleanup threshold from the lobby (days).',
	'MINIMUM_ACCOUNT_AGE' : 'The minimum required account age in days',
	VERIFICATION_REMINDER_KEY : '💎 Premium: Message members who opened the online verification page but did not finish after this many minutes (0 disables).'
}

available_toggles = ["SEND_JOIN_MESSAGE", "SEND_VERIFICATION_COMPLETED_MESSAGE",
                     "AUTOMATIC_VERIFICATION",
                     "AUTOKICK_UNDERAGED_USERS", "AUTOKICK_ON_DISCREPANCY", "AUTO_UPDATE_AGE_ROLES", "PING_OWNER_ON_FAILURE", "SURVEY",
                     "LOG_CONFIG_CHANGES", "CLEANUP_MESSAGES", "SEND_LEAVE_MESSAGE", "KICK_ON_CLEAN", "VPN_FLAG_ONLY",
                     PREMIUM_SUGGESTIONS_KEY]
enabled_toggles = ["SEND_VERIFICATION_COMPLETED_MESSAGE", "SEND_JOIN_MESSAGE", 'BANS', 'JOINED_AT', 'CREATED_AT',
                   'USER_ID', 'PICTURE_SMALL',
                   "LOG_CONFIG_CHANGES", "CLEANUP_MESSAGES", "KICK_ON_CLEAN", 'STAFF_NOTES',
                   PREMIUM_SUGGESTIONS_KEY]
