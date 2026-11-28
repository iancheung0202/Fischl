"""The words the three co-op panels share, so a request reads the same in every server."""

import re

import discord

from utils.replies import NO, YES

FORM = "Request Co-op Help"
CLAIM, UNCLAIM, CLOSE, COPY = "Claim", "Unclaim", "Close Request", "Copy UID"
CLOSED = "Request Closed"
REP_INFO = "What Are Rep Points?"

UID_HINT = "Your in-game UID"
RUNS_HINT = "How many runs you need, 1 to 99"
REQUEST_HINT = "What do you need help with?"

NOT_REQUESTER = f"{NO} Only the member who made this request or an admin can close it."
OWN_REQUEST = f"{NO} You can't claim your own request."
FULL = f"{NO} Three helpers have already claimed this request."
NO_ROLE = (
    f"{NO} You need this region's co-op helper role to claim this request. "
    "You can still help in the thread."
)
GET_ROLE = " You can get the helper roles in <id:customize>."
NOT_CLAIMED = f"{NO} You haven't claimed this request."
UNCLAIMED = f"{YES} Request unclaimed."
NO_UID = f"{NO} This request has no UID to copy."
CLOSED_TEXT = "no longer needs co-op help. <:resolved:1364813186028797984>"


def steps(title):
    """Gives the text of a request: its title and what the buttons under it do."""
    return (
        f"### {title}\n"
        "-# - Coordinate with each other in the **thread** below.\n"
        f"-# - Press **{CLAIM}** if you are going to help.\n"
        f"-# - If you made this request and no longer need help, press **{CLOSE}**."
    )


def asking(emote, member, role):
    """Gives the line above a request that pings the region's helpers."""
    return f"**{emote} {member.mention} is requesting co-op help** - {role.mention}"


def closed(content):
    """Gives the line above a request once it is closed."""
    content = re.sub(r"<:[^:]+:[0-9]+>", YES, content)
    return re.sub(r"is requesting.*", CLOSED_TEXT, content).replace("**", "")


def sent(url):
    """Tells a member their request is posted, with a link to it."""
    return f"{YES} Your co-op request was sent. [View it]({url})."


def claim_line(member):
    """Gives the line a request gains for each helper who claims it."""
    return f"{YES} *Claimed by {member.mention}* \n"


def without_claim(description, member):
    """Gives a request's text without this helper's claim line, or None if they have none."""
    line = rf"(?:<:yes:\d+>|:star:|⭐) \*Claimed by <@!?{member.id}>\*[ ]*\n?"
    found, count = re.subn(line, "", description)
    return found if count else None


def claimed(request_id):
    """Tells a helper their claim is saved; the thread mention also tells Unclaim which request."""
    return f"{YES} Request claimed. Coordinate in <#{request_id}>."


def already_claimed(request_id):
    """Tells a helper they hold a claim already and offers Unclaim."""
    return (
        f"You already claimed this request in <#{request_id}>. "
        f"Press **{UNCLAIM}** if you can no longer help."
    )


def request_id(content):
    """Gives the request a claim reply is about: its thread mention, or the ID older replies showed."""
    found = re.search(r"<#(\d+)>", content) or re.search(r"`(\d+)`", content)
    return int(found.group(1))


def joined(member):
    """Gives the thread message for a new claim."""
    return f"{member.mention} claimed this request."


def left(member):
    """Gives the thread message for a claim taken back."""
    return f"{member.mention} unclaimed this request."


def uid_in(message):
    """Gives the digits of the UID on a request, or the reply when it has none."""
    field = message.embeds[0].fields[0]
    return "".join(char for char in str(field) if char.isdigit()) or NO_UID


BLOSSOM = "<a:cuteblossom:1180277907277492326>"
GIVE = "`-giverep @member 1`"
THANKS = "`thanks @member`"


def points(count):
    """Gives a number of rep points in words, such as "1 rep point"."""
    return f"{count} rep point{'' if count == 1 else 's'}"


def panel_title(game):
    """Gives the title of a game's request panel; the panel is found again by it."""
    return f"Welcome to {game} co-op!"


def panel(game, roles_url, extra=""):
    """Gives a game's request panel, with the server's own lines in the middle."""
    return discord.Embed(
        title=f"{panel_title(game)} 🎉",
        description=(
            "### Select a region below to request co-op help.\n\n"
            f"- Say {THANKS} in your thread to give one {BLOSSOM} rep point per "
            "help request.\n"
            f"{extra}"
            f"- *Tired of the pings? Remove your co-op helper role [here]({roles_url}).*"
        ),
        color=0x09AEC5,
    )


def rep_info(extra=""):
    """Gives the answer to "What Are Rep Points?", with the server's own line last."""
    return discord.Embed(
        description=(
            f"### After someone helps you in co-op, thank them with a {BLOSSOM} "
            "rep point.\n\n"
            f"- Use {GIVE} or say {THANKS} in your thread.\n"
            "- Give **one** rep point per help request.\n"
            "- Use `-rep` to see your rep points."
            f"{extra}"
        ),
        color=0x1DC220,
    )


async def setup(bot):
    pass
