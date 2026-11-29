"""The words of the co-op flow, so a request reads the same everywhere."""

import re

from utils.replies import NO, YES

REPLY = "<:reply:1036792837821435976>"

FORM = "Request Co-op Help"
CLAIM, UNCLAIM, CLOSE, COPY = "Claim", "Unclaim", "Close Request", "Copy UID"
CLOSED = "Request Closed"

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
NOT_CLAIMED = f"{NO} You haven't claimed this request."
UNCLAIMED = f"{YES} Request unclaimed."
NO_UID = f"{NO} This request has no UID to copy."
GONE = f"{NO} This request no longer exists."
ALREADY_CLOSED = f"{NO} This request is closed."
NO_CHANNEL = f"{NO} The co-op channel no longer exists."
CLOSED_TEXT = "no longer needs co-op help. <:resolved:1364813186028797984>"


def not_set_up(command):
    """Gives the reply for a server where co-op is off, naming the command that turns it on."""
    return (
        f"{NO} Co-op isn't set up in this server yet. "
        f"An admin can turn it on with {command}."
    )


def new_channel(command):
    """Gives the sentence after NO_CHANNEL that names the command to select another one."""
    return f"An admin can select a new one with {command}."


def request_title(region):
    """Gives the title of a region's request, which also ends its thread's name."""
    return f"{region} Region Co-op Request"


def runs(typed):
    """Gives the runs a member typed in words, such as "1 run" or "2 runs"."""
    return f"{typed} run{'s' if typed.isdigit() and int(typed) > 1 else ''}"


def steps(title):
    """Gives the text of a request: its title and what the buttons under it do."""
    return (
        f"### {title}\n"
        f"{REPLY} *Talk in the **thread** below.*\n"
        f"{REPLY} *Press **{CLAIM}** if you are going to help.*\n"
        f"{REPLY} *Made this request and don't need help now? Press **{CLOSE}**.*"
    )


def asking(emote, member, role_id):
    """Gives the line above a request that pings the region's helpers."""
    return f"**{emote} {member.mention} is requesting co-op help** - <@&{role_id}>"


def requester(content):
    """Gives the ID of the member who made a request, or None."""
    found = re.search(r"<@(\d+)>", content)
    return int(found.group(1)) if found else None


def is_open(content):
    """Tells whether a request still asks for help, from the line above it."""
    return "is requesting" in content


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


def holds(description, member):
    """Tells whether a request's text names this member as one of its helpers."""
    return re.search(rf"<@!?{member.id}>", description) is not None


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
    embed = message.embeds[0] if message.embeds else None
    value = embed.fields[0].value if embed and embed.fields else ""
    return "".join(char for char in value or "" if char.isdigit()) or NO_UID


def points(count):
    """Gives a number of rep points in words, such as "1 rep point"."""
    return f"{count} rep point{'' if count == 1 else 's'}"


async def setup(bot):
    pass
