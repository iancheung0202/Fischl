"""The /tag settings panel: which tag earns which role, where it is logged and how members are thanked."""

import functools
import logging
from types import SimpleNamespace

import discord
from discord import app_commands
from discord.ext import commands
from discord.ui import UserSelect

from commands.Tag import tagStore as store
from commands.Tag.tagEvent import HELD, log_embed, script
from shared.Utility import designer, panels
from utils.replies import NO, WENT_WRONG, YES, failed, say

logger = logging.getLogger(__name__)
# What I need in a channel to post a log line or a thank-you, which may be an embed.
POSTS = ("view_channel", "send_messages", "embed_links")
# The channels the old commands took: text and announcement channels.
CHANNELS = (discord.ChannelType.text, discord.ChannelType.news)
PLACEHOLDERS = {
    "{mention}": "mentions the member",
    "{user}": "is the member's username",
    "{server}": "is the server's name",
    "{tag}": "is the tag the member wears",
}
NOT_SET = "Not set"
NEEDED = "Not set. Roles are given once the tag, the role and the log channel are set."
ROLE_GONE = "A role that was deleted. Pick another one."
CHANNEL_GONE = "A channel that was deleted. Pick another one."
NO_TAG = (
    f"{NO} {{}} isn't wearing a server tag. Choose a member who wears the tag you want."
)
NOT_SENT = "Not sent. Pick a thank-you channel or send it by DM."
SENT = "Sent {} when a member starts wearing the tag, at most once a day per member."
DELETES = (
    "This deletes the tag, role and log channel settings and the thank-you "
    "message. Members keep the roles they already have."
)
ROLE_ABOVE_YOU = (
    f"{NO} You can only choose a role below your own highest role. Pick another"
    " role."
)
NO_PLACE = f"{NO} Choose where the thank-you goes first, then write its message."
NEEDS_A_PLACE = (
    f"{NO} The thank-you needs somewhere to go. Pick a channel or send it by DM."
)
TURNED_ON_MEANWHILE = (
    f"{NO} Tag roles were turned on in the meantime, so nothing was deleted. Open the"
    " settings again to turn them off."
)
WRITTEN = ("content", "title", "description", "image")


class TagPanel(panels.Panel):
    """The /tag settings panel."""

    title = "Tag Roles"
    intro = (
        "Members who wear the server tag get a role, and lose it when they stop"
        " wearing the tag."
    )
    apology = WENT_WRONG

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        self.client = interaction.client
        self.pool = interaction.client.pool
        self.member = interaction.user
        # Tag server ID to the tag's letters, for the tags picked in this panel.
        self.worn = {}

    async def load(self):
        """Reads whether the server is watched, its role settings and its thank-you."""
        guild_id = self.guild.id
        self.on = await store.enabled(self.pool, guild_id)
        self.roles = await self.saved_roles()
        self.thanks = await store.thanks(self.pool, guild_id)

    async def saved_roles(self) -> dict:
        """Gives the tag server, role and log channel saved now, each None when not set."""
        row = await store.roles(self.pool, self.guild.id)
        return {**dict.fromkeys(store.ROLE_COLUMNS), **dict(row or {})}

    def settings(self):
        """Lists the tag, the role, the log channel and the thank-you; they show while turned off too."""
        tag, role, log = (self.roles[column] for column in store.ROLE_COLUMNS)
        thanks = self.thanks
        by_dm = bool(thanks and thanks["dm"])
        channel = thanks["channel_id"] if thanks else None
        place = self.button(
            "Send in Channel" if by_dm else "Send by DM",
            functools.partial(self.set_dm, not by_dm),
        )
        return self.rows(tag, role, log, by_dm, channel, place) + self.kept()

    def kept(self) -> list:
        """Gives the line that deletes what is saved while turned off, as /tag disable did."""
        if self.on or not (any(self.roles.values()) or self.thanks):
            return []
        delete = self.button(
            "Delete Settings", self.delete_saved, discord.ButtonStyle.danger
        )
        return [
            panels.Setting(
                "Saved Settings", "Kept while tag roles are turned off.", delete
            )
        ]

    def rows(self, tag, role, log, by_dm, channel, place) -> list:
        """Gives the lines of the tag, the role, the log channel and the thank-you."""
        thanks = self.thanks
        return [
            panels.Setting("Tag", self.tag_words(tag), self.member_select()),
            panels.Setting(
                "Role",
                self.words(role, "<@&{}>", self.guild.get_role, ROLE_GONE),
                self.role_select(self.set_role, role),
            ),
            panels.Setting(
                "Log Channel",
                self.words(log, "<#{}>", self.guild.get_channel, CHANNEL_GONE),
                self.channel_select(
                    self.set_log,
                    log,
                    needs=POSTS,
                    types=CHANNELS,
                    placeholder="Select a log channel",
                ),
            ),
            panels.Setting("Thank-You", self.thanks_words(by_dm, channel), place),
            panels.Setting(
                "Thank-You Channel",
                self.thanks_channel_words(by_dm, channel),
                self.channel_select(
                    self.set_thanks_channel,
                    channel,
                    needs=POSTS,
                    types=CHANNELS,
                    placeholder="Select a thank-you channel",
                ),
            ),
            panels.Setting(
                "Thank-You Message",
                self.message_words(),
                self.button("Edit Message", self.edit_message, disabled=not thanks),
            ),
        ]

    def unset(self) -> str:
        """Says a needed setting is not set, and while turned on that nothing runs without it."""
        return NEEDED if self.on else NOT_SET

    def tag_words(self, tag_server) -> str:
        """Says whose tag earns the role, with its letters when it was picked in this panel."""
        if tag_server is None:
            return self.unset()
        other = self.client.get_guild(tag_server)
        if tag_server == self.guild.id:
            whose = "this server's tag"
        elif other:
            whose = f"the tag of **{other.name}**"
        else:
            whose = "the tag of another server"
        letters = self.worn.get(tag_server)
        return f"**{letters}**, {whose}" if letters else whose[0].upper() + whose[1:]

    def words(self, saved, mention: str, find, gone: str) -> str:
        """Gives a needed role or channel as a mention, or says it is not set or was deleted."""
        if saved is None:
            return self.unset()
        return mention.format(saved) if find(saved) else gone

    def thanks_words(self, by_dm: bool, channel) -> str:
        """Says where the thank-you goes."""
        if by_dm:
            return SENT.format("by DM")
        return SENT.format(f"in <#{channel}>") if channel else NOT_SENT

    def thanks_channel_words(self, by_dm: bool, channel) -> str:
        """Gives the thank-you channel, and says when it is not used."""
        if channel is None:
            return NOT_SET
        if not self.guild.get_channel(channel):
            return CHANNEL_GONE
        unused = ", not used while the thank-you goes by DM" if by_dm else ""
        return f"<#{channel}>{unused}"

    def message_words(self) -> str:
        """Says whether a thank-you message is written."""
        if not self.thanks:
            return "Choose where the thank-you goes first."
        if any(self.thanks[part] for part in WRITTEN):
            return "Opens with a preview."
        return "Not written yet."

    def member_select(self) -> UserSelect:
        """Gives the select of a member whose tag is the one that earns the role."""
        made = UserSelect(placeholder="Select a member who wears the tag")

        async def chosen(interaction):
            await self.act(self.set_tag, interaction, made.values[0])

        made.callback = chosen
        return made

    def off_warning(self):
        """Names what turning off deletes."""
        return f"Turn off tag roles in this server? {DELETES}"

    async def turn_on(self, interaction):
        """Has the minute check start watching the server, with the settings it has."""
        await store.enable(self.pool, self.guild.id)
        await self.give_held()

    async def turn_off(self, interaction):
        """Stops watching the server and deletes its role and thank-you settings."""
        await store.disable(self.pool, self.guild.id)

    async def delete_saved(self, interaction):
        """Asks first, then forgets the settings of a server that is turned off."""
        question = f"Delete the saved tag role settings? {DELETES}"
        press = await self.ask(interaction, question, "Delete")
        if press is None:
            return
        await press.response.defer()
        try:
            if await store.enabled(self.pool, self.guild.id):
                done = TURNED_ON_MEANWHILE
            else:
                await store.disable(self.pool, self.guild.id)
                done = f"{YES} The saved tag role settings were deleted."
        except Exception:
            logger.exception("Tag settings could not be deleted")
            done = WENT_WRONG
        try:
            await press.edit_original_response(content=done, view=None)
        except discord.HTTPException:
            pass

    async def set_tag(self, interaction, member):
        """Saves the tag the picked member wears, or says they wear none."""
        tag = member.primary_guild
        if tag is None or tag.id is None or tag.tag is None:
            return await say(interaction, NO_TAG.format(member.mention))
        self.worn[tag.id] = tag.tag
        await self.save_roles(tag_guild_id=tag.id)

    async def set_role(self, interaction, role):
        """Saves the picked role, or none when cleared; not one at or above the member's own highest."""
        member = interaction.user
        if role and member.id != self.guild.owner_id and role >= member.top_role:
            return await say(interaction, ROLE_ABOVE_YOU)
        await self.save_roles(role_id=role and role.id)

    async def set_log(self, interaction, channel):
        """Saves the picked log channel, or none when the select was cleared."""
        await self.save_roles(log_channel_id=channel and channel.id)

    async def save_roles(self, **changed):
        """Writes one changed role setting next to the ones saved now."""
        now = {**await self.saved_roles(), **changed}
        await store.set_roles(
            self.pool, self.guild.id, *(now[column] for column in store.ROLE_COLUMNS)
        )
        await self.give_held()

    async def give_held(self):
        """Gives the role to tag wearers the bot already holds; the minute check scans the rest."""
        tag, role, log = (await self.saved_roles()).values()
        role, log = self.guild.get_role(role), self.guild.get_channel(log)
        if None in (tag, role, log) or not await store.enabled(
            self.pool, self.guild.id
        ):
            return
        try:
            for member in self.guild.members:
                worn = member.primary_guild
                wears = worn and worn.id == tag and worn.tag is not None
                if wears and role not in member.roles:
                    await member.add_roles(role)
                    await log.send(embed=log_embed(member, HELD))
        except discord.HTTPException:
            return

    async def set_dm(self, by_dm: bool, interaction):
        """Sends the thank-you by DM or in the channel, keeping the channel and the message."""
        row = await store.thanks(self.pool, self.guild.id)
        channel = row["channel_id"] if row else None
        if not (by_dm or channel):
            return await say(interaction, NEEDS_A_PLACE)
        await store.set_thanks(self.pool, self.guild.id, channel, by_dm)

    async def set_thanks_channel(self, interaction, channel):
        """Sends the thank-you in the picked channel; cleared, it keeps the message and where DMs stand."""
        row = await store.thanks(self.pool, self.guild.id)
        if channel:
            await store.set_thanks(self.pool, self.guild.id, channel.id, False)
        elif row and not row["dm"]:
            await say(interaction, NEEDS_A_PLACE)
        elif row:
            await store.set_thanks(self.pool, self.guild.id, None, row["dm"])

    def fill(self, text):
        """Fills the placeholders in for the preview, with the member who is editing."""
        member, tag = self.member, self.member.primary_guild
        shown = SimpleNamespace(
            mention=member.mention,
            name=member.name,
            primary_guild=tag if tag and tag.tag else None,
        )
        return script(text, shown, self.guild)

    async def edit_message(self, interaction):
        """Opens the designer on the thank-you message."""
        row = await store.thanks(self.pool, self.guild.id)
        if row is None:
            return await say(interaction, NO_PLACE)
        await designer.open(
            interaction,
            designer.TAG_THANKS.load(row),
            save=functools.partial(self.save_message, row),
            done=self.refresh,
            parts=designer.TAG_THANKS.parts,
            title="Thank-You Message",
            placeholders=PLACEHOLDERS,
            fill=self.fill,
        )

    async def save_message(self, row, interaction, message):
        """Keeps the designed message, unless the thank-you was deleted meanwhile."""
        if await store.thanks(self.pool, self.guild.id) is None:
            return NO_PLACE
        await store.set_message(
            self.pool, self.guild.id, **designer.TAG_THANKS.dump(message, row)
        )


@app_commands.guild_only()
class TagCommands(commands.GroupCog, name="tag"):
    """The /tag commands."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    @app_commands.command(
        name="settings",
        description="Set up and manage roles for members who wear your server tag",
    )
    @app_commands.checks.has_permissions(manage_roles=True)
    async def settings(self, interaction: discord.Interaction) -> None:
        """Opens the settings panel."""
        await TagPanel.open(interaction)

    @settings.error
    async def on_error(self, interaction, error):
        """Tells the member why the command did not run."""
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TagCommands(bot))
