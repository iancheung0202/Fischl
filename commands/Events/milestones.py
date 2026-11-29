"""Server milestones: the /milestones list, and the private panel admins edit them in."""

import functools

import discord
from discord import app_commands
from discord.ext import commands
from discord.ui import TextDisplay

from commands.Events.buy import DRAFT
from commands.Events.config import CURRENCY_INFO
from commands.Events.helperFunctions import (
    add_milestone,
    get_milestone_by_name,
    get_milestones_list,
    get_user_inventory,
    migrate_milestone_reward,
    remove_milestone_by_name,
    revoke_all_milestone_holders,
    sync_milestone_holders,
    update_milestone_field,
    update_milestone_threshold,
)
from commands.Events.shop import (
    ADMINS_ONLY,
    BAD_NAME,
    EMOJIS,
    GAP,
    HANG,
    HIDDEN,
    NAME_SHOWN,
    NO_ROLE,
    TEXT_SHOWN,
    TITLE_ONLY,
    UNNAMED,
    Editor,
    Listing,
    clip,
    currency_menu,
    get_currency_display,
    is_admin,
    is_role,
    plain_name,
    read_amount,
    read_funds,
    shown_name,
    wallet_line,
)
from shared.Utility import panels
from utils.commands import SlashCommand
from utils.replies import NO, YES, failed, say

# A milestone is [description, reward, threshold, currency]; the reward is a title or a role ID.
SORTS = {
    "Amount, Low to High": ("amount", False, EMOJIS[0]),
    "Amount, High to Low": ("amount", True, EMOJIS[1]),
    "Name, A to Z": ("name", False, EMOJIS[2]),
    "Name, Z to A": ("name", True, EMOJIS[3]),
}
DEFAULT_SORT = "Amount, High to Low"
# The longest name, description and amount an admin can type, and the largest amount the database keeps.
NAME_LIMIT, DESCRIPTION_LIMIT, AMOUNT_LIMIT, LARGEST = 100, 200, 10, 2**63 - 1
# How much of a description the members' list shows, so eight of the longest fit one message.
LIST_SHOWN = 140
NO_DESCRIPTION = "Reached milestone"
BAD_AMOUNT = (
    f"{NO} The amount must be a whole number above zero. You can write it like"
    " `1500`, `2.5k` or `3m`."
)
TAKEN = f"{NO} There is already a milestone with that name. Pick another name."
MILESTONE_GONE = f"{NO} That milestone no longer exists."
KEEP_ROLE = (
    f"{NO} To turn this back into a title, type one with **Change Name**. Nothing was"
    " changed."
)


def is_draft(milestone) -> bool:
    """Says whether a milestone is an unnamed leftover of the old editor."""
    return str(milestone[1]).startswith(DRAFT)


def summary(milestone) -> str:
    """Gives a milestone's amount on one line, for the admins' list."""
    text = f"{get_currency_display(milestone[3])} **{int(milestone[2]):,}**"
    return f"{text}, {UNNAMED}" if is_draft(milestone) else text


def members(count: int) -> str:
    """Gives a number of members in words."""
    return f"{count:,} member{'' if count == 1 else 's'}"


def recheck(result: dict):
    """Gives the sentence saying who gained or lost a milestone after an edit, or None when nobody did."""
    parts = []
    if result["awarded"]:
        parts.append(f"gave it to {members(result['awarded'])} over the amount")
    if result["revoked"]:
        parts.append(f"took it from {members(result['revoked'])} under it")
    if not parts:
        return None
    return f"{YES} I rechecked this milestone and {' and '.join(parts)}."


def progress(have: int, amount: int) -> str:
    """Gives how far a balance is towards an amount, as a percentage."""
    done = max(0, min(have, amount)) * 100 // amount if amount > 0 else 100
    return f"`{done}%`"


class MilestoneView(Listing):
    """The /milestones list: every milestone, its amount and whether the member earned it."""

    command = "milestones"
    color = discord.Color.pink()
    edit_label = "Edit Milestones"
    amount_word = "Threshold"
    sorts = SORTS
    default_sort = DEFAULT_SORT

    async def load(self) -> None:
        """Reads the milestones, what the member holds and what they have earned towards the rest."""
        pool, gid, uid = self.pool, self.guild.id, self.owner_id
        milestones = await get_milestones_list(pool, gid)
        self.entries = [one for one in milestones if not is_draft(one)]
        self.owned = {held[0] for held in await get_user_inventory(pool, uid, gid)}
        used = {milestone[3] for milestone in self.entries}
        self.funds = await read_funds(pool, uid, gid, used)

    def currency_of(self, entry) -> str:
        """Gives the currency a milestone counts."""
        return entry[3]

    def amount_of(self, entry) -> int:
        """Gives the amount a milestone is reached at."""
        return int(entry[2])

    def name_of(self, entry):
        """Gives a milestone's reward as stored."""
        return entry[1]

    def heading(self) -> str:
        """Gives the title and the lines under it: how milestones work, the member's balances and how many they earned."""
        lines = [
            f"## {clip(self.guild.name, NAME_SHOWN)}'s Server Milestones",
            f"{HANG} *Unlike {SlashCommand('shop')} items, all milestones cost `0`.*",
            f"{HANG} *You earn these roles and titles automatically when you reach"
            " each threshold, and you keep the earlier ones.*",
        ]
        if self.funds:
            earned = sum(one[1] in self.owned for one in self.entries)
            lines.append(
                f"{HANG} *{self.member.mention}, you have {wallet_line(self.funds)}."
                f" You earned `{earned}` of `{len(self.entries)}`.*"
            )
        return "\n".join(lines)

    def nothing(self) -> str:
        """Says there are no milestones, or that the filter left none."""
        if self.entries:
            uses = get_currency_display(self.currency)
            return (
                f"### No Milestones Found\nNo milestone uses {uses}. Pick another"
                " currency in the filter."
            )
        if self.admin:
            return "### No Milestones Yet\nAdd the first one with **Edit Milestones**."
        return "### No Milestones Yet\nAn admin can add the first one."

    def row(self, place, milestone):
        """Gives one milestone as the old list did, with whether the member earned it or how far they are."""
        description, reward, threshold, currency = milestone
        amount = int(threshold)
        name = plain_name(self.guild, reward).removeprefix("@")
        lines = [f"**{place}{GAP} {name}**"]
        if is_role(reward):
            lines.append(f"> **Role:** {shown_name(self.guild, reward)}")
        if f"{description}".strip():
            lines.append(f"> **Description:** {clip(description, LIST_SHOWN)}")
        lines.append(f"> **Threshold:** {get_currency_display(currency)} `{amount:,}`")
        if reward in self.owned:
            lines.append(f"> **Earned:** {YES}")
        else:
            have = self.funds.get(currency, 0)
            lines.append(f"> **Progress:** {progress(have, amount)}")
        return TextDisplay("\n".join(lines))

    async def edit(self, interaction: discord.Interaction) -> None:
        """Opens the admin panel for whoever may edit the milestones."""
        if not is_admin(interaction):
            return await say(interaction, ADMINS_ONLY)
        await MilestoneAdmin.open(interaction)


class MilestoneAdmin(Editor):
    """The private panel admins edit milestones in: the list of them, and one milestone's settings once it is opened."""

    listing = "🏆 Milestones"
    about = "Members earn these titles and roles when their balance reaches an amount."

    def __init__(self, interaction: discord.Interaction):
        super().__init__(interaction)
        self.pool = interaction.client.pool
        # The stored reward of the milestone whose settings are shown; None shows the list.
        self.opened = None

    async def load(self) -> None:
        """Reads the server's milestones."""
        self.milestones = await get_milestones_list(self.pool, self.guild.id)
        self.milestone = next(
            (one for one in self.milestones if one[1] == self.opened), None
        )
        if self.milestone is None:
            self.opened = None
        self.title, self.intro = self.listing, self.about
        if self.milestone:
            self.title = f"🏆 {plain_name(self.guild, self.milestone[1])}"
            self.intro = HIDDEN if is_draft(self.milestone) else ""

    def settings(self) -> list:
        """Lists the milestones, or the settings of the opened one."""
        if self.milestone:
            return self.milestone_settings(self.milestone)
        boxes = [
            panels.box("Name", max_length=NAME_LIMIT),
            panels.box("Amount", max_length=AMOUNT_LIMIT),
            panels.box(
                "Description", required=False, long=True, max_length=DESCRIPTION_LIMIT
            ),
        ]
        rows = [
            panels.Setting(
                "Add Milestone",
                f"A title earned with {CURRENCY_INFO['guild_mora']['label']}",
                self.form("Add Milestone", "Add Milestone", boxes, self.add),
            ),
            panels.Note(
                "Members already over the amount get it at once. Edit a milestone to"
                " give a role or count another currency."
            ),
        ]
        for milestone in self.milestones:
            rows.append(
                panels.Setting(
                    plain_name(self.guild, milestone[1]),
                    summary(milestone),
                    self.button(
                        "Edit", functools.partial(self.open_milestone, milestone[1])
                    ),
                )
            )
        return rows

    def milestone_settings(self, milestone) -> list:
        """Lists one milestone's name, role, description, amount and currency, and the ways out."""
        description, reward, threshold, currency = milestone
        reward, role = str(reward), None
        if is_role(reward):
            role = self.guild.get_role(int(reward))
        draft = is_draft(milestone)
        typed = "" if draft or is_role(reward) else reward
        return [
            panels.Setting(
                "Name",
                "Not set" if draft else f"**{shown_name(self.guild, reward)}**",
                self.form(
                    "Change Name",
                    "Name",
                    [panels.box("Name", typed, max_length=NAME_LIMIT)],
                    self.rename,
                ),
            ),
            panels.Setting(
                "Role",
                shown_name(self.guild, reward) if is_role(reward) else TITLE_ONLY,
                self.role_select(self.set_role, role and role.id),
            ),
            panels.Setting(
                "Description",
                (
                    clip(description, TEXT_SHOWN)
                    if f"{description}".strip()
                    else "Not set"
                ),
                self.form(
                    "Change Description",
                    "Description",
                    [
                        panels.box(
                            "Description",
                            f"{description}"[:DESCRIPTION_LIMIT],
                            True,
                            required=False,
                            max_length=DESCRIPTION_LIMIT,
                        )
                    ],
                    self.set_description,
                ),
            ),
            panels.Setting(
                "Amount",
                f"{get_currency_display(currency)} **{int(threshold):,}**",
                self.form(
                    "Change Amount",
                    "Amount",
                    [
                        panels.box(
                            "Amount",
                            f"{threshold}"[:AMOUNT_LIMIT],
                            max_length=AMOUNT_LIMIT,
                        )
                    ],
                    self.set_amount,
                ),
            ),
            panels.Setting(
                "Currency",
                CURRENCY_INFO.get(currency, {}).get("label", "Not set"),
                currency_menu(currency, self.set_currency, self),
            ),
            panels.Setting(
                "Remove Milestone",
                "Members who earned it lose it",
                self.button(
                    "Remove Milestone", self.remove, discord.ButtonStyle.danger
                ),
            ),
        ]

    async def open_milestone(self, reward, interaction) -> None:
        """Shows one milestone's settings."""
        self.opened = reward

    async def current(self, interaction):
        """Gives the opened milestone as stored now, or says it is gone and gives None."""
        milestone = self.opened is not None and await get_milestone_by_name(
            self.pool, self.guild.id, self.opened
        )
        if not milestone:
            await say(interaction, MILESTONE_GONE)
            return None
        return milestone

    async def name_problem(self, name: str, current=None):
        """Gives why a typed name cannot be used, or None."""
        if not name or name.startswith(DRAFT):
            return BAD_NAME
        if name.isdigit() and not self.guild.get_role(int(name)):
            return NO_ROLE
        if name != current and await get_milestone_by_name(
            self.pool, self.guild.id, name
        ):
            return TAKEN
        return None

    async def sync(self, interaction, reward) -> None:
        """Gives the milestone to members who now qualify, takes it from those who do not, and says how many."""
        milestone = await get_milestone_by_name(self.pool, self.guild.id, reward)
        if not milestone:
            return
        result = await sync_milestone_holders(self.pool, self.guild, milestone)
        said = recheck(result)
        if said:
            await say(interaction, said)

    async def add(self, interaction, name, amount, description) -> None:
        """Adds a complete milestone, gives it to members who already qualify and shows its settings."""
        name = name.strip()
        problem = await self.name_problem(name)
        threshold = read_amount(amount, LARGEST)
        if not problem and threshold is None:
            problem = BAD_AMOUNT
        if problem:
            return await say(interaction, problem)
        await add_milestone(
            self.pool,
            self.guild.id,
            name,
            description.strip() or NO_DESCRIPTION,
            threshold,
        )
        self.opened = name
        await self.sync(interaction, name)

    async def rename(self, interaction, typed) -> None:
        """Saves a new name, a title or the ID of a role of this server, and moves its holders over."""
        typed = typed.strip()
        milestone = await self.current(interaction)
        if not milestone:
            return
        old = milestone[1]
        problem = await self.name_problem(typed, old)
        if problem:
            return await say(interaction, problem)
        await update_milestone_field(self.pool, self.guild.id, old, "name", typed)
        await migrate_milestone_reward(self.pool, self.guild, old, typed)
        self.opened = typed
        await self.sync(interaction, typed)

    async def set_role(self, interaction, role) -> None:
        """Gives the picked role in place of the title."""
        milestone = await self.current(interaction)
        if not milestone:
            return
        if role is None:
            if is_role(milestone[1]):
                await say(interaction, KEEP_ROLE)
            return
        await self.rename(interaction, str(role.id))

    async def set_description(self, interaction, typed) -> None:
        """Saves the description; an empty one is stored as the stock sentence."""
        milestone = await self.current(interaction)
        if milestone:
            await update_milestone_field(
                self.pool,
                self.guild.id,
                milestone[1],
                "description",
                typed.strip() or NO_DESCRIPTION,
            )

    async def set_amount(self, interaction, typed) -> None:
        """Saves the amount, then rechecks who holds the milestone."""
        milestone = await self.current(interaction)
        if not milestone:
            return
        threshold = read_amount(typed, LARGEST)
        if threshold is None:
            return await say(interaction, BAD_AMOUNT)
        await update_milestone_threshold(
            self.pool, self.guild.id, milestone[1], threshold
        )
        await self.sync(interaction, milestone[1])

    async def set_currency(self, interaction, value) -> None:
        """Saves the currency the amount is counted in, then rechecks who holds the milestone."""
        milestone = await self.current(interaction)
        if not milestone or value not in CURRENCY_INFO:
            return
        await update_milestone_field(
            self.pool, self.guild.id, milestone[1], "currency_type", value
        )
        await self.sync(interaction, milestone[1])

    async def remove(self, interaction) -> None:
        """Asks, then deletes the milestone, takes it from everyone who holds it and shows the list."""
        milestone = await self.current(interaction)
        if not milestone:
            return
        shown = plain_name(self.guild, milestone[1])
        press = await self.ask(
            interaction,
            f"Remove **{shown}** and take it from every member who earned it? This"
            " can't be undone.",
            "Remove Milestone",
        )
        if press is None:
            return
        await press.response.defer()
        await remove_milestone_by_name(self.pool, self.guild.id, milestone[1])
        revoked = await revoke_all_milestone_holders(
            self.pool, self.guild, milestone[1]
        )
        self.opened = None
        done = f"{YES} Milestone removed."
        if revoked:
            done += f" I also took it from {members(revoked)} who had it."
        await press.edit_original_response(content=done, view=None)


class Milestones(commands.Cog):
    """The /milestones command."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="milestones",
        description="See the server milestones and which ones you earned",
    )
    async def milestones(self, interaction: discord.Interaction) -> None:
        await MilestoneView.open(interaction, public=True)

    @milestones.error
    async def milestones_error(self, interaction: discord.Interaction, error):
        """Tells the member the milestones could not be opened."""
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Milestones(bot))
