"""The /birthday settings panel: where the wishes go, the role for the day and the thread under each wish."""

import contextlib

import discord

from commands.Birthday import birthdayStore as store
from shared.Utility import panels, pickers
from utils.commands import SlashCommand
from utils.replies import NO, WENT_WRONG, log, say

# What I need in the wish channel, and on top of it when a thread is opened under each wish.
WEBHOOK = ("view_channel", "manage_webhooks")
THREADS = ("create_public_threads",)
NOT_SET = "Not set"
PICK = "Pick a wish channel and a birthday role, then press **Turn On**."
PICK_FIRST = (
    f"{NO} Pick a wish channel and a birthday role first, then press **Turn On**."
)
MEMBER_NEEDS = (
    f"{NO} You need the **Manage Webhooks** permission to change these settings."
)
NO_WEBHOOK = (
    f"{NO} I couldn't create a webhook in {{}}. Check that I have the **Manage"
    " Webhooks** permission there and that the channel has room for one more webhook."
)
LOST = f"{NO} Deleted, so no wishes are sent. Press **Repair Webhook** for a new one."


class BirthdayPanel(panels.Panel):
    """The /birthday settings panel."""

    title = "Birthday Wishes"
    emoji = "🎂"
    apology = WENT_WRONG

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        self.bot = interaction.client
        self.pool = interaction.client.pool
        # The channel, role and thread choice picked while wishes are off; Turn On saves them.
        self.picked = {}

    @property
    def intro(self):
        """Says what birthday wishes do."""
        return (
            f"On their birthday, members who used {SlashCommand('birthday set')} get"
            " a wish from a Genshin character in the wish channel, a DM and the"
            " birthday role for the day."
        )

    async def load(self):
        """Reads the server's wish settings and whether their webhook is still there."""
        self.place = await store.server(self.pool, self.guild.id)
        self.on = self.place is not None
        self.lost = False
        if not self.on:
            return
        try:
            await self.bot.fetch_webhook(self.place["webhook_id"])
        except discord.NotFound:
            self.lost = True
        except discord.HTTPException:
            pass

    def settings(self):
        """Lists the wish channel, the birthday role and the thread choice, saved or picked so far."""
        chosen = self.place if self.on else self.picked
        channel, role = chosen.get("channel_id"), chosen.get("role_id")
        thread = bool(chosen.get("create_thread"))
        needs = WEBHOOK + (THREADS if thread else ())
        rows = [
            panels.Setting(
                "Wish Channel",
                self.channel_words(channel, needs),
                self.channel_select(
                    self.set_channel,
                    channel,
                    needs=needs,
                    clearable=False,
                    types=pickers.POSTABLE,
                    placeholder="Select the wish channel",
                ),
            ),
            panels.Setting(
                "Birthday Role",
                self.role_words(role),
                self.role_select(
                    self.set_role,
                    role,
                    clearable=False,
                    placeholder="Select the birthday role",
                ),
            ),
            panels.Setting(
                "Thread Under Each Wish",
                panels.state(thread),
                self.toggle(thread, self.flip_thread, self.flip_thread, "Threads"),
            ),
        ]
        if self.lost and self.guild.get_channel(channel):
            repair = self.button("Repair Webhook", self.repair)
            rows.insert(1, panels.Setting("Webhook", LOST, repair))
        return rows if self.on else rows + [panels.Note(PICK)]

    def channel_words(self, channel_id, needs) -> str:
        """Gives the wish channel as a mention, with what stops me from posting there."""
        if not channel_id:
            return NOT_SET
        channel = self.guild.get_channel(channel_id)
        if channel is None:
            return pickers.CHANNEL_GONE
        problem = pickers.channel_problem(channel, self.guild.me, needs)
        return f"<#{channel_id}>\n{problem}" if problem else f"<#{channel_id}>"

    def role_words(self, role_id) -> str:
        """Gives the birthday role as a mention, with what stops me from giving it."""
        if not role_id:
            return NOT_SET
        role = self.guild.get_role(role_id)
        if role is None:
            return pickers.ROLE_GONE
        problem = pickers.role_problem(role, self.guild.me)
        return f"<@&{role_id}>\n{problem}" if problem else f"<@&{role_id}>"

    def off_warning(self):
        """Names what turning off deletes."""
        place = self.place
        return (
            "Turn off birthday wishes in this server? This deletes the saved wish"
            f" channel (<#{place['channel_id']}>), birthday role"
            f" (<@&{place['role_id']}>) and thread choice, and the webhook I post the"
            " wishes with. Members' birthdays are kept, and a member who has the"
            " role today keeps it."
        )

    async def turn_on(self, interaction):
        """Saves what was picked, with a new webhook in the channel, or says what is missing."""
        if not await self.may(interaction):
            return
        if await store.server(self.pool, self.guild.id) is not None:
            return
        picked, guild = self.picked, self.guild
        channel = guild.get_channel(picked.get("channel_id") or 0)
        role = guild.get_role(picked.get("role_id") or 0)
        if channel is None or role is None:
            return await say(interaction, PICK_FIRST)
        thread = bool(picked.get("create_thread"))
        needs = WEBHOOK + (THREADS if thread else ())
        problem = pickers.channel_problem(
            channel, guild.me, needs
        ) or pickers.role_problem(role, guild.me)
        if problem:
            return await say(interaction, problem)
        webhook = await self.new_webhook(interaction, channel)
        if webhook is None:
            return
        await store.enable(self.pool, guild.id, channel.id, webhook.id, role.id, thread)
        self.picked = {}

    async def turn_off(self, interaction):
        """Deletes the server's wish settings and the webhook the wishes were posted with."""
        place = await store.server(self.pool, self.guild.id)
        self.picked = {}
        if place is None:
            return
        await store.disable(self.pool, self.guild.id)
        await self.drop_webhook(place["webhook_id"])

    async def set_channel(self, interaction, channel):
        """Moves the wishes to the picked channel, or keeps the pick while wishes are off."""
        if channel is None or not await self.may(interaction):
            return
        place = await store.server(self.pool, self.guild.id)
        if place is None:
            self.picked["channel_id"] = channel.id
        elif place["channel_id"] != channel.id:
            await self.move(interaction, place, channel)

    async def repair(self, interaction):
        """Makes a new webhook in the wish channel in place of the one that was deleted."""
        if not await self.may(interaction):
            return
        place = await store.server(self.pool, self.guild.id)
        channel = place and self.guild.get_channel(place["channel_id"])
        if not channel:
            return
        problem = pickers.channel_problem(channel, self.guild.me, WEBHOOK)
        if problem:
            return await say(interaction, problem)
        await self.move(interaction, place, channel)

    async def move(self, interaction, place, channel):
        """Posts the wishes in this channel from now on, through a new webhook, and deletes the old one."""
        webhook = await self.new_webhook(interaction, channel)
        if webhook is None:
            return
        changed = await store.change(
            self.pool, self.guild.id, channel_id=channel.id, webhook_id=webhook.id
        )
        if not changed:
            return await self.drop_webhook(webhook.id)
        await self.drop_webhook(place["webhook_id"])

    async def set_role(self, interaction, role):
        """Saves the picked birthday role, or keeps the pick while wishes are off."""
        if role is None or not await self.may(interaction):
            return
        if not await store.change(self.pool, self.guild.id, role_id=role.id):
            self.picked["role_id"] = role.id

    async def flip_thread(self, interaction):
        """Switches the thread under each wish on or off, unless I cannot open threads in the wish channel."""
        if not await self.may(interaction):
            return
        place = await store.server(self.pool, self.guild.id)
        chosen = self.picked if place is None else place
        thread = not chosen.get("create_thread")
        channel = self.guild.get_channel(chosen.get("channel_id") or 0)
        problem = (
            thread
            and channel
            and pickers.channel_problem(channel, self.guild.me, THREADS)
        )
        if problem:
            return await say(interaction, problem)
        if not await store.change(self.pool, self.guild.id, create_thread=thread):
            self.picked["create_thread"] = thread

    async def may(self, interaction) -> bool:
        """Tells whether the member may change the settings, as the old enable command asked; says so when not."""
        if interaction.permissions.manage_webhooks:
            return True
        await say(interaction, MEMBER_NEEDS)
        return False

    async def new_webhook(self, interaction, channel):
        """Creates the webhook the wishes are posted with; says why and gives None when it cannot be made."""
        try:
            return await channel.create_webhook(
                name="Birthday Wishes",
                reason=f"Created by user ID: {interaction.user.id}",
            )
        except discord.HTTPException as error:
            log.warning("/birthday settings could not create a webhook: %s", error)
            return await say(interaction, NO_WEBHOOK.format(channel.mention))

    async def drop_webhook(self, webhook_id):
        """Deletes a webhook I made in this server for the wishes, if it is still there."""
        with contextlib.suppress(discord.HTTPException):
            webhook = await self.bot.fetch_webhook(webhook_id)
            mine = getattr(webhook.user, "id", None) == self.bot.user.id
            if mine and webhook.guild_id == self.guild.id:
                await webhook.delete(reason="Birthday wishes moved or turned off")


async def setup(bot):
    pass
