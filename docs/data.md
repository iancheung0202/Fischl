# Where data lives

Fischl uses two databases.

- **Firebase Realtime Database** holds settings and most feature data. BrawlKit uses the same Firebase database, and the bots that load `shared/` read and write the `shared/` paths in their own.
- **Postgres** (database `db`) holds the chat minigames, the website's expeditions, and every system listed under [Moved to Postgres](#moved-to-postgres).

## Firebase paths by system

| System | Top-level paths |
|---|---|
| Partnership | `Partner` (BrawlKit reads this too) |
| Activity service | `Ian Activity` |
| Status and heartbeat | `Bot Status`, `Uptime` (the website reads both straight from the browser) |
| Boosters (`shared/`) | `Booster Role` |
| Tickets (`shared/`) | `Tickets`, `Ticket Panels`, `Ticket Blacklist`, `Ticket Closing Messages`, `Ticket Instructions`, `Ticket Snippets`, `Tickets Cooldown` |
| Welcome (`shared/`) | `Welcome`, `Welcome Content`, `WelcomeV2` |
| Embeds (`shared/`) | `Embed Templates` |

### What is under `Partner`

BrawlKit reads the same path, so no key, type or meaning here may change. `/partner settings` writes exactly what the old `/partner` commands wrote. Each part is keyed by the server ID.

| Path | Keys |
|---|---|
| `Partner/config/<server>` | `request_channel`, `panel_channel`, `log_channel`, `partner_role` (numbers), `partner_manager_role_id` (the role ID as text, `""` for none), `user_cooldown` (seconds), `enabled` (`true`, written when turned on and never read), `embed/header` and `embed/footer` (`title`, `description`, `color` as a hex text, `thumbnail`, `image`, each left out when empty). A server is on when this record exists; Turn Off deletes it. |
| `Partner/panels/<server>` | `channel_id` and `message_ids` (a list). Panels posted by the old `/partner setup` have one `message_id` instead; both are read. |
| `Partner/categories/<server>/<group name>` | `title`, `color` (hex text), `prefix`, `suffix`, `thumbnail` (left out when there is none), `created_at` (seconds, a decimal number) |
| `Partner/partners/<server>/<push key>` | `name`, `invite` (an invite code, or a bot's application ID in digits), `member_count` (a number, or `"N/A"` for a bot), `staff_id`, `created_at` (whole seconds), `category` (the group name) |
| `Partner/Blacklist/<server>/<blacklisted server ID>` | `true` |
| `Partner/Cooldown/<server>/<member ID>` | When the member last sent a request, in seconds |

## Moved to Postgres

Each system keeps its tables and queries in one store file. `scripts/firebase_to_postgres.py` copied the data in one go, checked every row against Firebase, and refuses to run again once the tables hold data. What it read is saved next to the old files, outside the repo, on the server. The Firebase paths were left as they were on the day of the move and are no longer read or written.

**Turn On** in `/tag settings` and in `/vanity settings` only switch a server on; they expect the settings Fischl Vanity saved to be in Postgres already. A server with saved settings and no row in `tag_enabled` or `vanity_enabled` shows in its panel as turned off with those settings. Anything Fischl Vanity writes to the old Firebase paths after the move is not picked up.

| System | Store | Tables | Old Firebase paths |
|---|---|---|---|
| Tag roles | `commands/Tag/tagStore.py` | `tag_enabled`, `tag_roles`, `tag_thanks`, `tag_thanks_cooldown` | `Tag Roles`, `Tag Thanks`, `Tag Thanks Message`, `Tag Thanks Cooldown`, and the file `commands/Tag/tagEnabledGuilds.py` |
| Vanity roles | `commands/Vanity/vanityStore.py` | `vanity_enabled`, `vanity_roles`, `vanity_thanks`, `vanity_thanks_cooldown` | `Vanity Roles`, `Vanity Thanks`, `Vanity Thanks Message`, `Vanity User`, and the file `commands/Vanity/enabledGuilds.py` |
| Sticky messages | `commands/Sticky/stickyStore.py` | `sticky_enabled`, `sticky_messages` | `Sticky Messages`, and the file `commands/Sticky/enabledChannels.py` |
| Topics | `commands/Utility/topicStore.py` | `topics` | `Topics` |
| Birthday | `commands/Birthday/birthdayStore.py` | `birthdays`, `birthday_servers` | `Birthday`, `Birthday System` (its `Server Name` field was never read and is not copied) |
| Co-op | `commands/CoOp/coOpStore.py` | `coop_servers`, `coop_panels`, `coop_uids` | `Co-Op` (its `Server Name` field was never read and is not copied), `Co-Op Sticky Panel`, `Co-Op-UID` |
| Reputation | `commands/CoOp/reputationStore.py` | `reputation_servers`, `reputation_roles`, `reputation_points` | `Global Reps System` (a reward keyed by a name, not a role id, could never be given and is not copied), `Global Reps` |
| Weekly leaderboard (Meropide Bulletin) | `commands/Custom/winnerStore.py` | `weekly_winners` | `Weekly Leaderboard` |

## Usage numbers

`cogs/metrics.py` counts what the bot does and serves the numbers to Prometheus on port 9091; Grafana draws them. A feature reports its work with `bot.dispatch("usage", feature, kind, guild_id, user_id)` and the metrics cog listens, so a bot that loads `shared/` without that cog counts nothing. The member is left out when nobody caused it, as with a welcome.

| Number | Split by | Counts |
|---|---|---|
| `commands_total` | `command` (full name, such as `birthday settings`), `status` (`ok`, `failed`) | Slash and menu commands. Every slash command starts at 0 when the bot starts |
| `command_seconds` | `command` | Seconds from a command being used to it finishing |
| `guild_commands_total` | `guild_id`, `guild` (its name) | Commands in each server |
| `interactions_total` | `kind` (`command`, `button`, `menu`, `form`, `autocomplete`) | Everything a member presses or sends |
| `feature_events_total` | `feature`, `kind` | `ticket` `opened` and `closed`, `welcome` `sent`, `coop` `request`, `minigame` by the game's function name, `chest` `claimed`, `birthday` `wished`, `sticky` `reposted`, `partner` `request` |
| `active_users`, `active_servers` | `window` (`1d`, `7d`, `30d`) | Members and servers that used a command, button, menu or form |

The active counts are read from the Postgres table `usage_active` (`cogs/usageStore.py`): one row per member per server per day in UTC, server 0 for a DM, deleted after 35 days.

## What `/events settings` writes

The panel writes the same two tables the old panel wrote, with the same columns, types and meanings. The games, the chests and the chat read them as before.

| Table | Key | Columns the panel writes |
|---|---|---|
| `minigame_settings` | `channel_id` | `minigames_enabled`, `chests_enabled`, `chat_enabled` (Turn On and Turn Off of each section; turning off keeps everything else), `minigames_list` (the letters of the games that are on), `minigames_frequency` (a game starts about every so many messages), `mora_multiplier`, `chat_range` and `chat_msg_range` (one number, or a lowest and a highest), `chat_boosted_roles` (texts of `role ID:boost`, where `+20` adds to the daily cap and `80` raises it to 80) |
| `minigame_guild_settings` | `gid` | `chests_spawn_req` (one number, or a lowest and a highest), `chests_base_upgrade_chances`, `chests_streak_bonus`, `chests_max_streak_bonus`, `chests_tier_names`, `chests_tier_rewards`, `chests_upgrade_chances`, `chests_emotes`, `chests_icons`, `chat_max_cap` |

The column `minigames_enabled` defaults to true. The panel adds a channel's first row with it false, so turning on only chests or Sigils no longer lists the channel as a minigame channel. Rows that exist are not changed by this.

## Rules for moving data

- A path another bot or the website reads stays where it is.
- Export first, copy with a script that stops when the tables already hold data, then compare every record.
- The old copy stays until Ian says to delete it.

`/help` used to look up `Chat Minigames System/<channel>` in Firebase for every text channel of a server. That path no longer exists, so the "Chat Minigames" line of View Server Configuration always said Disabled. It now lists the server's channels that have minigames on in the Postgres table `minigame_settings`.
