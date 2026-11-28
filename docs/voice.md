# How Fischl talks

Every reply a member or admin reads follows these rules, so the bot sounds like one product. The shared pieces live in `utils/replies.py`; code under `shared/` (also loaded by other bots) cannot import it, so it keeps its own `YES` and `NO` and follows the same wording.

## Tone

- Neutral and friendly. Say what happened, then the next step. No jokes at the member's expense, no guilt ("Sad to see you go"), no sarcasm ("What are you thinking?").
- Short. One or two sentences; a setup confirmation lists what was set, not a tutorial.
- Speak to the member as "you" and of the bot as "I". Say "server", never "guild"; "member" or a mention, never "user ID".
- Never show an exception, an ID the member cannot use, a database rule, or a stack trace. Errors go to the log through `failed()`.

## Shape

- **Success:** `{YES} Sentence.` or an embed titled in Title Case ("Ticket Closed", "Birthday Wishes Enabled").
- **Refusal or bad input:** `{NO} What is wrong, and how to fix it.` Always private.
- **Not yet set up:** `{NO} <System> isn't set up in this server yet. An admin can turn it on with </command>.`
- **Someone else's buttons:** `NOT_YOURS`. **Old buttons:** `EXPIRED`. **Our fault:** `WENT_WRONG`.
- **Waiting times:** Discord's live time through `soon(seconds)`, never "12.53 seconds".
- **Anything that deletes data** (disable a system, remove a group): ask first with `confirm()`, naming exactly what is deleted.
- **Icons:** only `YES` and `NO` for outcome. No `✅ ❌ :x: :white_check_mark:` for outcome. `⚠️` only on a confirm question. Decorative emoji in titles are fine.
- **Sentences end with a full stop,** not "!". An exclamation mark is for celebrations (a win, a birthday).
- **Command mentions** use `SlashCommand("name")` so they are clickable.
- **Buttons:** verb first, Title Case, two words where possible ("Close Request", "Copy UID").

## Words

| Use | Not |
|---|---|
| server | guild |
| set up / isn't set up | enabled / not even enabled |
| turned off | disabled (in replies; command names keep `disable`) |
| member | user (in replies; option names keep `user`) |
| Tic Tac Tok | Tik Tac Tok |
