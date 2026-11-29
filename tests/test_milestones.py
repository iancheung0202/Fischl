"""The /milestones list, and the private panel admins edit milestones in."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import discord
import pytest
from discord.ui import Section, Separator, TextDisplay

from commands.Events import config, milestones, shop
from shared.Utility import panels, pickers
from tests.pressing import AMY, BEN, GUILD, control, press, typed, use
from utils import replies

INFO = config.CURRENCY_INFO
REPLY = config.REPLY_EMOTE
MORA = INFO["guild_mora"]["emoji"]
SIGILS = INFO["guild_sigils"]["emoji"]
NO, YES = replies.NO, replies.YES
PLACES = {"description": 0, "name": 1, "currency_type": 3}
KNIGHT = MagicMock(id=500, mention="<@&500>")
KNIGHT.name = "Knight"


class Store:
    """Stands in for the stored milestones and what a member has; `calls` lists every write that was asked for."""

    def __init__(self):
        self.rows = []
        self.calls = []
        self.balances = {"guild_mora": 1000}
        self.inventory = []
        self.result = {"awarded": 0, "revoked": 0}
        self.revoked = 0

    def add(self, name, threshold=100, description="well done", currency="guild_mora"):
        self.rows.append([description, name, threshold, currency])

    def row(self, name):
        return next((row for row in self.rows if str(row[1]) == name), None)

    async def get_milestones_list(self, pool, gid):
        return [list(row) for row in self.rows]

    async def get_milestone_by_name(self, pool, gid, name):
        row = self.row(name)
        return list(row) if row else None

    async def add_milestone(self, pool, gid, name, description, threshold, currency="guild_mora"):  # fmt: skip
        self.calls.append(("add", gid, name, description, threshold, currency))
        self.rows.append([description, name, threshold, currency])

    async def update_milestone_field(self, pool, gid, name, field, value):
        self.calls.append(("field", gid, name, field, value))
        self.row(name)[PLACES[field]] = value

    async def update_milestone_threshold(self, pool, gid, name, value):
        self.calls.append(("threshold", gid, name, value))
        self.row(name)[2] = value

    async def remove_milestone_by_name(self, pool, gid, name):
        self.calls.append(("remove", gid, name))
        self.rows = [row for row in self.rows if str(row[1]) != name]

    async def migrate_milestone_reward(self, pool, guild, old, new):
        self.calls.append(("migrate", guild.id, old, new))

    async def sync_milestone_holders(self, pool, guild, milestone):
        self.calls.append(("sync", guild.id, list(milestone)))
        return self.result

    async def revoke_all_milestone_holders(self, pool, guild, name):
        self.calls.append(("revoke", guild.id, name))
        return self.revoked

    async def balance(self, pool, currency, uid, gid):
        return self.balances.get(currency, 0)

    async def get_user_inventory(self, pool, uid, gid):
        return [(title, "", 0, gid, 1, False, None) for title in self.inventory]


@pytest.fixture
async def store(monkeypatch):
    store = Store()
    for name in dir(Store):
        for module in (milestones, shop):
            if not name.startswith("_") and hasattr(module, name):
                monkeypatch.setattr(module, name, getattr(store, name))
    opened = []
    original = panels.Panel.__init__

    def remember(self, interaction):
        original(self, interaction)
        opened.append(self)

    monkeypatch.setattr(panels.Panel, "__init__", remember)
    yield store
    for panel in opened:
        panel.retire()


def member(user=AMY, admin=False):
    """A press or command by a member of a server that has the Knight role."""
    it = press(user)
    it.user = MagicMock(id=user, roles=[], mention=f"<@{user}>")
    it.user.guild_permissions.administrator = admin
    it.guild.name = "Mondstadt"
    it.guild.get_role = lambda role_id: KNIGHT if role_id == 500 else None
    it.client = SimpleNamespace(pool="pool")
    return it


async def opened(store, **who):
    """Runs /milestones; gives the view and the interaction."""
    it = member(**who)
    cog = milestones.Milestones(MagicMock())
    await cog.milestones.callback(cog, it)
    return it.followup.send.await_args.kwargs["view"], it


def texts(view) -> list:
    return [i.content for i in view.walk_children() if isinstance(i, TextDisplay)]


def labels(view) -> list:
    """Gives the label of every button and the placeholder of every menu, top to bottom."""
    return [
        getattr(one, "label", None) or getattr(one, "placeholder", None)
        for one in view.walk_children()
        if hasattr(one, "disabled")
    ]


def measured(view):
    """Gives a drawn view's number of components and characters of text as Discord counts them."""
    parts, text = 0, 0
    waiting = list(view.to_components())
    while waiting:
        part = waiting.pop()
        parts += 1
        text += len(part.get("content", ""))
        waiting += part.get("components", [])
        waiting += [part["accessory"]] if "accessory" in part else []
    return parts, text


def told(it) -> list:
    """Gives the private sentences an interaction was answered with."""
    return [call.args[0] for call in it.followup.send.await_args_list if call.args]


async def pick(view, placeholder, value):
    """Picks a value in a menu the way Discord sends it."""
    it = member(view.owner_id, admin=True)
    menu = control(view, placeholder)
    menu._values = [value]
    await use(view, menu, it)
    return it


HEAD = (
    "## Mondstadt's Server Milestones\n"
    f"{REPLY} *Unlike `/shop` items, all milestones cost `0`.*\n"
    f"{REPLY} *You earn these roles and titles automatically when you reach each"
    " threshold, and you keep the earlier ones.*"
)


# The command and what members see


def test_the_command_keeps_its_name_and_has_no_options():
    command = milestones.Milestones.milestones
    assert command.name == "milestones"
    assert command.description == "See the server milestones and which ones you earned"
    assert command.parameters == []


async def test_no_milestones(store):
    view, it = await opened(store)
    it.response.defer.assert_awaited_once_with(ephemeral=False, thinking=True)
    assert texts(view) == [
        HEAD,
        "### No Milestones Yet\nAn admin can add the first one.",
    ]
    assert labels(view) == []
    view, it = await opened(store, admin=True)
    assert texts(view)[1] == (
        "### No Milestones Yet\nAdd the first one with **Edit Milestones**."
    )
    assert labels(view) == ["Edit Milestones"]


async def test_each_milestone_shows_its_reward_amount_and_whether_it_is_earned(store):
    store.add("Rich", 5000, "Earn a lot")
    store.add("500", 100, "")
    store.add("404", 50)
    store.add("Devout", 7, currency="guild_sigils")
    store.add("_new_1700000000", 0, "")
    store.balances = {"guild_mora": 1200, "guild_sigils": 3}
    store.inventory = ["500"]
    view, it = await opened(store)
    sent = it.followup.send.await_args.kwargs
    assert sent["ephemeral"] is False
    assert sent["allowed_mentions"].to_dict() == {"parse": []}
    assert texts(view) == [
        f"{HEAD}\n{REPLY} *<@{AMY}>, you have {MORA} **1,200** and {SIGILS} **3**."
        " You earned `1` of `4`.*",
        f"**1ㅤ Rich**\n> **Description:** Earn a lot\n> **Threshold:** {MORA} `5,000`\n"
        "> **Progress:** `24%`",
        f"**2ㅤ Knight**\n> **Role:** <@&500>\n> **Threshold:** {MORA} `100`\n"
        f"> **Earned:** {YES}",
        "**3ㅤ Unknown Role**\n> **Role:** Unknown Role\n> **Description:** well done\n"
        f"> **Threshold:** {MORA} `50`\n> **Progress:** `100%`",
        f"**4ㅤ Devout**\n> **Description:** well done\n> **Threshold:** {SIGILS} `7`\n"
        "> **Progress:** `42%`",
        "*Sorted by Threshold in Descending order*",
    ]
    assert labels(view) == ["Sort by", "Filter by currency"]
    assert not [one for one in view.walk_children() if isinstance(one, Section)]


async def test_the_list_holds_eight_a_page_and_can_be_sorted_and_filtered(store):
    for number in range(1, 12):
        store.add(f"Rank {number:02}", number * 10)
    store.add("Devout", 7, currency="guild_sigils")
    view, it = await opened(store)
    assert len(texts(view)) == 10 and control(view, "Page 1 of 2").disabled
    menu = control(view, "Sort by")
    assert [(o.label, str(o.emoji), o.default) for o in menu.options] == [
        ("Amount, Low to High", config.PRICE_UP_EMOTE, False),
        ("Amount, High to Low", config.PRICE_DOWN_EMOTE, True),
        ("Name, A to Z", config.NAME_UP_EMOTE, False),
        ("Name, Z to A", config.NAME_DOWN_EMOTE, False),
    ]
    await pick(view, "Sort by", "Name, A to Z")
    assert texts(view)[1].startswith("**1ㅤ Devout**")
    assert texts(view)[-1] == "*Sorted by Name in Ascending order*"
    assert control(view, "Sort by").options[2].default
    await pick(view, "Filter by currency", "guild_sigils")
    assert len(texts(view)) == 3
    await pick(view, "Filter by currency", "global_mora")
    assert texts(view)[1] == (
        f"### No Milestones Found\nNo milestone uses {INFO['global_mora']['emoji']}."
        " Pick another currency in the filter."
    )


async def test_someone_else_gets_their_own_copy(store):
    store.add("Rich")
    store.add("Richer")
    view, it = await opened(store)
    other = member(BEN)
    await use(view, control(view, "Sort by"), other)
    sent = other.followup.send.await_args.kwargs
    assert sent["ephemeral"] is True and sent["view"].owner_id == BEN
    assert isinstance(sent["view"], milestones.MilestoneView)


async def test_an_expired_list_keeps_its_controls_turned_off(store):
    store.add("Rich")
    view, it = await opened(store, admin=True)
    live = texts(view)
    view.retire()
    view.draw()
    assert labels(view) == ["Edit Milestones"]
    assert all(one.disabled for one in view.walk_children() if hasattr(one, "disabled"))
    assert texts(view) == [*live, replies.EXPIRED]
    assert live[-1] == "*Sorted by Threshold in Descending order*"


async def test_only_admins_reach_the_editor(store):
    store.add("Rich")
    view, it = await opened(store)
    assert "Edit Milestones" not in labels(view)
    view, it = await opened(store, admin=True)
    pressed = member(admin=True)
    await use(view, control(view, "Edit Milestones"), pressed)
    sent = pressed.followup.send.await_args.kwargs
    assert isinstance(sent["view"], milestones.MilestoneAdmin)
    assert sent["ephemeral"] is True
    demoted = member(admin=False)
    await use(view, control(view, "Edit Milestones"), demoted)
    assert told(demoted) == [shop.ADMINS_ONLY]


async def test_the_fullest_list_fits_one_message(store):
    long = "W" * 5000
    for number in range(40):
        store.add(f"{number} {long}", 2**63 - 1, long, list(INFO)[number % 4])
    store.balances = {key: 10**15 for key in INFO}
    store.inventory = [row[1] for row in store.rows]
    view, it = await opened(store, admin=True)
    it.guild.name = long[:100]
    sizes = []
    for page in range(view.pages):
        view.page = page
        await view.refresh()
        json.dumps(view.to_components())
        sizes.append(measured(view))
    view.retire()
    view.draw()
    sizes.append(measured(view))
    assert view.pages == 5
    assert max(parts for parts, _ in sizes) == 26
    assert max(text for _, text in sizes) < 3900


# The admin panel


async def editing(store, name=None):
    """Opens the admin panel, on one milestone when it is named; gives the panel and the interaction."""
    it = member(admin=True)
    panel = await milestones.MilestoneAdmin.open(it)
    if name:
        found = [
            section.accessory
            for section in panel.walk_children()
            if isinstance(section, Section)
            and section.children[0].content.startswith(f"**{name}:**")
        ]
        only = found[0] if found else control(panel, "Edit")
        await use(panel, only, member(admin=True))
    return panel, it


async def fill(panel, label, *values):
    """Opens the form behind a button, types the values and sends it; gives the interaction it was sent with."""
    first = member(admin=True)
    await use(panel, control(panel, label), first)
    modal = first.response.send_modal.await_args.args[0]
    sent = member(admin=True)
    await typed(modal, *values).on_submit(sent)
    return sent, modal


def lines(panel) -> dict:
    """Gives the panel's settings as {name: value}."""
    found, name = {}, None
    for line in "\n".join(texts(panel)[1:]).split("\n"):
        if line.startswith("**") and ":** " in line:
            name, _, value = line.removeprefix("**").partition(":** ")
            found[name] = value
        else:
            found[name] = f"{found[name]}\n{line}"
    return found


async def test_the_panel_is_private_and_lists_every_milestone(store):
    store.add("Rich", 5000)
    store.add("500", 100, currency="guild_sigils")
    store.add("_new_1700000000", 0, "")
    panel, it = await editing(store)
    assert it.followup.send.await_args.kwargs["ephemeral"] is True
    assert texts(panel)[0] == (
        "## 🏆 Milestones\nMembers earn these titles and roles when their balance reaches an amount."
    )
    assert lines(panel) == {
        "Add Milestone": "A title earned with Server Mora\n*Members already over the"
        " amount get it at once. Edit a milestone to give a role or count another"
        " currency.*",
        "Rich": f"{MORA} **5,000**",
        "@Knight": f"{SIGILS} **100**",
        "Unfinished": f"{MORA} **0**, hidden until it has a name",
    }
    assert labels(panel) == ["Add Milestone"] + ["Edit"] * 3
    other = member(BEN, admin=True)
    await use(panel, control(panel, "Edit"), other)
    other.response.send_message.assert_awaited_once_with(
        replies.NOT_YOURS, ephemeral=True
    )


async def test_adding_a_milestone_gives_it_to_members_who_qualify(store):
    store.result = {"awarded": 3, "revoked": 0}
    panel, it = await editing(store)
    sent, modal = await fill(panel, "Add Milestone", " Rich ", "2.5k", "")
    boxes = [(box.label, box.required, box.max_length) for box in modal.children]
    assert boxes == [
        ("Name", True, 100),
        ("Amount", True, 10),
        ("Description", False, 200),
    ]
    assert store.calls == [
        ("add", GUILD, "Rich", "Reached milestone", 2500, "guild_mora"),
        ("sync", GUILD, ["Reached milestone", "Rich", 2500, "guild_mora"]),
    ]
    assert told(sent) == [
        f"{YES} I rechecked this milestone and gave it to 3 members over the amount."
    ]
    assert panel.opened == "Rich"
    assert list(lines(panel)) == [
        "Name",
        "Role",
        "Description",
        "Amount",
        "Currency",
        "Remove Milestone",
    ]


@pytest.mark.parametrize(
    "values, reason",
    [
        ((" ", "5", ""), shop.BAD_NAME),
        (("_new_1", "5", ""), shop.BAD_NAME),
        (("Rich", "5", ""), milestones.TAKEN),
        (("12345", "5", ""), shop.NO_ROLE),
        (("Poor", "0", ""), milestones.BAD_AMOUNT),
        (("Poor", "-3", ""), milestones.BAD_AMOUNT),
        (("Poor", "lots", ""), milestones.BAD_AMOUNT),
        (("Poor", "nan", ""), milestones.BAD_AMOUNT),
        (("Poor", "1e999", ""), milestones.BAD_AMOUNT),
        (("Poor", "9999999999t", ""), milestones.BAD_AMOUNT),
    ],
)
async def test_a_milestone_that_is_not_complete_is_not_added(store, values, reason):
    store.add("Rich")
    panel, it = await editing(store)
    sent, modal = await fill(panel, "Add Milestone", *values)
    assert told(sent) == [reason]
    assert store.calls == [] and panel.opened is None


async def test_an_opened_milestone_shows_every_setting(store):
    store.add("Rich", 5000, "Earn a lot", "guild_sigils")
    panel, it = await editing(store, "Rich")
    assert lines(panel) == {
        "Name": "**Rich**",
        "Role": "None, the name is the title",
        "Description": "Earn a lot",
        "Amount": f"{SIGILS} **5,000**",
        "Currency": "Server Sigils",
        "Remove Milestone": "Members who earned it lose it",
    }
    assert labels(panel) == [
        "Change Name",
        "Select a role",
        "Change Description",
        "Change Amount",
        "Select a currency",
        "Remove Milestone",
        "Back",
    ]
    await use(panel, control(panel, "Back"), member(admin=True))
    assert panel.opened is None


async def test_renaming_carries_holders_over_and_rechecks(store):
    store.add("Rich")
    store.add("Poor")
    store.result = {"awarded": 1, "revoked": 2}
    panel, it = await editing(store, "Rich")
    sent, modal = await fill(panel, "Change Name", " 500 ")
    assert (modal.children[0].default, modal.children[0].max_length) == ("Rich", 100)
    assert store.calls == [
        ("field", GUILD, "Rich", "name", "500"),
        ("migrate", GUILD, "Rich", "500"),
        ("sync", GUILD, ["well done", "500", 100, "guild_mora"]),
    ]
    assert told(sent) == [
        f"{YES} I rechecked this milestone and gave it to 1 member over the amount"
        " and took it from 2 members under it."
    ]
    assert panel.opened == "500"
    assert lines(panel)["Role"] == "<@&500>"
    for bad, reason in (
        ("Poor", milestones.TAKEN),
        ("_new_2", shop.BAD_NAME),
        ("999", shop.NO_ROLE),
    ):
        sent, modal = await fill(panel, "Change Name", bad)
        assert told(sent) == [reason]
    assert len(store.calls) == 3


async def test_picking_a_role_gives_the_role(store):
    store.add("Rich")
    panel, it = await editing(store, "Rich")
    select = control(panel, "Select a role")
    select._values = [MagicMock(spec=discord.Role, id=500)]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pickers, "role_problem", lambda role, me: None)
        await use(panel, select, member(admin=True))
    assert [call[0] for call in store.calls] == ["field", "migrate", "sync"]
    assert store.calls[0] == ("field", GUILD, "Rich", "name", "500")
    cleared = member(admin=True)
    select = control(panel, "Select a role")
    select._values = []
    await use(panel, select, cleared)
    assert told(cleared) == [milestones.KEEP_ROLE] and len(store.calls) == 3


async def test_the_description_is_saved_without_a_recheck(store):
    store.add("Rich")
    panel, it = await editing(store, "Rich")
    sent, modal = await fill(panel, "Change Description", " Earn it ")
    assert modal.children[0].required is False
    sent, modal = await fill(panel, "Change Description", "  ")
    assert store.calls == [
        ("field", GUILD, "Rich", "description", "Earn it"),
        ("field", GUILD, "Rich", "description", "Reached milestone"),
    ]
    assert told(sent) == []


async def test_a_new_amount_rechecks_holders(store):
    store.add("Rich")
    panel, it = await editing(store, "Rich")
    sent, modal = await fill(panel, "Change Amount", "3m")
    assert modal.children[0].default == "100"
    assert store.calls == [
        ("threshold", GUILD, "Rich", 3000000),
        ("sync", GUILD, ["well done", "Rich", 3000000, "guild_mora"]),
    ]
    assert told(sent) == []
    for bad in ("0", "-5", "abc", "nan", "1e999"):
        sent, modal = await fill(panel, "Change Amount", bad)
        assert told(sent) == [milestones.BAD_AMOUNT]
    assert len(store.calls) == 2


async def test_changing_the_currency_rechecks_holders(store):
    store.add("Rich")
    store.result = {"awarded": 0, "revoked": 4}
    panel, it = await editing(store, "Rich")
    picked = await pick(panel, "Select a currency", "global_sigils")
    assert store.calls == [
        ("field", GUILD, "Rich", "currency_type", "global_sigils"),
        ("sync", GUILD, ["well done", "Rich", 100, "global_sigils"]),
    ]
    assert told(picked) == [
        f"{YES} I rechecked this milestone and took it from 4 members under it."
    ]


async def removing(panel, yes=True):
    """Presses Remove Milestone and answers the question; gives the answer and what was asked."""
    pressed = member(admin=True)
    task = asyncio.create_task(use(panel, control(panel, "Remove Milestone"), pressed))
    for _ in range(50):
        await asyncio.sleep(0)
        if pressed.followup.send.await_count:
            break
    asked = pressed.followup.send.await_args
    answer = member(admin=True)
    question = asked.kwargs["view"]
    await (question.yes if yes else question.no).callback(answer)
    await task
    return answer, asked


async def test_removing_asks_first_then_takes_it_from_everyone(store):
    store.add("500")
    store.revoked = 1
    panel, it = await editing(store, "@Knight")
    answer, asked = await removing(panel, yes=False)
    assert asked.args == (
        "⚠️ Remove **@Knight** and take it from every member who earned it? This"
        " can't be undone.",
    )
    assert asked.kwargs["view"].yes.label == "Remove Milestone"
    assert store.calls == [] and panel.opened == "500"
    answer, asked = await removing(panel)
    assert store.calls == [("remove", GUILD, "500"), ("revoke", GUILD, "500")]
    answer.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Milestone removed. I also took it from 1 member who had it.",
        view=None,
    )
    assert panel.opened is None and list(lines(panel)) == ["Add Milestone"]


async def test_removing_when_nobody_held_it(store):
    store.add("Rich")
    panel, it = await editing(store, "Rich")
    answer, asked = await removing(panel)
    answer.edit_original_response.assert_awaited_once_with(
        content=f"{YES} Milestone removed.", view=None
    )


async def test_an_edit_to_a_milestone_that_is_gone_says_so(store):
    store.add("Rich")
    panel, it = await editing(store, "Rich")
    store.rows.clear()
    sent, modal = await fill(panel, "Change Amount", "5")
    assert told(sent) == [milestones.MILESTONE_GONE]
    assert store.calls == [] and panel.opened is None


async def test_an_unfinished_milestone_of_the_old_editor_can_be_finished(store):
    store.add("_new_1700000000", 0, "")
    panel, it = await editing(store, "Unfinished")
    assert lines(panel)["Name"] == "Not set"
    sent, modal = await fill(panel, "Change Name", "Rich")
    assert store.calls[0] == ("field", GUILD, "_new_1700000000", "name", "Rich")


def test_nothing_is_said_when_nobody_changed():
    assert milestones.recheck({"awarded": 0, "revoked": 0}) is None


async def test_the_fullest_admin_panel_fits_one_message(store):
    long = "W" * 5000
    for number in range(60):
        store.add(f"{number} {long}", 2**63 - 1, long)
    panel, it = await editing(store)
    sizes = []
    for page in range(panel.pages):
        panel.page = page
        await panel.refresh()
        json.dumps(panel.to_components())
        sizes.append(measured(panel))
    panel.opened = store.rows[0][1]
    await panel.refresh()
    sizes.append(measured(panel))
    panel.expired = True
    panel.draw()
    sizes.append(measured(panel))
    panel.expired = False
    assert max(parts for parts, _ in sizes) <= 40
    assert max(text for _, text in sizes) <= 4000


async def test_an_unfinished_milestone_is_not_awarded_in_the_background(pool):
    from commands.Events import helperFunctions

    await helperFunctions.create_tables(pool)
    await helperFunctions.add_milestone(pool, GUILD, "_new_1700000000", "", 0)
    await helperFunctions.add_milestone(pool, GUILD, "Rich", "A title", 100)
    await pool.execute(helperFunctions.MORA_ENTRY, AMY, GUILD, 1, 1, 500)
    client = MagicMock()
    client.get_channel.return_value = None
    await helperFunctions.check_milestones(pool, AMY, GUILD, None, client)
    held = await helperFunctions.get_user_inventory(pool, AMY, GUILD)
    assert [item[0] for item in held] == ["Rich"]


def test_progress_is_only_the_percentage():
    assert milestones.progress(0, 100) == "`0%`"
    assert milestones.progress(99, 100) == "`99%`"
    assert milestones.progress(250, 100) == "`100%`"
    assert milestones.progress(-5, 100) == "`0%`"
    assert milestones.progress(0, 0) == "`100%`"


async def test_a_paged_panel_has_the_shared_page_buttons_as_its_last_row(store):
    for number in range(30):
        store.add(f"Rank {number:02}", number)
    panel, it = await editing(store)
    frame = panel.children[0]
    assert not [
        one
        for one in frame.children
        if isinstance(one, Separator) and one.spacing is discord.SeparatorSpacing.large
    ]
    assert [one.label for one in frame.children[-1].children] == [
        None,
        "Previous",
        f"Page 1 of {panel.pages}",
        "Next",
        None,
    ]
    json.dumps(panel.to_components())
