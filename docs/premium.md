---
layout: default
title: Premium
nav_order: 9
---

<!--suppress HtmlDeprecatedAttribute -->
<h1 align="center">Premium</h1>

AgeVerifier's core age-verification system is **free** — welcoming members, date-of-birth verification, role assignment,
lobby cleanup, logging, and more all work at no cost. **Premium** unlocks a set of advanced features for servers that
want extra security and automation.

New subscribers get a **31-day free trial**, once per Discord account.

<p align="center"><strong><a href="https://strykerdevelopment.com">Start your free trial on the dashboard →</a></strong></p>

---

## What premium unlocks

| Feature                                  | What it does                                                                                                                                                                                                                                                                      |
|------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Verification Page**                    | Your own fully customizable web verification page — upload images, set colors, add an intro, and display your rules in style. (Website verification itself is free.)                                                                                                                       |
| **Automated lobby cleanup & kicking**    | Automatically remove (and optionally kick) members who sit unverified in the lobby, using *Clean Lobby Days* and *Kick on Cleanup*.                                                                                                                                               |
| **Reverification**                       | Ask existing members to verify again to access restricted areas (e.g. NSFW), including the reverification roles and the reverify log channel. See the [Reverify reference](commands/Reverify.html).                                                                               |
| **Exit Survey**                          | Automatically DM departing members a feedback survey.                                                                                                                                                                                                                             |
| **Leave Message**                        | Post a notification to a channel whenever a member leaves the server.                                                                                                                                                                                                             |
| **Join Requirements (gatekeeping)**      | Screen new members as they join — account age, avatar, mutual servers, bot detection, ban records, and online-presence checks — and automatically log, kick or temporarily quarantine those who fail. See [Configuration → Join Requirements](configuration.html#join-requirements-gatekeeping--premium). |
| **Advanced verification modes**          | ID Verification and Basic + ID. (Basic and Website verification are free.)                                                                                                                                                                                                        |
| **Verification reminder**                | DM members their link when they open the website verification page but don't finish. See [Configuration → Verification Reminder](configuration.html#verification-reminder). |
| **Daily invite cleanup** (`/invites auto`) | Delete invites nobody uses, every day. Running `/invites cleanup` yourself is free. |
| **Verification button label**            | Change the text on the verification button. |
| **Verification funnel** (`/stats verification`) | See how many members open the website verification page, finish it, or leave it unfinished, over the last 90 days or less. See the [Stats reference](commands/stats.html). |
| **Manual ID requests** (`/idcheck send`) | Send a member a direct request to provide ID for a manual check.                                                                                                                                                                                                                  |

The verification methods themselves are compared on the [Verification Methods](verification-methods.html) page.

> AgeVerifier's premium lineup keeps growing — you can even **suggest your own premium features**, with more coming
> soon.

---

## Why do premium features exist?

AgeVerifier is free to use, and running it isn't. Premium exists to keep the bot healthy and sustainable for everyone:

- **It covers the bot's hosting costs** — keeping AgeVerifier online, fast, and available around the clock.
- **Some commands and features use more resources** than others, and premium helps offset that heavier load.

In short, premium keeps the free core running well for every server while funding the more demanding features for those who want them.

---

## How to get premium

Premium is purchased through the **web dashboard**:

1. Go to the [dashboard](https://strykerdevelopment.com) and sign in with Discord.
2. Select the server you want to upgrade.
3. Choose premium and follow the checkout steps. Current plans and pricing are shown there. The free trial is applied at
   checkout if you haven't used it yet.

In Discord, `/premium` takes you to your server's own premium page. It needs `Manage Server`; the dashboard needs
`Administrator`.

Premium applies **per server**, and it's active for the duration of your subscription. Once it's active, the premium
features above become available immediately — no re-inviting the bot required.

You can also buy it in the bot's Discord store, when `/premium` shows a buy button for it. Both ways give the same
premium, in all our bots. Whoever bought premium in Discord manages it there, under **User Settings > Subscriptions**.

> **Tip:** run `/premium` at any time to see your server's status, when the current period ends, and which premium
> features you haven't turned on yet.

---

## Frequently asked

**Is the free version limited or trial-based?**
No. The core verification system is fully functional for free, with no time limit. Premium is purely additive.

**Is there a free trial of premium?**
Yes, 31 days, once per Discord account. It covers the server you start it for.

**Can I turn off the premium suggestions?**
Yes. Staff sometimes see a short suggestion after setup or under a command that premium can automate. Turn them off with
`/config toggles` → `PREMIUM_SUGGESTIONS`. Members never see them.

**What happens when premium expires?**
Premium-only features stop working, but your core setup and all your other settings keep running exactly as before.
Re-subscribing re-enables them.

**Do my members need premium?**
No — premium is bought by the server, and it affects the whole server. Members never pay anything.

---

Need help choosing? Ask in the [support server](https://discord.gg/twbegvvarY).
