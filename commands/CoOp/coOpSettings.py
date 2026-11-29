"""The /co-op settings panel, and the reputation panel it opens."""

import functools

from commands.CoOp import coOpStore as store
from commands.CoOp import coOpTexts as texts
from commands.CoOp import reputationStore
from shared.Utility import panels, pickers
from utils.commands import SlashCommand
from utils.replies import NO, WENT_WRONG, YES, say

# What I need in the channel where requests are posted with their threads.
POSTING = (
    "view_channel",
    "send_messages",
    "embed_links",
    "create_public_threads",
    "send_messages_in_threads",
)
# The limit a server starts with, and the largest number a limit or a cost can be.
STARTING_LIMIT, LARGEST = 999, 2**63 - 1
CHANNEL_GONE = "The saved channel no longer exists. Select a new one."
ROLE_GONE = "The saved role no longer exists. Select a new one."
NOT_COMPLETE = f"{NO} Select the request channel and all four helper roles first."
KEEP_ONE = f"{NO} Co-op needs this while it is on. Select another one instead."
NO_MANAGE_CHANNELS = f"{NO} I need the **Manage Channels** permission to do this."
REPUTATION_OFF = f"{NO} Reputation is off in this server. Turn it on first."
BOTH_ON = f"{NO} Turn on both co-op and reputation before you {{}} a reward."
MEMBER_NEEDS = (
    f"{NO} You need the **Manage Messages** permission to set up co-op requests."
)
ADD_REWARD = "Select a role, then type the rep points a member needs for it."
NEEDS_COOP = "Turn on co-op to add or remove role rewards."
NOT_WHOLE = f"{NO} {{}} must be a whole number from 1 up."


def whole(text):
    """Gives the whole number a member typed, or None when it is not one."""
    try:
        return int(text)
    except ValueError:
        return None


def counted(text):
    """Gives the number a member typed when it is a whole number from 1 that the database takes, or None."""
    number = whole(text.strip())
    return number if number is not None and 1 <= number <= LARGEST else None


class ReputationPanel(panels.Panel):
    """The reputation settings: the gift limit and the role rewards."""

    title = "Reputation"
    emoji = "⭐"
    apology = WENT_WRONG

    def __init__(self, interaction):
        super().__init__(interaction)
        self.pool = interaction.client.pool

    @property
    def intro(self):
        """Says what reputation is, naming the commands members use."""
        give, show, top = (
            SlashCommand(f"rep {name}") for name in ("give", "show", "top")
        )
        return (
            f"Members give each other rep points with {give} or `-giverep`, see "
            f"them with {show} and {top} or `-rep` and `-toprep`, and earn roles "
            "for them."
        )

    async def load(self):
        """Reads the gift limit, the role rewards and whether co-op is on."""
        pool, guild_id = self.pool, self.guild.id
        self.most = await reputationStore.max_rep(pool, guild_id)
        self.rewards = await reputationStore.rewards(pool, guild_id)
        self.coop = await store.server(pool, guild_id) is not None
        self.on = self.most is not None

    def settings(self):
        """Lists the gift limit, the way to add a role reward and every role reward."""
        rows = []
        if self.on:
            typed = panels.box(
                "Most Rep Points per Gift", f"{self.most}", max_length=19
            )
            rows.append(
                panels.Setting(
                    "Gift Limit",
                    f"Up to {texts.points(self.most)} at once",
                    self.form("Change Limit", "Gift Limit", [typed], self.set_limit),
                )
            )
        if self.on:
            rows.append(panels.Heading("Role Rewards"))
        if self.on and self.coop:
            rows.append(panels.Setting("", ADD_REWARD, self.reward_select()))
        elif self.on:
            rows.append(panels.Note(NEEDS_COOP))
        return rows + [self.reward(*found) for found in enumerate(self.rewards, 1)]

    def reward(self, number, role_id):
        """Gives the line of one role reward, with its Remove button beside it while both systems are on."""
        gone = "" if self.guild.get_role(role_id) else ", a role that no longer exists"
        remove = functools.partial(self.remove_reward, role_id)
        return panels.Setting(
            f"{number}",
            f"<@&{role_id}> at {texts.points(self.rewards[role_id])}{gone}",
            self.button("Remove Reward", remove) if self.on and self.coop else None,
            alone=True,
        )

    def reward_select(self):
        """Gives the role select that asks for the rep points of the picked role."""
        select = pickers.role_select(
            placeholder="Select a role to add", clearable=False
        )
        select.callback = functools.partial(self.pick_reward, select)
        return select

    async def pick_reward(self, select, interaction):
        """Asks for the rep points of the picked role, or says why I can't give that role."""
        role = pickers.picked(interaction, select)
        problem = pickers.role_problem(role, self.guild.me)
        if problem:
            await self.hold(interaction)
            await say(interaction, problem)
            return await self.refresh(interaction)
        cost = panels.box("Rep Points Needed", max_length=19)
        add = functools.partial(self.add_reward, role.id)
        await self.show_form("Add Role Reward", [cost], add, interaction)

    def off_warning(self):
        """Names what turning off deletes."""
        count = len(self.rewards)
        return (
            "Turn off reputation in this server? This deletes the gift limit and "
            f"all {count} role reward{'' if count == 1 else 's'}. Members keep "
            "their rep points."
        )

    async def turn_on(self, interaction):
        """Starts the server with the usual gift limit."""
        if await reputationStore.max_rep(self.pool, self.guild.id) is None:
            await reputationStore.enable(self.pool, self.guild.id, STARTING_LIMIT)

    async def turn_off(self, interaction):
        """Deletes the gift limit and the role rewards."""
        await reputationStore.disable(self.pool, self.guild.id)

    async def set_limit(self, interaction, typed):
        """Saves the most rep points one gift can hold."""
        most = counted(typed)
        if most is None:
            return await say(interaction, NOT_WHOLE.format("The limit"))
        if await reputationStore.max_rep(self.pool, self.guild.id) is None:
            return await say(interaction, REPUTATION_OFF)
        await reputationStore.enable(self.pool, self.guild.id, most)

    async def both_on(self, interaction, action):
        """Says whether co-op and reputation are both on, telling the admin when they are not."""
        pool, guild_id = self.pool, self.guild.id
        if (
            await store.server(pool, guild_id)
            and await reputationStore.max_rep(pool, guild_id) is not None
        ):
            return True
        await say(interaction, BOTH_ON.format(action))
        return False

    async def add_reward(self, role_id, interaction, typed):
        """Saves a role as the reward for the rep points typed."""
        cost = counted(typed)
        if not await self.both_on(interaction, "add"):
            return
        if cost is None:
            return await say(interaction, NOT_WHOLE.format("The rep points needed"))
        pool, guild_id = self.pool, self.guild.id
        if not await reputationStore.add_reward(pool, guild_id, role_id, cost):
            await say(
                interaction,
                f"{NO} <@&{role_id}> is already a reward in this server. Remove it "
                "first to change its rep points.",
            )

    async def remove_reward(self, role_id, interaction):
        """Asks, then deletes one role reward."""
        if not await self.both_on(interaction, "remove"):
            return
        cost = (await reputationStore.rewards(self.pool, self.guild.id)).get(role_id)
        if cost is None:
            return await say(interaction, f"{NO} That role isn't a reward any more.")
        press = await self.ask(
            interaction,
            f"Remove the <@&{role_id}> reward ({texts.points(cost)})? Members who "
            "already earned the role keep it.",
            "Remove Reward",
        )
        if press is None:
            return
        await reputationStore.remove_reward(self.pool, self.guild.id, role_id)
        await press.response.edit_message(
            content=f"{YES} Removed the <@&{role_id}> reward.", view=None
        )


class CoOpPanel(panels.Panel):
    """The /co-op settings panel."""

    title = "Co-op"
    emoji = "🤝"
    intro = (
        "Members press their region on a request panel, and their request is "
        "posted for that region's helpers to claim."
    )
    apology = WENT_WRONG

    def __init__(self, interaction):
        super().__init__(interaction)
        self.pool = interaction.client.pool
        # What was selected while co-op is off; it is saved in one go by Turn On.
        self.draft = {}

    async def load(self):
        """Reads the server's channel and helper roles, its sticky panels and its reputation settings."""
        pool, guild = self.pool, self.guild
        self.saved = await store.server(pool, guild.id)
        self.on = self.saved is not None
        places = [*guild.channels, *guild.threads]
        sticky = await store.sticky_in(pool, [place.id for place in places])
        self.sticky = [place.id for place in places if place.id in sticky]
        self.most = await reputationStore.max_rep(pool, guild.id)
        self.rewards = len(await reputationStore.rewards(pool, guild.id))

    def now(self, column):
        """Gives what is set for a column: the saved value with co-op on, else what was selected so far."""
        return self.saved[column] if self.on else self.draft.get(column)

    def settings(self):
        """Lists the request channel, the four helper roles, the sticky panels and reputation."""
        channel = self.now("channel_id")
        known = channel and self.guild.get_channel(channel)
        rows = [
            panels.Setting(
                "Request Channel",
                f"<#{channel}>" if known else CHANNEL_GONE if channel else "Not set",
                self.channel_select(
                    functools.partial(self.choose, "channel_id"),
                    channel,
                    needs=POSTING,
                    clearable=not self.on,
                    types=pickers.POSTABLE,
                    placeholder="Select the request channel",
                ),
            ),
            panels.Heading("Helper Roles"),
        ]
        rows += [self.helper(region, column) for region, column, _ in store.REGIONS]
        return rows + [
            panels.Heading("More"),
            self.panels_line(),
            self.reputation_line(),
        ]

    def helper(self, region, column):
        """Gives the line of one region's helper role."""
        role = self.now(column)
        known = role and self.guild.get_role(role)
        return panels.Setting(
            region,
            f"<@&{role}>" if known else ROLE_GONE if role else "Not set",
            self.role_select(
                functools.partial(self.choose, column),
                role,
                assignable=False,
                clearable=not self.on,
                placeholder=f"Select the {region} helper role",
            ),
        )

    def panels_line(self):
        """Gives the line naming the channels whose request panel stays the last message."""
        listed = ", ".join(f"<#{channel}>" for channel in self.sticky)
        return panels.Setting(
            "Sticky Panels",
            listed or f"None. Send a panel with {SlashCommand('co-op panel')}.",
        )

    def reputation_line(self):
        """Gives the line saying how reputation is set, with the button to its own panel."""
        if self.most is None:
            value = panels.state(False)
        else:
            count = self.rewards
            value = (
                f"{panels.ON_DOT} On, up to {texts.points(self.most)} at once, "
                f"{count} role reward{'' if count == 1 else 's'}"
            )
        return panels.Setting(
            "Reputation",
            value,
            self.opens("Manage Reputation", ReputationPanel),
        )

    def off_warning(self):
        """Names what turning off deletes."""
        return (
            "Turn off co-op in this server? This deletes the saved request channel "
            f"(<#{self.saved['channel_id']}>) and the four helper roles. Panels "
            "already posted will stop taking requests."
        )

    async def turn_on(self, interaction):
        """Saves the channel and roles selected so far, once all five are there."""
        if not await self.may(interaction):
            return
        chosen = [self.draft.get(column) for column in store.COLUMNS]
        if not all(chosen):
            return await say(interaction, NOT_COMPLETE)
        if not self.guild.me.guild_permissions.manage_channels:
            return await say(interaction, NO_MANAGE_CHANNELS)
        await store.enable(self.pool, self.guild.id, *chosen)
        self.draft = {}

    async def may(self, interaction) -> bool:
        """Tells whether the member may set co-op up, as /co-op setup asked; says so when not."""
        if interaction.permissions.manage_messages:
            return True
        await say(interaction, MEMBER_NEEDS)
        return False

    async def turn_off(self, interaction):
        """Deletes the server's channel and helper roles."""
        await store.disable(self.pool, self.guild.id)

    async def choose(self, column, interaction, picked):
        """Keeps a selected channel or role: saved at once with co-op on, else held for Turn On."""
        if not await self.may(interaction):
            return
        if await store.server(self.pool, self.guild.id) is None:
            self.draft[column] = picked and picked.id
        elif picked is None:
            await say(interaction, KEEP_ONE)
        else:
            await store.change(self.pool, self.guild.id, column, picked.id)


async def setup(bot):
    pass
