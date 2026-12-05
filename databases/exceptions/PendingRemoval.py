class PendingRemoval(Exception) :
	"""Raised when staff try to store a date of birth for a user with a pending GDPR removal."""

	# What staff see when an approval is refused. Only the member can cancel their own removal: storing
	# their date of birth on staff's say-so would silently undo an erasure request they made.
	STAFF_MESSAGE = ("{user} has asked AgeVerifier to delete their data, so staff can't approve or verify "
	                 "them. They can cancel the removal themselves by starting verification again.")

	def __init__(self, user_id: int) :
		self.user_id = user_id
		super().__init__(f"User {user_id} has a pending GDPR removal")

	def staff_message(self, mention: str) -> str :
		return self.STAFF_MESSAGE.format(user=mention)
