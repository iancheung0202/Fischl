"""Vanity roles: the /vanity settings panel."""

import asyncio
import datetime
import re
from types import SimpleNamespace

import discord
from discord import app_commands
from discord.ext import commands

from commands.Vanity import vanityStore as store
from commands.Vanity.vanityEvent import HELD, log_embed, script
from shared.Utility import designer, panels, pickers
from utils.replies import NO, WENT_WRONG, YES, failed, log, say

LINK_PATTERN = re.compile(r"^[\w.-]+\.[a-zA-Z]{2,}/.+$")
# What I need in the log channel and the thank-you channel; both get embeds.
POSTING = ("view_channel", "send_messages", "embed_links")
# The channels the old commands took: text and announcement channels.
PLACES = (discord.ChannelType.text, discord.ChannelType.news)
PLACEHOLDERS = {
    "{mention}": "mentions the member",
    "{user}": "is the member's name",
    "{server}": "is the server's name",
    "{role}": "mentions the vanity role",
    "{rolename}": "is the vanity role's name",
    "{count}": "is how many members have the role",
    "{count-th}": "is that number as 1st, 2nd or 3rd",
    "{link}": "is your invite link",
}
# What the preview shows for the role while none is chosen.
NO_ROLE = SimpleNamespace(mention="@role", name="role", members=[])
INTRO = "Members who put your server's invite link in their status get a role."
SAVED_INTRO = (
    f"{INTRO}\nThis server's settings are saved, but vanity roles are turned off."
    " Press **Turn On** to start giving the role."
)
DELETES = (
    "This deletes the link, role and log channel settings and the thank-you"
    " message. Members keep the roles they already have."
)
BAD_LINK = (
    f"{NO} That doesn't look like an invite link. Write it like"
    " `discord.gg/yourinvite`."
)
ROLE_ABOVE_YOU = (
    f"{NO} You can only choose a role below your own highest role. Pick another"
    " role."
)
ROLES_FIRST = (
    f"{NO} Set the invite link, the role and the log channel first, then the"
    " thank-you."
)
BLANK = {"link": None, "role_id": None, "log_channel_id": None}
NOT_READY = f"{NO} Before I can turn vanity roles on, set {{}}."
# The background rounds that give the role, kept so they are not dropped while they run.
ROUNDS = set()

TURNED_ON_MEANWHILE = (
    f"{NO} Vanity roles were turned on in the meantime, so nothing was deleted. Open"
    " the settings again to turn them off."
)


async def reload(bot):
    """Has the listener read the settings again; a failure is only printed."""
    try:
        await bot.get_cog("OnStatusUpdate").load()
    except Exception as e:
        print(f"[Vanity] Failed to reload the vanity settings: {e}")


def slug_of(link):
    """Gives the part of a link the listener looks for in a status, or None when it has none."""
    parts = (link or "").split(".")
    return (parts[1] if len(parts) > 1 else None) or None


def listed(names):
    """Gives names as "the role", "the role and the log channel" and so on."""
    names = list(names)
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


async def announce(guild, log_channel):
    """Tells the log channel what will be logged there."""
    embed = discord.Embed(
        title="Vanity Role Log",
        description="Vanity role changes are logged in this channel. A member who goes offline keeps the role, and I check their status again when they come back online.",
        colour=discord.Color.blurple(),
    )
    embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
    try:
        await log_channel.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException) as e:
        print(
            f"[Vanity] Could not send intro message to log channel {log_channel.id} in guild {guild.id}: {e}"
        )


async def give_to_holders(guild, link_slug, role, log_channel):
    """Gives the role to the loaded members who already show the link."""
    for member in guild.members:
        if (link_slug in str(member.activity)) and role not in member.roles:
            try:
                await member.add_roles(role)
            except (discord.Forbidden, discord.HTTPException) as e:
                print(
                    f"[Vanity] Failed to add role to {member} in guild {guild.id}: {e}"
                )
                continue
            if log_channel is None:
                continue
            try:
                await log_channel.send(embed=log_embed(member, HELD))
            except (discord.Forbidden, discord.HTTPException) as e:
                print(
                    f"[Vanity] Failed to send role-added log for {member} in guild {guild.id}: {e}"
                )


class VanityPanel(panels.Panel):
    """The /vanity settings panel."""

    title = "Vanity Roles"
    intro = INTRO
    apology = WENT_WRONG

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        self.bot = interaction.client
        # What was chosen before all three of link, role and log channel are; they are saved together.
        self.draft = {}

    async def load(self):
        """Reads the server's link, role, log channel and thank-you; on means the listener watches it."""
        pool, guild_id = self.bot.pool, self.guild.id
        found = await store.roles(pool, guild_id)
        self.has_roles = found is not None
        self.saved = {**BLANK, **(found or self.draft)}
        self.thanks = await store.message(pool, guild_id)
        self.on = self.has_roles and await store.is_enabled(pool, guild_id)
        kept = self.has_roles or self.thanks is not None
        self.intro = SAVED_INTRO if kept and not self.on else INTRO

    def role(self):
        """Gives the saved role, or None when it is not set or was deleted."""
        role_id = self.saved.get("role_id")
        return self.guild.get_role(role_id) if role_id else None

    def log_channel(self):
        """Gives the saved log channel, or None when it is not set or was deleted."""
        channel_id = self.saved.get("log_channel_id")
        return self.guild.get_channel_or_thread(channel_id) if channel_id else None

    def link_line(self):
        """Says which link is saved and what I look for in a status."""
        link = self.saved.get("link")
        if not link:
            return "Not set"
        slug = slug_of(link)
        if slug is None:
            return f"`{link}`\nThis isn't an invite link I can look for. Change it."
        return f"`{link}`\nI look for `{slug}` in a member's status."

    @staticmethod
    def named(saved_id, found, mention, what):
        """Gives a saved role or channel as a mention, or says it is not set or was deleted."""
        if not saved_id:
            return "Not set"
        if found is None:
            return f"The saved {what} was deleted. Pick another one."
        return mention

    def thanks_lines(self):
        """Gives what the thank-you channel, DM and message lines say."""
        thanks = self.thanks
        dm = bool(thanks and thanks["dm"])
        channel_id = thanks["channel_id"] if thanks and thanks["dm"] is False else None
        found = channel_id and self.guild.get_channel_or_thread(channel_id)
        place = self.named(channel_id, found, f"<#{channel_id}>", "channel")
        if dm:
            place = "Not used, thank-yous go by DM."
        written = thanks and any(
            thanks[key] for key in ("content", "title", "description", "image")
        )
        message = "Opens with a preview." if written else "Not written yet."
        if not written and thanks and thanks["dm"] is not None:
            message += " Members are not thanked until you write one."
        return channel_id, dm, place, message

    def settings(self):
        """Lists the link, role, log channel and the thank-you's channel, DM choice and message."""
        saved = self.saved
        role_id, log_id = saved.get("role_id"), saved.get("log_channel_id")
        typed = panels.box("Invite Link", saved.get("link"), max_length=100)
        channel_id, dm, place, message = self.thanks_lines()
        rows = [
            panels.Setting(
                "Invite Link",
                self.link_line(),
                self.form("Change Link", "Invite Link", [typed], self.set_link),
            ),
            panels.Setting(
                "Role",
                self.named(role_id, self.role(), f"<@&{role_id}>", "role"),
                self.role_select(self.set_role, role_id, clearable=False),
            ),
            panels.Setting(
                "Log Channel",
                self.named(log_id, self.log_channel(), f"<#{log_id}>", "channel"),
                self.channel_select(
                    self.set_log,
                    log_id,
                    needs=POSTING,
                    clearable=False,
                    types=PLACES,
                ),
            ),
            panels.Setting(
                "Thank-You Channel",
                place,
                self.channel_select(
                    self.set_thanks_channel, channel_id, needs=POSTING, types=PLACES
                ),
            ),
            panels.Setting(
                "Thank-You by DM",
                "On" if dm else "Off",
                self.button("Stop DMs" if dm else "Send by DM", self.toggle_dm),
            ),
            panels.Setting(
                "Thank-You Message",
                message,
                self.button("Edit Message", self.edit_message),
            ),
        ]
        if not self.on and (self.has_roles or self.thanks is not None):
            delete = self.button(
                "Delete Settings", self.delete_saved, discord.ButtonStyle.danger
            )
            rows.append(
                panels.Setting(
                    "Saved Settings",
                    "Kept while vanity roles are turned off.",
                    delete,
                )
            )
        return rows

    def off_warning(self):
        """Names what turning off deletes."""
        return f"Turn off vanity roles in this server? {DELETES}"

    def not_ready(self):
        """Gives the sentence for what stops vanity roles from being turned on, or None."""
        role, channel = self.role(), self.log_channel()
        missing = [
            name
            for name, found in (
                ("the invite link", slug_of(self.saved.get("link"))),
                ("the role", role),
                ("the log channel", channel),
            )
            if not found
        ]
        if missing:
            return NOT_READY.format(listed(missing))
        me = self.guild.me
        return pickers.role_problem(role, me) or pickers.channel_problem(
            channel, me, POSTING
        )

    async def turn_on(self, interaction):
        """Starts watching statuses, tells the log channel and gives the role to who has the link."""
        await self.load()
        problem = self.not_ready()
        if problem:
            return await say(interaction, problem)
        await store.enable(self.bot.pool, self.guild.id)
        await reload(self.bot)
        await announce(self.guild, self.log_channel())
        self.give_role()

    async def turn_off(self, interaction):
        """Forgets the server's vanity settings and its thank-you."""
        try:
            await store.disable(self.bot.pool, self.guild.id)
        finally:
            await reload(self.bot)

    async def delete_saved(self, interaction):
        """Asks first, then forgets the settings of a server that is turned off."""
        question = f"Delete the saved vanity role settings? {DELETES}"
        press = await self.ask(interaction, question, "Delete")
        if press is None:
            return
        await press.response.defer()
        try:
            if await store.is_enabled(self.bot.pool, self.guild.id):
                done = TURNED_ON_MEANWHILE
            else:
                await store.disable(self.bot.pool, self.guild.id)
                done = f"{YES} The saved vanity role settings were deleted."
        except Exception:
            log.exception("Vanity settings could not be deleted")
            done = WENT_WRONG
        try:
            await press.edit_original_response(content=done, view=None)
        except discord.HTTPException:
            pass

    def give_role(self):
        """Starts a round that gives the role to the loaded members who already show the link."""
        slug, role = slug_of(self.saved.get("link")), self.role()
        if slug is None or role is None:
            return
        round = asyncio.create_task(
            give_to_holders(self.guild, slug, role, self.log_channel())
        )
        ROUNDS.add(round)
        round.add_done_callback(ROUNDS.discard)

    async def save(self, **changed):
        """Writes a new link, role or log channel; a server that is on is read again, told and given its roles as when it was set up."""
        pool, guild_id = self.bot.pool, self.guild.id
        found = await store.roles(pool, guild_id)
        new = {**BLANK, **(found or self.draft), **changed}
        if found is None and not all(new.values()):
            self.draft = new
            return
        await store.set_roles(
            pool, guild_id, new["link"], new["role_id"], new["log_channel_id"]
        )
        self.saved, self.draft = new, {}
        if not await store.is_enabled(pool, guild_id):
            return
        await reload(self.bot)
        if found is None or "log_channel_id" in changed:
            await announce(self.guild, self.log_channel())
        if found is None or "log_channel_id" not in changed:
            self.give_role()

    async def set_link(self, interaction, typed):
        """Saves the invite link, or says why what was typed cannot be used."""
        link = re.sub(r"^https?://", "", typed.strip(), flags=re.IGNORECASE)
        if not (LINK_PATTERN.match(link) and slug_of(link)):
            return await say(interaction, BAD_LINK)
        await self.save(link=link)

    async def set_role(self, interaction, role):
        """Saves the picked role, unless it is not below the member's own highest role."""
        if role is None:
            return
        member = interaction.user
        if member.id != self.guild.owner_id and role >= member.top_role:
            return await say(interaction, ROLE_ABOVE_YOU)
        await self.save(role_id=role.id)

    async def set_log(self, interaction, channel):
        """Saves the picked log channel and tells it what will be logged there."""
        if channel is None:
            return
        await self.save(log_channel_id=channel.id)

    async def set_thanks_channel(self, interaction, channel):
        """Sends thank-yous in the picked channel, or turns them off when the select was cleared."""
        pool, guild_id = self.bot.pool, self.guild.id
        if channel is None:
            if not (self.thanks and self.thanks["dm"]):
                await store.stop_thanks(pool, guild_id)
            return
        if not self.has_roles:
            return await say(interaction, ROLES_FIRST)
        await store.set_thanks(pool, guild_id, channel.id, False)

    async def toggle_dm(self, interaction):
        """Sends thank-yous by DM, or turns them off when they went by DM."""
        pool, guild_id = self.bot.pool, self.guild.id
        if self.thanks and self.thanks["dm"]:
            return await store.stop_thanks(pool, guild_id)
        if not self.has_roles:
            return await say(interaction, ROLES_FIRST)
        await store.set_thanks(pool, guild_id, None, True)

    async def edit_message(self, interaction):
        """Opens the designer on the thank-you message."""
        if not self.has_roles:
            return await say(interaction, ROLES_FIRST)
        row, member = self.thanks, interaction.user
        role, link = self.role() or NO_ROLE, self.saved.get("link")

        async def keep(interaction, message):
            """Keeps the designed message."""
            dumped = designer.VANITY_THANKS.dump(message, row)
            await store.set_message(self.bot.pool, self.guild.id, **dumped)

        await designer.open(
            interaction,
            designer.VANITY_THANKS.load(row),
            save=keep,
            done=self.refresh,
            parts=designer.VANITY_THANKS.parts,
            title="Thank-You Message",
            placeholders=PLACEHOLDERS,
            fill=lambda text: script(text, member, role, link),
        )


@app_commands.guild_only()
class VanityCommands(commands.GroupCog, name="vanity"):
    """The /vanity commands."""

    @app_commands.command(
        name="settings", description="Set up and manage vanity roles in this server"
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def settings(self, interaction: discord.Interaction) -> None:
        """Opens the settings panel."""
        await VanityPanel.open(interaction)

    @settings.error
    async def on_error(self, interaction: discord.Interaction, error) -> None:
        """Tells the member why the command did not run."""
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(VanityCommands(bot))
