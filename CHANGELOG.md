# Changelog

## Unreleased

### Added
- **Send messages to DMs.** The join, verification completed and leave messages can each go to their channel (the default), the member's DMs, or both, with `/config message_destination` or the **Send to** picker on each message on the dashboard. A DM ends with a "Sent from *server*" line. A join message sent by DM links to the lobby, where `/lobby button` provides the verify button, and falls back to the lobby when the member's DMs are closed. A leave message sent by DM still leaves a line in the leave log (`classes/messagedestination.py`).
- **Placeholders in every message.** Join, verification completed, leave, the new messages below and denial reasons all take `{user}`, `{user_name}`, `{user_id}`, `{server}`, `{member_count}`, `{lobby}` and `{min_age}`, filled in by one shared renderer (`classes/templating.py`). Anything else in braces is left as typed.
- **More messages to edit.** `id_verification_message` adds the server's own instructions to the ID verification DM (under AgeVerifier's own instructions and above the ID retention notice), `id_note_code` changes the code members write next to their ID (default `{server_word}{year}`), `website_verification_message` changes the reply to the verify button in website mode, and `verification_reminder_message` changes the 💎 premium reminder DM. All are in `/config messages` and on the dashboard.
- **Messages page on the dashboard** shows one card per message, with its text, clickable placeholders, its on/off switch, where it goes, a reset to the default, and a live preview that includes the lines the bot adds itself.
- **`VERIFICATION_BUTTON_LABEL` 💎 premium setting.** Lets a server change the text on the verification button (`/config messages key:verification_button_label`, or the Messages page on the dashboard). Unset, non-premium, or blank values keep the current `Start Age Verification!` label; values are capped at Discord's 80 character button limit.
- **Alt detection by IP and device.** Website verifications now list **Potential Alts** on the approval card: other accounts that verified from the same IP address or the same browser and device in the last 30 days, each labelled `IP`, `device` or `IP + device`. Addresses and device fingerprints are stored as keyed one-way hashes and cleared after 30 days (`classes/alts.py`).
- **Risk score.** Website verifications (date of birth and ID) show one **Risk Score** out of 100 on the approval card, built from VPN/proxy use, the strongest alt match and Discord account age, with the reasons listed and a Low/Medium/High band. On by default; hide it with the new `risk_score` option of `/config approval_toggles` (`classes/verification/risk.py`).
- **Abandoned verification reminder 💎 premium.** `/config verification_reminder minutes:<n>` DMs members their verification link once when they opened the website verification page but didn't finish within `n` minutes (up to 7 days, `0` turns it off). Members who left or were verified another way are skipped. The dashboard reports page opens through the new `POST /age/opened/{guild_id}/{user_id}` endpoint.
- **Website verification funnel 💎 premium.** `/stats verification days:<n>` shows how many verification links the server created in the last `n` days (default 30, up to 90), how many members opened the page, how many finished, and how many left it unfinished, plus how many came back after the abandoned link reminder. Needs `Manage Server`.
- **Support module.** `/support help`, `feedback`, `bug`, `report`, `suggest` and `info` open a ticket in the support server; staff replies are sent back to the member by DM.
- **Withdraw consent on ID submissions.** New ID submissions get a *Withdraw consent and delete my ID* button that deletes the image straight away and closes the staff review. It doesn't clear an ID check staff placed on the member.
- **Quarantine Role join fail action.** Members who fail a join requirement can now get a quarantine role for a set number of hours instead of being kicked. Pick *Quarantine Role* with `/joinguard action` and set the role and duration (default 24 hours, up to 720) with `/joinguard quarantine`, or do both on the dashboard's Join Guard page. A task every 10 minutes takes the role off once that time has passed since the member joined (`classes/lobby/Quarantine.py`).
- **Staff notes.** `/notes add`, `/notes list` and `/notes remove` keep notes on a member for your server's staff. Notes survive the member leaving and rejoining, and the newest three show as **Staff Notes** on the approval message (hide them with the new `staff_notes` option of `/config approval_toggles`). Notes are never shown to other servers and are deleted with the member's record, on a GDPR removal or after a year of inactivity. `/gdpr data` tells members how many notes exist and that the content is available through a support ticket. Needs `Manage Messages`.
- **Permission check on the dashboard.** The Channels page on the web dashboard now shows AgeVerifier's own permission check: each configured channel says what it's missing, and the roles it can't assign are listed with the fix steps. It is worded the same as the embeds `/config permissioncheck` posts, and it comes from the new `GET /config/{guild_id}/permissions` endpoint (`ConfigSetup.audit_permissions`).
- **Deny button with denial reasons.** The approval message has a new **Deny** button. Staff pick one of the server's denial reasons, or write a one-off custom reason, and the member gets a DM saying what went wrong and what to do next. Members with closed DMs are skipped, and the approval message records the reason, who denied and whether the member was told. Servers start with five default reasons; `/config denial_reasons` lists, adds, edits, removes and resets them (up to 24, `{user}` and `{server}` placeholders). Needs `Manage Roles` to deny and `Manage Server` to edit the reasons (`classes/denialreasons.py`).
- **Invite cleanup.** `/invites cleanup` lists the server's unused invites and deletes them once staff confirm. An invite counts as unused when it is older than the threshold (default 30 days, 7 to 365) and was never used, or its use count hasn't gone up for that long; `only_left` limits it to invites made by people who left. Never deleted: invites kept with `/invites keep` (undone with `/invites unkeep`), invites made by members with an `invite_exempt_role` (`/config roles`), AgeVerifier's own invite and the vanity URL. Every cleanup is logged in the invite log, or the approval channel when there is none, and the audit log reason names who ran it. 💎 Premium servers can run it every day with `/invites auto days:<n>` (`0` turns it off). `/invites status` shows the settings and kept invites. The 10-minute invite refresh now records each invite's use count in the new `invite_usage` table, which holds no member data. Needs `Manage Server` (`classes/invitecleanup.py`).
- **top.gg listing.** The bot posts its server and shard count to top.gg every hour, and `/support info` has a **Vote on top.gg** button. Both are off until `TOPGG_TOKEN` is set (`classes/topgg.py`).

### Changed
- **Messages are sent exactly as written.** The join and verification completed messages no longer get a fixed `Welcome {user}!` / `Welcome to {server name} {user}!` in front; migration `a7c3e9f1d2b4` adds that opening to every stored message once, so members see the same text as before, and servers can now change or drop it.
- **`DM_VERIFICATION_COMPLETED_MESSAGE` is replaced by the Both destination.** The same migration turns the toggle into `VERIFICATION_COMPLETED_MESSAGE_DESTINATION`: BOTH where the channel message was on as well, DM (with the message switched on) where it was a DM-only welcome. The toggle is gone from `/config toggles` and the dashboard's Modules page.
- **Messages are capped at 1500 characters** in `/config messages`, manual setup and the dashboard (which allowed 4000), and the bot trims a message that grows past Discord's 2000 characters once its placeholders are filled in. Longer messages used to be split, which repeated the verify button on every part.
- **Manual setup** asks only for the join, verification completed and leave messages, and lists the placeholders.
- **Setup picks the verification mode.** `/config setup` **manual** (and the onboarding *Manual Setup* button) now starts by asking for **Website** (recommended) or **Basic** verification; Skip keeps the current method. **Auto** setup, from Discord or the dashboard, always sets **Website** verification, also when the server had picked another method.
- **Website verification is free.** It no longer needs premium, and it stays the default for new servers.
- **Premium applies straight away.** A purchase on the dashboard now unlocks premium right after the dashboard sends it, instead of at the next 10-minute reload, and premium ends at its exact expiry. A refund or an immediate cancellation ends premium too. Both the dashboard's push (`PUT /premium/update`) and the hourly pull write all premium dates in one go and only touch servers whose date changed (`ServerTransactions.set_premium_bulk`).
- **ID images are deleted after 7 days.** An hourly task now deletes ID images that are older than 7 days and closes their staff review, so an ID that was never reviewed no longer stays in the member's DMs.
- **Docs generator** also skips commands behind DevTools' `@check_access()` developer check (such as `/dev stats_report`), not only `@commands.is_owner()` ones.
- **Internal:** `update.sh` checks `.env` before the migration (`scripts/check_env.py`). At a terminal it explains each missing setting and offers to add it; from cron it lists them. It only stops the update when a setting the bot can't start without is missing, and the next run then picks the update up again. `.env.example` now describes every setting.
- **Internal:** a weekly developer stats report posts on Sundays (`/dev stats_report` posts it on demand), and the RMRbot approvals and advertisements tables moved into this repo's migrations.

### Fixed
- **Lobby cleanup kicked members who had just rejoined.** The automatic cleanup judged inactivity by the age of the lobby message that mentions a member, so someone who left and came back was kicked on the welcome message from their first join, sometimes a day after rejoining. It now only kicks members who joined before the cleanup cutoff and are still in the server, and only those get the removal DM; the stale message is still removed (`classes/lobby/Clean.py`).
- **Removing a config value** (`/config messages … action:Remove`, clearing a channel or role in manual setup) looked the key up in lower case while it is stored in upper case, so nothing was removed, and the bot kept using its cached value even when a row was removed. Both are fixed in `ConfigTransactions.config_unique_remove`.
- **Website verification link reuse.** Pressing the verify button again now hands back the member's unfinished link instead of creating a new one every time.
- **Website verification link ownership.** A website verification submitted on a link that belongs to another member or server is rejected before anything is processed: no verification runs, no ID is sent to staff, and the link stays open for its owner.
- **Approval ping role check** failed to resolve the role and reported "Unable to retrieve role" for a role that exists.
- **`/stats verification` counted finished links as never opened** when the dashboard hadn't reported the page load. A verified link now counts as opened, also for links verified before this fix.
- **Permission check fix steps** now match what the check found. An unset channel or role points to `/config channels` or `/config roles`, and a deleted role is named as such, instead of every failure being sent to the permission settings. The dashboard's Channels page shows the same steps.
- **Missing permissions during verification** showed members "failed to validate your date of birth due to an unknown error" when the bot couldn't post the approval message. Staff now get a permission notice, and the member is told their verification couldn't reach the staff.
- **Optional settings that stopped the start-up.** An empty or wrong `LOG_FLUSH_INTERVAL` or `LOG_BUFFER_CAPACITY`, or a wrong `AUDIT`, no longer keeps the bot from starting. `OLDLOBBY` is no longer needed; nothing used it.
- **Sentry errors** in config channel lookups (deleted channels retried until the queue timeout), invite logging, lobby flows, `dob_to_age` with `-` and `.` separators, the ID submit button timing out, already-deleted messages and permission notices.

### Privacy
- **Dates of birth are kept out of the logs.** `dob` options are redacted in the slash-command log, which is also sent to Sentry.
- **Members waiting on a GDPR removal** no longer show up as IP or device alts during the 30 day grace period.
- **`/gdpr data` is a complete copy.** The DM now says whether an IP address or device hash is stored and when, and how many other accounts match by IP, device or both, without naming them. The attached file adds those matches, the user blacklist, the AgeVerifier staff role, servers the member owns, the ID verification request message and every logged message with the member's age. The DM is kept under Discord's 2000 characters (`classes/gdpr_export.py`).

### Documentation
- **Privacy policy** covers the 4.0 online verification data: device fingerprints, VPN and proxy checks, verification page progress, website request and security logs, how ID images are handled during review, and the withdraw button.
- **Configuration Guide:** the Verification Reminder, the Risk Score approval option, and a staff guide to reading the Risk Score and Potential Alts fields. **Verification Methods** describes them under Website verification.
- Regenerated the Config command page with `verification_reminder`.

## 2026-07-10

### Added
- **Cross-server ID awareness.** AgeVerifier now notifies your servers when an ID check is created for a member in another server, and when a member successfully ID-verifies in another server (new `classes/verification/inform.py`).
- **`AUTOKICK_ON_DISCREPANCY` toggle.** Automatically kicks a member when the age they enter doesn't match the date of birth they provided during verification, with an appeal message.
- **`/whitelist apply` requirements.** The application command now runs automated eligibility checks: active premium, 100+ members, 6+ months old, server-wide 2FA required, and Community server enabled.

### Changed
- **Whitelisting requirements overhauled.** Split into automatic checks (run on apply) and manual review, and removed the one-time $5 service fee.
- **Versioning bump.**
- **Docs generator (`docsGenerator.py`)** now skips background event listeners and developer/owner-only commands, and no longer leaks the internal discord.py Cog base docstring into the public command pages.
- **Improved cog/command docstrings** for the General cog, the Surveys leave-survey listener, and the developer `cache` command.

### Fixed
- **IDSubmit button** fixes and related verification-transaction handling.

### Documentation
- **New pages:** Getting Started, Verifying Your Age (member-facing), Verification Methods, Web Dashboard, Premium, FAQ & Troubleshooting, Permissions Guide, and an in-depth Configuration Guide.
- **Premium/free reconciliation** across the config guide to match the dashboard (Reverify log channel, reverification roles, automated lobby cleanup & kicking, leave message, and survey are premium).
- **Navigation cleanup:** renumbered all doc pages into a single consistent order with no collisions.
- **Homepage updates:** corrected the dashboard link (strykerdevelopment.com), added the support-server link and a Getting Started pointer.
- Regenerated/cleaned the affected auto-generated command pages (Config, General, Surveys) to drop dev-only/legacy entries and background events.
