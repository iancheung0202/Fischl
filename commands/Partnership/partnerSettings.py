"""The /partner settings panel, and the panels it opens for groups, partners, the posted panel and the blacklist."""

import asyncio
import contextlib
import datetime
import functools
import re

import discord

from commands.Partnership.partnerPanel import (
    BLURPLE,
    _log_action,
    _update_panel,
    clear,
    delete_panel,
    groups_of,
    invite_code,
    invite_url,
    lookup,
    panel_messages,
    plural,
    read,
    ref,
    send_panel,
    trouble,
)
from shared.Utility import designer, panels, pickers, times
from utils.commands import SlashCommand
from utils.replies import NO, WENT_WRONG, YES, listed, log, say

# What I need where requests open as private threads, where the panel is kept and where actions are logged.
REQUESTS = (
    "view_channel",
    "send_messages",
    "embed_links",
    "read_message_history",
    "create_private_threads",
    "send_messages_in_threads",
)
PANEL = ("view_channel", "send_messages", "embed_links", "read_message_history")
LOG = ("view_channel", "send_messages", "embed_links")
# The channels a server must choose before partnerships turn on, in the order I post in them.
PLACES = {
    "panel_channel": "the panel channel",
    "log_channel": "the log channel",
    "request_channel": "the request channel",
}
REQUIRED = {**PLACES, "partner_role": "the partner role"}
MANAGER = "partner_manager_role_id"
THREADS_PICTURE = "https://media.discordapp.net/attachments/1106727534479032341/1366102857366896781/thread_instructions.png?ex=680fb9ee&is=680e686e&hm=4a80c4dda380d4b3e5ef7781576a9be6981e909a0179780e50dc605b1a4570c1&="
NAME = re.compile(r"[\w-]+")
LISTED = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
# The longest name shown on a line, and the longest a new name, title or text around a partner may be.
SHOWN, NAME_LIMIT, TITLE_LIMIT, EDGE_LIMIT = 40, 100, 256, 100
# The groups one menu offers next to All Groups and More Groups.
MENU = 23
ALL, MORE = "all", "more"
CHANNEL_GONE = "The saved channel no longer exists. Select a new one."
ROLE_GONE = "The saved role no longer exists. Select a new one."
NOT_READY = f"{NO} Before I can turn partnerships on, select {{}}."
KEEP_ONE = f"{NO} Partnerships need this while they are on. Select another one instead."
COULD_NOT_POST = (
    f"{NO} Your settings were saved, but I couldn't post in {{}}. Check that I can"
    " send messages and embed links there. You can send the panel again under"
    " **Manage Panel**."
)
NEEDS_MESSAGES = f"{NO} You need the **Manage Messages** permission to use this."
BAD_NAME = f"{NO} A group name can only have letters, numbers, underscores and hyphens."
NAME_TAKEN = f"{NO} A group with that name already exists."
GROUP_GONE = f"{NO} That group no longer exists."
PARTNER_GONE = f"{NO} That partner was already removed."
NO_NAME = f"{NO} Type the partner's name."
EXPIRES = f"{NO} That invite link expires. Use one that never expires."
NOT_SENT = f"{NO} I couldn't send the panel. Check that I can send messages and embed links in {{}}, and that every color and image link in your groups is valid."
PANEL_LOST = (
    f"{NO} The panel's channel no longer exists. Send a new panel with **Send Panel**."
)
TURNED_OFF = f"{NO} Partnerships are turned off in this server. Turn them on first."
ALREADY_OFF = f"{NO} Partnerships are already turned off in this server."
NOT_IN_SERVER = f"{NO} That member isn't in this server."


def select_again(what):
    """Gives the refusal for a saved role or channel that is not set or no longer exists."""
    return f"{NO} The {what} is not set or no longer exists. Select one in {SlashCommand('partner settings')}."


def cut(text, limit=SHOWN):
    """Gives a stored name on one line, short enough to show."""
    text = " ".join(f"{text}".split())
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


def plain(text, limit=SHOWN):
    """Gives a stored name cut short, with its markdown shown as typed."""
    return discord.utils.escape_markdown(cut(text, limit))


def typed_over(typed, kept, limit):
    """Gives what was typed, or the stored text when its box showed it cut short and it was left as it was."""
    return kept if len(kept) > limit and typed == kept[:limit] else typed


def as_id(value):
    """Gives a stored role or channel ID as a number, or None when nothing usable is stored."""
    return int(value) if f"{value}".isdigit() else None


def where(guild, posted):
    """Says where the posted panel is, or that there is none."""
    sent = panel_messages(posted) if posted else []
    if not sent:
        return "Not sent yet."
    channel = posted.get("channel_id")
    if guild.get_channel(channel) is None:
        return "Its channel no longer exists."
    return f"In <#{channel}>, {plural(len(sent), 'message')}."


def log_note():
    """Gives the note that tells the log channel what it is for."""
    return discord.Embed(
        description="📝 Partnership actions will be logged in this channel.",
        color=0x5865F2,
    )


def instructions(guild_id, config, posted):
    """Gives the message that tells the request channel how requests work."""
    sent = panel_messages(posted) if posted else []
    panel = "the panel"
    if sent:
        panel = f"[the panel](https://discord.com/channels/{guild_id}/{posted['channel_id']}/{sent[-1]})"
    embed = discord.Embed(title="How to Request a Partnership", color=0x5865F2)
    embed.add_field(
        name="For Server Representatives",
        value=f"1. Press **Request Partnership** on {panel} in <#{config.get('panel_channel')}>.\n2. Find your thread with the **Threads** <:thread_icon:1366092363822268598> button at the top of this channel, or in the channel sidebar on desktop (hover, then **See All**).",
        inline=False,
    )
    embed.add_field(
        name="For Staff",
        value=f"- Requests are handled in threads. Find them the same way.\n- Use {SlashCommand('partner create')} to open a partnership thread yourself.",
        inline=False,
    )
    embed.set_image(url=THREADS_PICTURE)
    embed.set_footer(text="You can delete or replace this message.")
    return embed


async def post(interaction, keys):
    """Posts what belongs in the newly chosen channels: the panel, the log note, the instructions; names the ones I could not post in."""
    guild = interaction.guild
    config = await read("config", guild.id) or {}
    closed = []
    for key in keys:
        channel = guild.get_channel(config.get(key))
        try:
            if key == "panel_channel":
                await send_panel(guild.id, channel)
            elif key == "log_channel":
                await channel.send(embed=log_note())
            else:
                posted = await read("panels", guild.id)
                await channel.send(embed=instructions(guild.id, config, posted))
        except Exception:
            log.exception("Partnership settings could not post in server %s", guild.id)
            closed.append(f"<#{config.get(key)}>")
    if closed:
        await say(interaction, COULD_NOT_POST.format(listed(closed)))


async def may_edit(interaction) -> bool:
    """Tells whether the member may change partners and the panel's embeds, as the old commands asked; says so when not."""
    if interaction.permissions.manage_messages:
        return True
    await say(interaction, NEEDS_MESSAGES)
    return False


async def repost(interaction) -> None:
    """Updates the posted panel after a change, and says so when that failed."""
    problem = trouble(await _update_panel(interaction.guild.id, interaction.client))
    if problem:
        await say(interaction, problem)


async def record(interaction, action, details) -> None:
    """Writes what the member did to the server's partnership log."""
    await _log_action(
        interaction.client, interaction.guild.id, interaction.user, action, details
    )


async def finish(press, text) -> None:
    """Writes the outcome over a confirm question."""
    await press.edit_original_response(content=text, view=None)


class SubPanel(panels.Panel):
    """A panel opened from the partnership panel; it lists entries and has no status of its own."""

    apology = WENT_WRONG
    status = False

    async def agreed(self, interaction, question, label):
        """Asks before something is deleted; gives the acknowledged press to answer on, or None."""
        press = await self.ask(interaction, question, label)
        if press is not None:
            await press.response.defer()
        return press


class GroupsPanel(SubPanel):
    """The partner groups: the list of them, and one group's settings once it is opened."""

    title = "Partner Groups"
    intro = "Each group is one embed on the partner panel, with its own title, color and partners."

    def __init__(self, interaction):
        super().__init__(interaction)
        # The name of the group whose settings are shown; None shows the list.
        self.opened = None

    async def load(self):
        """Reads the server's groups and partners."""
        self.groups = await groups_of(self.guild.id)
        self.partners = await read("partners", self.guild.id) or {}
        if self.opened not in self.groups:
            self.opened = None

    def count(self, name):
        """Gives how many partners a group has."""
        return sum(one.get("category") == name for one in self.partners.values())

    def settings(self):
        """Lists the groups, or the settings of the opened one."""
        if self.opened:
            return self.group_settings(self.opened, self.groups[self.opened])
        boxes = [
            panels.box("Name", max_length=NAME_LIMIT),
            panels.box("Title on the Panel", required=False, max_length=TITLE_LIMIT),
        ]
        rows = [
            panels.Setting(
                "Add Group",
                "A group has a short name for staff, made of letters, numbers,"
                " underscores and hyphens, and a title that the panel shows.",
                self.form("Add Group", "Add Group", boxes, self.add_group),
            )
        ]
        for name, group in self.groups.items():
            rows.append(
                panels.Setting(
                    plain(group.get("title", name)),
                    f"`{cut(name)}`, {plural(self.count(name), 'partner')}",
                    self.button(
                        "Manage Group", functools.partial(self.open_group, name)
                    ),
                )
            )
        return rows

    def group_settings(self, name, group):
        """Lists one group's name, look, the text around its partners, and the ways out."""
        before, after = group.get("prefix", ""), group.get("suffix", "")
        shade = pickers.color_name(designer.partner_color(group.get("color")))
        picture = "a thumbnail" if group.get("thumbnail") else "no thumbnail"
        typed = [panels.box("Name", name[:NAME_LIMIT], max_length=NAME_LIMIT)]
        around = [
            panels.box(
                "Text Before Each Partner",
                before[:EDGE_LIMIT],
                required=False,
                max_length=EDGE_LIMIT,
            ),
            panels.box(
                "Text After Each Partner",
                after[:EDGE_LIMIT],
                required=False,
                max_length=EDGE_LIMIT,
            ),
        ]
        return [
            panels.Setting(
                "Group Name",
                f"`{cut(name)}`\n-# Only staff see the name. The panel shows the title.",
                self.form("Change Name", "Group Name", typed, self.rename_group),
            ),
            panels.Setting(
                "Look",
                f"Titled **{plain(group.get('title', name))}**, {shade}, {picture}",
                self.button("Edit Look", self.edit_look),
            ),
            panels.Setting(
                "Text Around Each Partner",
                f"Before, {f'`{cut(before)}`' if before else 'nothing'}."
                f" After, {f'`{cut(after)}`' if after else 'nothing'}.",
                self.form(
                    "Change Text", "Text Around Each Partner", around, self.set_text
                ),
            ),
            panels.Setting(
                "Remove Group",
                f"Deletes this group and its {plural(self.count(name), 'partner')}.",
                self.button(
                    "Remove Group", self.remove_group, discord.ButtonStyle.danger
                ),
            ),
            panels.Setting(
                "All Groups",
                "Go back to the list of groups.",
                self.button("Show Groups", self.close_group),
            ),
        ]

    async def open_group(self, name, interaction):
        """Shows one group's settings."""
        self.opened = name

    async def close_group(self, interaction):
        """Shows the list of groups again."""
        self.opened = None

    async def current(self, interaction):
        """Gives the opened group's name and record as stored now, or says it is gone and gives None twice."""
        name = self.opened
        group = name and await asyncio.to_thread(
            ref("categories", self.guild.id).child(name).get
        )
        if not group:
            await say(interaction, GROUP_GONE)
            return None, None
        return name, group

    async def add_group(self, interaction, name, title):
        """Creates a group with the usual look, then shows its settings."""
        name, title = name.strip(), title.strip()
        if not NAME.fullmatch(name):
            return await say(interaction, BAD_NAME)
        groups = await groups_of(self.guild.id)
        if name.lower() in (known.lower() for known in groups):
            return await say(interaction, NAME_TAKEN)
        group = {
            "title": title or name,
            "color": BLURPLE,
            "prefix": "-",
            "suffix": "",
            "created_at": datetime.datetime.now().timestamp(),
        }
        await asyncio.to_thread(ref("categories", self.guild.id).child(name).set, group)
        self.opened = name
        details = {
            "Group Name": name,
            "Title": group["title"],
            "Color": BLURPLE,
            "Prefix": "-",
            "Suffix": "None",
            "Thumbnail": "None",
        }
        await record(interaction, "Group Created", details)

    async def rename_group(self, interaction, typed):
        """Gives the opened group a new name and moves its partners to it."""
        old, group = await self.current(interaction)
        new = typed_over(typed.strip(), old or "", NAME_LIMIT)
        if not group or new == old:
            return
        if not NAME.fullmatch(new):
            return await say(interaction, BAD_NAME)
        groups = ref("categories", self.guild.id)
        taken = (known.lower() for known in await groups_of(self.guild.id))
        if new.lower() != old.lower() and new.lower() in taken:
            return await say(interaction, NAME_TAKEN)
        partners = ref("partners", self.guild.id)
        moved = {
            f"{key}/category": new
            for key, one in (await asyncio.to_thread(partners.get) or {}).items()
            if one.get("category") == old
        }
        await asyncio.to_thread(groups.child(new).set, group)
        if moved:
            await asyncio.to_thread(partners.update, moved)
        await asyncio.to_thread(groups.child(old).delete)
        self.opened = new
        await repost(interaction)
        details = {"Original Name": old, "New Name": new}
        await record(interaction, "Group Edited", details)

    async def set_text(self, interaction, before, after):
        """Saves the text shown before and after each partner of the opened group."""
        name, group = await self.current(interaction)
        if not group:
            return
        changes = {
            "prefix": typed_over(before.strip(), group.get("prefix", ""), EDGE_LIMIT),
            "suffix": typed_over(after.strip(), group.get("suffix", ""), EDGE_LIMIT),
        }
        await asyncio.to_thread(
            ref("categories", self.guild.id).child(name).update, changes
        )
        await repost(interaction)
        await record(interaction, "Group Edited", {"Group Name": name, **changes})

    async def edit_look(self, interaction):
        """Opens the designer on the opened group's embed: its title, color and thumbnail."""
        name, group = await self.current(interaction)
        if not group:
            return
        await designer.open(
            interaction,
            designer.PARTNER_PANEL.load(group),
            save=functools.partial(self.save_look, name, group),
            done=self.refresh,
            parts=("title", "color", "thumbnail"),
            title="Group Embed",
            empty_ok=True,
        )

    async def save_look(self, name, group, interaction, message):
        """Keeps the designed title, color and thumbnail; a group without a title is titled by its name."""
        made = designer.PARTNER_PANEL.dump(message, group)
        title = made.get("title") or name
        changes = {}
        if title != group.get("title", name):
            changes["title"] = title
        if made.get("thumbnail") != group.get("thumbnail"):
            changes["thumbnail"] = made.get("thumbnail")
        if made.get("color") != group.get("color"):
            changes["color"] = made.get("color")
        if not changes:
            return
        stored = ref("categories", self.guild.id).child(name)
        if not await asyncio.to_thread(stored.get):
            return GROUP_GONE
        await asyncio.to_thread(stored.update, changes)
        await repost(interaction)
        await record(interaction, "Group Edited", {"Group Name": name, **changes})

    async def remove_group(self, interaction):
        """Deletes the opened group and its partners, once the member confirms."""
        name, group = await self.current(interaction)
        if not group:
            return
        self.partners = await read("partners", self.guild.id) or {}
        press = await self.agreed(
            interaction,
            f"Delete the group `{cut(name)}` and its {plural(self.count(name), 'partner')}? This can't be undone.",
            "Delete Group",
        )
        if press is None:
            return
        partners = ref("partners", self.guild.id)
        gone = {
            key: None
            for key, one in (await asyncio.to_thread(partners.get) or {}).items()
            if one.get("category") == name
        }
        if gone:
            await asyncio.to_thread(partners.update, gone)
        await asyncio.to_thread(ref("categories", self.guild.id).child(name).delete)
        await _update_panel(self.guild.id, interaction.client)
        details = {"Group Name": name, "Partners Deleted": len(gone)}
        await record(interaction, "Group Removed", details)
        await finish(
            press,
            f"{YES} Group `{cut(name)}` and its {plural(len(gone), 'partner')} were deleted.",
        )


class PartnersPanel(SubPanel):
    """The partners: adding one or many to a group, giving the partner role, and removing."""

    title = "Partners"
    intro = "The servers and bots listed on your partner panel, by group."

    def __init__(self, interaction):
        super().__init__(interaction)
        # The group whose partners are shown and added to; None shows every partner.
        self.chosen = None
        # Which part of a long list of groups the menu offers.
        self.window = 0
        self.started = False
        # What Find Partner was given; only partners with it in their name or invite are shown.
        self.sought = ""

    async def load(self):
        """Reads the server's groups, partners and partner role."""
        guild_id = self.guild.id
        self.groups = await groups_of(guild_id)
        self.partners = await read("partners", guild_id) or {}
        config = await read("config", guild_id) or {}
        self.role = self.guild.get_role(as_id(config.get("partner_role")) or 0)
        if len(self.groups) == 1 and not self.started:
            self.chosen = next(iter(self.groups))
        self.started = True
        if self.chosen not in self.groups:
            self.chosen = None

    def titled(self, name):
        """Gives a group's title as stored."""
        return self.groups[name].get("title", name)

    def settings(self):
        """Lists the group menu, the ways to add, the partner role and the partners shown."""
        if not self.groups:
            rows = [
                panels.Setting(
                    "Group",
                    "There are no groups yet. A partner goes into a group, so add"
                    " one under **Manage Groups** first.",
                )
            ]
        else:
            rows = [self.menu_line(), *self.adding()]
        if self.role:
            rows.append(
                panels.Setting(
                    "Give Partner Role",
                    f"Select a partner's representative to give them {self.role.mention}.",
                    self.member_select(),
                )
            )
        return rows + self.entries()

    def menu_line(self):
        """Gives the line with the menu that chooses the group shown and added to."""
        names = list(self.groups)
        self.window %= -(-len(names) // MENU)
        start = self.window * MENU
        self.offered = names[start : start + MENU]
        choices = {ALL: "All Groups"}
        for number, name in enumerate(self.offered):
            choices[f"{number}"] = cut(self.titled(name), 80)
        if len(names) > MENU:
            choices[MORE] = "More Groups"
        current = ALL
        if self.chosen in self.offered:
            current = f"{self.offered.index(self.chosen)}"
        shown = (
            f"Showing **{plain(self.titled(self.chosen))}**."
            if self.chosen
            else "Showing every group. Select one to add partners to it."
        )
        menu = self.choice(
            self.choose_group, choices, current, placeholder="Select a group"
        )
        return panels.Setting("Group", shown, menu)

    def adding(self):
        """Gives the lines that add one partner or many to the chosen group."""
        if not self.chosen:
            return []
        one = [
            panels.box("Name"),
            panels.box("Invite Link, or a Bot's Application ID"),
        ]
        many = [panels.box("Partners, One on Each Line", long=True)]
        return [
            panels.Setting(
                "Add Partner",
                "Takes a server's invite link that never expires, or a bot's application ID.",
                self.gated("Add Partner", "Add Partner", one, self.add_partner),
            ),
            panels.Setting(
                "Add Many Partners",
                "Takes a list with one partner on each line, written as"
                " `[Server Name](invite link)`.",
                self.gated("Add Many", "Add Many Partners", many, self.add_many),
            ),
        ]

    def gated(self, label, title, boxes, handler):
        """Gives a button that opens a form only for a member who may change partners."""
        made = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary)
        made.callback = functools.partial(self.open_form, title, boxes, handler)
        return made

    async def open_form(self, title, boxes, handler, interaction):
        """Opens a form, unless the member lacks Manage Messages."""
        if await may_edit(interaction):
            await self.show_form(title, boxes, handler, interaction)

    def finding(self):
        """Gives the line that narrows the partners shown to a name or an invite."""
        typed = [
            panels.box("Name or Invite", self.sought, required=False, max_length=100)
        ]
        sought = cut(self.sought).replace("`", "'")
        shown = (
            f"Showing partners with `{sought}` in their name or invite."
            if self.sought
            else "Shows only the partners with a name or an invite you type."
        )
        return panels.Setting(
            "Find Partner",
            f"{shown}\n-# Send the form empty to show every partner again.",
            self.form("Find Partner", "Find Partner", typed, self.find),
        )

    async def find(self, interaction, typed):
        """Keeps what to look for and goes back to the first page."""
        self.sought = typed.strip()
        self.page = 0

    def found(self, partner):
        """Tells whether a partner is in the chosen group and has what Find Partner was given."""
        if self.chosen and partner.get("category") != self.chosen:
            return False
        sought = self.sought.lower()
        return any(
            sought in f"{partner.get(key, '')}".lower() for key in ("name", "invite")
        )

    def entries(self):
        """Gives the Find Partner line, then one line for each partner shown, by name, with its Remove button."""
        if not self.partners:
            return []
        shown = [found for found in self.partners.items() if self.found(found[1])]
        shown.sort(key=lambda found: f"{found[1].get('name', '')}".lower())
        return [self.finding()] + [self.entry(key, one) for key, one in shown]

    def entry(self, key, partner):
        """Gives one partner's line: its name, its link and its group."""
        group = partner.get("category")
        place = (
            f"In {plain(self.titled(group))}"
            if group in self.groups
            else "In a group that no longer exists, so it is not on the panel"
        )
        return panels.Setting(
            plain(partner.get("name") or "No name"),
            f"<{cut(invite_url(partner.get('invite', '')), 120)}>\n-# {place}",
            self.button("Remove Partner", functools.partial(self.remove_partner, key)),
        )

    def member_select(self):
        """Gives the select that gives the picked member the partner role."""
        select = discord.ui.UserSelect(placeholder="Select a member")
        select.callback = functools.partial(self.pick_member, select)
        return select

    async def pick_member(self, select, interaction):
        """Hands the picked member to the handler that gives the role."""
        await self.act(self.give_role, interaction, select.values[0])

    async def choose_group(self, interaction, value):
        """Shows another group, every group, or the next part of the menu."""
        if value == MORE:
            self.window += 1
            return
        self.chosen = None if value == ALL else self.offered[int(value)]
        self.page = 0

    async def give_role(self, interaction, member):
        """Gives a partner's representative the partner role."""
        if not await may_edit(interaction):
            return
        if not isinstance(member, discord.Member):
            return await say(interaction, NOT_IN_SERVER)
        problem = (
            pickers.role_problem(self.role, self.guild.me)
            if self.role
            else select_again("partner role")
        )
        if problem:
            return await say(interaction, problem)
        try:
            await member.add_roles(self.role)
        except discord.HTTPException:
            log.warning("Partnership role could not be given", exc_info=True)
            return await say(
                interaction,
                f"{NO} I couldn't give {member.mention} the partner role. Check that they are in this server and that the role still exists below my highest role.",
            )
        await say(interaction, f"{YES} {member.mention} now has {self.role.mention}.")

    async def target(self, interaction):
        """Gives the chosen group when the member may add to it and it still exists; says why not otherwise."""
        if not await may_edit(interaction):
            return None
        groups = await groups_of(self.guild.id)
        if self.chosen not in groups:
            await say(interaction, GROUP_GONE)
            return None
        return self.chosen

    def partner(self, interaction, name, code, members, group):
        """Gives the record of a new partner."""
        return {
            "name": name,
            "invite": code,
            "member_count": members,
            "staff_id": interaction.user.id,
            "created_at": int(datetime.datetime.now().timestamp()),
            "category": group,
        }

    async def add_partner(self, interaction, name, invite):
        """Adds a server by its invite link, or a bot by its application ID, to the chosen group."""
        group = await self.target(interaction)
        name, invite = name.strip(), invite.strip()
        if not group:
            return
        if not name:
            return await say(interaction, NO_NAME)
        bot = invite.isdigit()
        code, members = invite, "N/A"
        if not bot:
            code = invite.split("/")[-1]
            data = await lookup(
                interaction,
                invite,
                server=False,
                with_counts="true",
                with_expiration="true",
            )
            if not data:
                return
            if data.get("expires_at", None) is not None:
                return await say(interaction, EXPIRES)
            members = data.get("approximate_member_count", 0)
        added = self.partner(interaction, name, code, members, group)
        await asyncio.to_thread(ref("partners", self.guild.id).push().set, added)
        await repost(interaction)
        details = {
            "Server Name": name,
            "Invite Code": code,
            "Group": group,
            "Member Count": members,
        }
        await record(
            interaction, "Bot Partner Added" if bot else "Partner Added", details
        )
        await say(
            interaction,
            f"{YES} Added **{plain(name)}** to the group `{cut(group)}`.",
        )

    async def add_many(self, interaction, content):
        """Adds every line written as [Server Name](invite link) to the chosen group, and names the lines it skipped."""
        group = await self.target(interaction)
        if not group:
            return
        partners = ref("partners", self.guild.id)
        added, errors = 0, []
        for number, line in enumerate(content.splitlines(), 1):
            if not line.strip():
                continue
            match = LISTED.search(line.strip())
            if not match:
                errors.append(
                    f"Line {number} isn't written as `[Server Name](invite link)`."
                )
                continue
            name = match.group(1).strip()
            code = invite_code(match.group(2).strip())
            if not name:
                errors.append(f"Line {number} needs a name.")
                continue
            if not code:
                errors.append(f"Line {number} has no invite link.")
                continue
            try:
                one = self.partner(interaction, name, code, 0, group)
                await asyncio.to_thread(partners.push().set, one)
                added += 1
            except Exception:
                log.exception("Partnership mass add could not save a partner")
                errors.append(f"Line {number} couldn't be saved.")
        await repost(interaction)
        done = f"{YES if added else NO} Added {plural(added, 'partner')} to the group `{cut(group)}`."
        if errors:
            skipped = "\n".join(errors[:5])
            if len(errors) > 5:
                skipped += f"\nand {len(errors) - 5} more."
            done += f"\n\n**Skipped Lines**\n{skipped}"
        await say(interaction, done)
        details = {"Group": group, "Added": added, "Skipped Lines": len(errors)}
        await record(interaction, "Partners Mass Added", details)

    async def remove_partner(self, key, interaction):
        """Removes one partner, once the member confirms."""
        if not await may_edit(interaction):
            return
        stored = ref("partners", self.guild.id).child(key)
        partner = await asyncio.to_thread(stored.get)
        if not partner:
            return await say(interaction, PARTNER_GONE)
        name = plain(partner.get("name") or "No name")
        press = await self.agreed(
            interaction, f"Remove **{name}** from your partners?", "Remove Partner"
        )
        if press is None:
            return
        await asyncio.to_thread(stored.delete)
        problem = trouble(await _update_panel(self.guild.id, interaction.client))
        details = {
            "Server Name": partner.get("name"),
            "Invite Code": partner.get("invite"),
        }
        await record(interaction, "Partner Removed", details)
        done = f"{YES} **{name}** was removed from the partners."
        await finish(press, f"{done}\n{problem}".strip())


class PostedPanel(SubPanel):
    """The posted partner panel: sending it, updating it, and its header and footer."""

    title = "Partner Panel"
    intro = (
        "The message in your panel channel that lists your partners between a"
        " header and a footer, with the **Request Partnership** button under it."
    )

    async def load(self):
        """Reads the server's settings and where its panel is posted."""
        self.config = await read("config", self.guild.id) or {}
        self.posted = await read("panels", self.guild.id)

    def settings(self):
        """Lists the posted panel, the update and the two embeds staff write."""
        if not self.config:
            return [panels.Setting("Panel", "Turn partnerships on to send a panel.")]
        target = as_id(self.config.get("panel_channel"))
        place = (
            f"**Send Panel** posts a new one in <#{target}>."
            if target
            else "**Send Panel** needs a panel channel. Select one in"
            f" {SlashCommand('partner settings')} first."
        )
        rows = [
            panels.Setting(
                "Posted Panel",
                f"{where(self.guild, self.posted)}\n-# {place} A panel sent before"
                " it stays where it is and no longer updates.",
                self.button("Send Panel", self.send),
            )
        ]
        if self.posted:
            rows.append(
                panels.Setting(
                    "Update",
                    "The panel updates by itself when partners, groups or these"
                    " settings change. You can also update it now.",
                    self.button("Update Now", self.update),
                )
            )
        return rows + [self.edge_line("header"), self.edge_line("footer")]

    def section(self, name):
        """Gives the stored header or footer."""
        return (self.config.get("embed") or {}).get(name) or {}

    def edge_line(self, name):
        """Gives the line of the header or the footer."""
        stored = self.section(name)
        written = stored.get("title") or stored.get("description")
        return panels.Setting(
            name.capitalize(),
            (
                "Opens with a preview."
                if written
                else "Not written yet. The panel shows a hint in its place."
            ),
            self.button(
                f"Edit {name.capitalize()}", functools.partial(self.edit_edge, name)
            ),
        )

    async def send(self, interaction):
        """Posts a new panel in the panel channel."""
        config = await read("config", self.guild.id)
        if not config:
            return await say(interaction, TURNED_OFF)
        channel = self.guild.get_channel(config.get("panel_channel"))
        if not channel:
            return await say(interaction, select_again("panel channel"))
        try:
            sent, embeds = await send_panel(self.guild.id, channel)
        except Exception:
            log.exception("Partnership panel send failed in server %s", self.guild.id)
            return await say(interaction, NOT_SENT.format(channel.mention))
        details = {
            "Channel": channel.mention,
            "Message Count": len(sent),
            "Embed Count": embeds,
        }
        await record(interaction, "Panel Sent", details)

    async def update(self, interaction):
        """Updates the posted panel now and says how it went."""
        if not await read("config", self.guild.id):
            return await say(interaction, TURNED_OFF)
        result = await _update_panel(self.guild.id, interaction.client)
        await say(interaction, result or PANEL_LOST)

    async def edit_edge(self, name, interaction):
        """Opens the designer on the header or the footer."""
        if not await may_edit(interaction):
            return
        stored = self.section(name)
        await designer.open(
            interaction,
            designer.PARTNER_PANEL.load(stored),
            save=functools.partial(self.save_edge, name, stored),
            done=self.refresh,
            parts=designer.PARTNER_PANEL.parts,
            title=f"Panel {name.capitalize()}",
            empty_ok=True,
        )

    async def save_edge(self, name, stored, interaction, message):
        """Keeps the designed header or footer and updates the posted panel."""
        if not await read("config", self.guild.id):
            return TURNED_OFF
        made = designer.PARTNER_PANEL.dump(message, stored)
        if made == stored:
            return
        section = ref("config", self.guild.id).child(f"embed/{name}")
        if made:
            await asyncio.to_thread(section.set, made)
        else:
            await asyncio.to_thread(section.delete)
        result = await _update_panel(self.guild.id, interaction.client)
        if trouble(result):
            return await say(interaction, result)
        changes = {
            key: made.get(key)
            for key in {*made, *stored}
            if made.get(key) != stored.get(key)
        }
        await record(interaction, f"Panel Edited ({name.capitalize()})", changes)


class BlacklistPanel(SubPanel):
    """The servers that may not request a partnership."""

    title = "Partnership Blacklist"
    intro = "A blacklisted server can't send a partnership request here. Staff can still open a thread for it."

    def __init__(self, interaction):
        super().__init__(interaction)
        self.bot = interaction.client

    async def load(self):
        """Reads the blacklisted server IDs."""
        self.servers = sorted(await read("Blacklist", self.guild.id) or {})

    def settings(self):
        """Lists the way to add a server and every blacklisted server."""
        typed = [panels.box("The Server's Invite Link")]
        rows = [
            panels.Setting(
                "Add Server",
                "Takes an invite link to the server.",
                self.form("Add Server", "Blacklist a Server", typed, self.add_server),
            )
        ]
        return rows + [self.entry(*found) for found in enumerate(self.servers, 1)]

    def entry(self, number, server_id):
        """Gives one blacklisted server's line: its name when I am in it, else its ID."""
        known = self.bot.get_guild(as_id(server_id) or 0)
        return panels.Setting(
            f"Blacklisted Server {number}",
            (
                f"**{plain(known.name)}**"
                if known
                else f"I'm not in this server, so I can't see its name. Its ID is `{cut(server_id)}`."
            ),
            self.button(
                "Remove Server", functools.partial(self.remove_server, server_id)
            ),
        )

    async def add_server(self, interaction, invite):
        """Blacklists the server an invite link leads to."""
        data = await lookup(interaction, invite.strip())
        if not data:
            return
        server = data["guild"]
        await asyncio.to_thread(
            ref("Blacklist", self.guild.id).child(server["id"]).set, True
        )
        name = plain(server.get("name") or "", 100)
        await say(
            interaction,
            f"{YES} {f'**{name}**' if name else 'That server'} is now blacklisted from partnerships.",
        )

    async def remove_server(self, server_id, interaction):
        """Takes a server off the blacklist, once the member confirms."""
        known = self.bot.get_guild(as_id(server_id) or 0)
        server = (
            f"**{plain(known.name)}**"
            if known
            else f"the server with the ID `{cut(server_id)}`"
        )
        press = await self.agreed(
            interaction,
            f"Remove {server} from the blacklist? It can send partnership requests again.",
            "Remove Server",
        )
        if press is None:
            return
        await asyncio.to_thread(ref("Blacklist", self.guild.id).child(server_id).delete)
        await finish(
            press,
            f"{YES} {server[0].upper()}{server[1:]} was removed from the blacklist.",
        )


class PartnerPanel(panels.Panel):
    """The /partner settings panel."""

    title = "Partnerships"
    intro = (
        "Other servers ask to partner with the button on your partner panel. Each"
        " request opens a private thread, and the panel lists your partners."
    )
    apology = WENT_WRONG

    def __init__(self, interaction):
        super().__init__(interaction)
        # What was selected while partnerships are off; it is saved in one go by Turn On.
        self.draft = {}

    async def load(self):
        """Reads the server's settings, groups, partners, posted panel and blacklist."""
        guild_id = self.guild.id
        self.config = await read("config", guild_id) or {}
        self.groups = await groups_of(guild_id)
        self.partners = await read("partners", guild_id) or {}
        self.posted = await read("panels", guild_id)
        self.blacklist = await read("Blacklist", guild_id) or {}
        self.on = bool(self.config)

    def now(self, key):
        """Gives what is set for a key: the saved value with partnerships on, else what was selected so far."""
        return as_id((self.config if self.on else self.draft).get(key))

    def settings(self):
        """Lists the three channels, the two roles, the cooldown and the four panels this one opens."""
        return [
            self.channel_line(
                "Request Channel",
                "request_channel",
                REQUESTS,
                "Each request opens a private thread here.",
            ),
            self.channel_line(
                "Panel Channel",
                "panel_channel",
                PANEL,
                "The partner panel is posted here.",
            ),
            self.channel_line(
                "Log Channel",
                "log_channel",
                LOG,
                "Partnership actions are logged here.",
            ),
            self.role_line(
                "Partner Role", "partner_role", "Given to a partner's representative."
            ),
            self.role_line("Manager Role", MANAGER, "Pinged in every new request."),
            self.cooldown_line(),
            *self.opening(),
        ]

    def channel_line(self, name, key, needs, hint):
        """Gives the line of one channel."""
        channel = self.now(key)
        known = channel and self.guild.get_channel(channel)
        value = f"<#{channel}>" if known else CHANNEL_GONE if channel else "Not set"
        return panels.Setting(
            name,
            f"{value}\n-# {hint}",
            self.channel_select(
                functools.partial(self.choose, key),
                channel,
                needs=needs,
                clearable=not self.on,
                types=pickers.TEXT if key == "request_channel" else pickers.POSTABLE,
            ),
        )

    def role_line(self, name, key, hint):
        """Gives the line of one role; only the partner role is given to members."""
        role = self.now(key)
        known = role and self.guild.get_role(role)
        value = f"<@&{role}>" if known else ROLE_GONE if role else "Not set"
        return panels.Setting(
            name,
            f"{value}\n-# {hint}",
            self.role_select(
                functools.partial(self.choose, key),
                role,
                assignable=key != MANAGER,
                clearable=key == MANAGER or not self.on,
            ),
        )

    def cooldown_line(self):
        """Gives the line of the wait between two requests of one member."""
        wait = (self.config if self.on else self.draft).get("user_cooldown") or 0
        typed = panels.box(
            "Wait Between Requests",
            times.format_duration(wait, short=True) if wait else "",
            required=False,
            max_length=50,
        )
        return panels.Setting(
            "Request Cooldown",
            f"{times.format_duration(wait) if wait else 'No wait'}\n-# How long a"
            " member waits before they can send another request.",
            self.form(
                "Change Cooldown", "Request Cooldown", [typed], self.set_cooldown
            ),
        )

    def opening(self):
        """Gives the lines that open the panels for groups, partners, the posted panel and the blacklist."""
        panel = panels.Setting(
            "Partner Panel",
            "Turn partnerships on to send it and write its header and footer.",
        )
        if self.on:
            panel = panels.Setting(
                "Partner Panel",
                where(self.guild, self.posted),
                self.button("Manage Panel", PostedPanel.open),
            )
        return [
            panels.Setting(
                "Groups",
                plural(len(self.groups), "group"),
                self.button("Manage Groups", GroupsPanel.open),
            ),
            panels.Setting(
                "Partners",
                plural(len(self.partners), "partner"),
                self.button("Manage Partners", PartnersPanel.open),
            ),
            panel,
            panels.Setting(
                "Blacklist",
                plural(len(self.blacklist), "server"),
                self.button("Manage Blacklist", BlacklistPanel.open),
            ),
        ]

    def off_warning(self):
        """Names what turning off deletes."""
        return (
            "Turn off the partnership system? This deletes the panel, the settings,"
            f" {plural(len(self.groups), 'group')} and"
            f" {plural(len(self.partners), 'partner')}. Partnership threads and the"
            " blacklist are kept."
        )

    async def turn_on(self, interaction):
        """Saves what was selected so far, once the three channels and the partner role are there, and posts in the channels."""
        if await read("config", self.guild.id):
            return
        missing = [what for key, what in REQUIRED.items() if not self.draft.get(key)]
        if missing:
            return await say(interaction, NOT_READY.format(listed(missing)))
        manager = self.draft.get(MANAGER)
        settings = {
            **{key: self.draft[key] for key in REQUIRED},
            "user_cooldown": self.draft.get("user_cooldown", 0),
            MANAGER: f"{manager}" if manager else "",
            "enabled": True,
        }
        await asyncio.to_thread(ref("config", self.guild.id).update, settings)
        self.draft = {}
        await post(interaction, PLACES)

    async def ask_off(self, interaction):
        """Asks before turning off with what is stored now, then says how it went on the question's message."""
        await self.load()
        if not self.on:
            return await say(interaction, ALREADY_OFF)
        press = await self.ask(interaction, self.off_warning(), "Turn Off")
        if press is None:
            return
        await press.response.defer()
        try:
            done = await self.turn_off(press)
        except Exception as error:
            log.error("%s could not be turned off", self.title, exc_info=error)
            done = self.apology
        with contextlib.suppress(discord.HTTPException):
            await finish(press, done)

    async def turn_off(self, interaction):
        """Deletes the posted panel, the settings, the groups and the partners, and gives what to say; nothing is deleted when partnerships are off by now."""
        guild_id = self.guild.id
        if not await read("config", guild_id):
            return ALREADY_OFF
        groups = len(await groups_of(guild_id))
        partners = len(await read("partners", guild_id) or {})
        deleted = f"The panel, the settings, {plural(groups, 'group')} and {plural(partners, 'partner')}"
        await record(interaction, "Partnership System Turned Off", {"Deleted": deleted})
        await delete_panel(guild_id, interaction.client)
        for name in ("config", "panels", "categories", "partners"):
            await asyncio.to_thread(ref(name, guild_id).delete)
        return f"{YES} {self.title} turned off."

    async def put(self, interaction, key, value) -> bool:
        """Keeps a value: saved at once with partnerships on, else held for Turn On; tells whether the saved settings changed."""
        config = await read("config", self.guild.id)
        if not config:
            self.draft[key] = value
            return False
        if value is None and key in REQUIRED:
            await say(interaction, KEEP_ONE)
            return False
        if key == MANAGER:
            value = f"{value}" if value else ""
        if config.get(key) == value:
            return False
        await asyncio.to_thread(ref("config", self.guild.id).update, {key: value})
        return True

    async def choose(self, key, interaction, picked):
        """Keeps a selected channel or role, and posts in a channel that was newly chosen."""
        if key == "panel_channel" and picked:
            return await self.move_panel(interaction, picked)
        if await self.put(interaction, key, picked and picked.id) and key in PLACES:
            await post(interaction, [key])

    async def move_panel(self, interaction, channel):
        """Posts the panel in a newly chosen channel before saving the channel, so an update that starts on the change finds the new panel."""
        config = await read("config", self.guild.id)
        if not config or config.get("panel_channel") == channel.id:
            return await self.put(interaction, "panel_channel", channel.id)
        sent = []
        try:
            sent, _ = await send_panel(self.guild.id, channel)
        except Exception:
            log.exception(
                "Partnership settings could not post in server %s", self.guild.id
            )
            await say(interaction, COULD_NOT_POST.format(channel.mention))
        if not await read("config", self.guild.id):
            return await self.unsend(interaction, channel, sent)
        changed = {"panel_channel": channel.id}
        await asyncio.to_thread(ref("config", self.guild.id).update, changed)

    async def unsend(self, interaction, channel, sent):
        """Takes back a panel posted while partnerships were being turned off, and says they are off."""
        await clear(channel, sent)
        posted = ref("panels", self.guild.id)
        if sent and panel_messages(await read("panels", self.guild.id) or {}) == sent:
            await asyncio.to_thread(posted.delete)
        await say(interaction, TURNED_OFF)

    async def set_cooldown(self, interaction, typed):
        """Saves the wait between requests, or says why what was typed cannot be used; nothing typed is no wait."""
        typed = typed.strip()
        try:
            wait = times.parse_duration(typed, minimum=0) if typed else 0
        except times.Unreadable as error:
            return await say(interaction, str(error))
        await self.put(interaction, "user_cooldown", wait)


async def setup(bot):
    pass
