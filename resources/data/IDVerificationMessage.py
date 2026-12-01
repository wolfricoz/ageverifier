import discord

from classes.templating import fit, id_note_context, member_context, render, stored_message
from databases.transactions.ConfigData import ConfigData
from resources.data.config_variables import MAX_ID_INSTRUCTIONS_LENGTH, MAX_ID_NOTE_CODE_LENGTH


def get_server_instructions(member: discord.abc.User, guild: discord.Guild) -> str | None :
	"""The server's id_verification_message with its placeholders filled in, trimmed so the embed stays under
	Discord's limit, or None when unset."""
	instructions = ConfigData().get_key_or_none(guild.id, "id_verification_message")
	if not isinstance(instructions, str) or not instructions.strip() :
		return None
	return fit(render(instructions.strip(), member_context(member, guild, dm=True)), MAX_ID_INSTRUCTIONS_LENGTH)


def get_note_code(member: discord.abc.User, guild: discord.Guild) -> str :
	"""What the member writes on the note next to their ID (id_note_code, default `{server_word}{year}`). It is shown
	in inline code, so backticks and line breaks are taken out."""
	code = render(stored_message(guild.id, "id_note_code"), id_note_context(member, guild))
	code = " ".join(code.replace("`", "").split())[:MAX_ID_NOTE_CODE_LENGTH]
	return code or render("{server_word}{year}", id_note_context(member, guild))


def create_message(interaction: discord.Interaction, min_age, user_init=False, member: discord.abc.User = None) :
	"""The ID verification DM. member is who gets it: the one who clicked, unless staff requested it for them."""
	member = member or interaction.user
	# Header
	message = "## Age Verification\n"
	message += "Hi, to verify your age we'd like to request you to ID.\n\n"

	# Logic: user_init means they clicked it. Else means there was a discrepancy.
	if user_init :
		message += (
			"**Why do I have to ID?**\n"
			"You are seeing this because you requested to verify your identity using ID. "
			"Please follow the prompts below to complete the secure verification system and unlock the rest of the server.\n"
		)
		# Note/Decline Section
		message += (
			"\nIf you feel uncomfortable you may press the decline button to do so; "
			"you can choose another way to verify in the lobby or reach out to the server's staff.\n\n"
		)
	else :
		message += (
			"**Why do I have to ID?**\n"
			f"There has been a discrepancy with your date of birth and/or age which we feel requires additional verification, "
			f"this is to verify that you are above the age minimum age of the server ({min_age}).\n"
		)
		# Note/Decline Section
		message += (
			"\nIf you feel uncomfortable you may press the decline button to do so; "
			"however we reserve the right to decline you access to our server.\n\n"
		)



	# Instructions Section
	message += (
		"### Instructions\n"
		f"* **Black out everything except your date of birth**\n"
		f"* Include a note with `{get_note_code(member, interaction.guild)}` and your username written on it.\n"
		f"* **__After verification please remove your ID.__**\n"
		f"* After staff verifies your date of birth, the bot will remove all traces of your ID from its system.\n\n"
	)
	# The server's own instructions come after the bot's, so they can add to them but the privacy promises
	# below always stay in the message.
	if server_instructions := get_server_instructions(member, interaction.guild) :
		message += f"### Instructions from {interaction.guild.name}\n{server_instructions}\n\n"
	message += (
		"**__We may retain your blacked out ID for a maximum of 7 days for the server to complete this verification. "
		"Your ID is strictly used for verification purposes only__**\n\n"
		"If you verify successfully, you will be granted access to the server and you will not need to ID again "
		"for any servers using AgeVerifier."
	)

	return message