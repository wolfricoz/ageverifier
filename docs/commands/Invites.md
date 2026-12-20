---
layout: default
title: Invites
parent: Commands
nav_order: 6
---

<h1>Invites</h1>
<h6>version: 4.0: Easier setup and clearer errors</h6>
<h6>Documentation automatically generated from docstrings.</h6>

Commands to clean up unused invites. Requires 'Manage Server' permissions.


### `cleanup`

**Usage:** `/invites cleanup <days> <only_left>`

> Lists the invites nobody uses and deletes them once you confirm. An invite counts as unused when it is older
than `days` and was never used, or hasn't been used for `days` days.

Never deleted: invites kept with `/invites keep`, invites made by members with an invite exempt role
(`/config roles key:invite_exempt_role`), AgeVerifier's own invite and the vanity URL.

**Permissions:**
- Requires `Manage Server` permission, for you and for AgeVerifier.

---

### `keep`

**Usage:** `/invites keep <code>`

> Marks an invite so the invite cleanup never deletes it, for example a permanent invite on your website.

**Permissions:**
- Requires `Manage Server` permission.

---

### `unkeep`

**Usage:** `/invites unkeep <code>`

> Undoes `/invites keep`, so the invite cleanup can delete the invite again once it goes unused.

**Permissions:**
- Requires `Manage Server` permission.

---

### `auto`

**Usage:** `/invites auto <days>`

> Runs the invite cleanup once a day with this threshold, without asking. Every run that deletes
something is logged in the invite log. Set `days` to 0 to turn it off.

**Permissions:**
- Requires `Manage Server` permission.
- Premium only.

---

### `status`

**Usage:** `/invites status`

> Shows whether the scheduled cleanup is on, which roles are exempt and which invites are kept.

**Permissions:**
- Requires `Manage Server` permission.

---

