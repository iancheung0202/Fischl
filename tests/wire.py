"""A Discord stand-in at the wire: real interactions go into discord.py, and the requests it would send come out."""

import asyncio
import itertools
import re
from unittest.mock import MagicMock

import discord
from discord.ext import commands
from discord.webhook import async_ as webhooks

APP, GUILD, CHANNEL, AMY, BEN, BOT = 1, 5, 30, 7, 8, 9
TOP_ROLE, LOW_ROLE, HIGH_ROLE = 50, 70, 90
V2, EPHEMERAL = 1 << 15, 1 << 6
# The component types only a components-v2 message can hold.
V2_TYPES = (9, 10, 11, 12, 13, 14, 17)
LINK = re.compile(r"https?://\S+")


def user(user_id):
    """A user's payload."""
    name = f"u{user_id}"
    return {"id": str(user_id), "username": name, "discriminator": "0", "avatar": None}


def member(user_id, roles=()):
    """A member's payload."""
    return {
        "user": user(user_id),
        "roles": [str(role) for role in roles],
        "joined_at": "2024-01-02T00:00:00+00:00",
        "permissions": "8",
        "flags": 0,
    }


def role(role_id, position, permissions=0):
    """A role's payload."""
    return {
        "id": str(role_id),
        "name": f"r{role_id}",
        "position": position,
        "permissions": str(permissions),
        "managed": False,
        "color": 0,
        "hoist": False,
        "mentionable": False,
    }


def metadata(interaction_id) -> dict:
    """What Discord puts on a message that is an interaction's first answer."""
    return {
        "id": str(interaction_id),
        "type": 2,
        "user": user(AMY),
        "authorizing_integration_owners": {},
    }


def flat(components) -> list:
    """Gives every component of a message, the nested ones too."""
    found = []
    for one in components or []:
        inner = list(one.get("components", []))
        inner += [one[key] for key in ("accessory", "component") if key in one]
        found += [one, *flat(inner)]
    return found


def check_controls(parts) -> None:
    """Refuses the buttons and selects Discord refuses."""
    ids = [one["custom_id"] for one in parts if "custom_id" in one]
    assert len(ids) == len(set(ids)), "two controls share a custom ID"
    assert all(len(one) <= 100 for one in ids), "a custom ID is over 100 characters"
    for one in parts:
        assert len(one.get("label") or "") <= 80, "a button label is over 80"
        assert len(one.get("placeholder") or "") <= 150, "a placeholder is over 150"
        assert len(one.get("options", [])) <= 25, "a select has over 25 options"
        most = one.get("max_values", 1)
        assert len(one.get("default_values", [])) <= most, "more defaults than picks"
        if one["type"] == 2 and one.get("style") == 5:
            assert LINK.fullmatch(one.get("url") or ""), "a link button has no link"
        if one["type"] == 1:
            assert 1 <= len(one["components"]) <= 5, "a row holds 1 to 5 controls"


def check_embeds(embeds) -> None:
    """Refuses the embeds Discord refuses."""
    assert len(embeds) <= 10, "over 10 embeds"
    total = 0
    for one in embeds:
        fields = one.get("fields", [])
        texts = [
            (one.get("title", ""), 256),
            (one.get("description", ""), 4096),
            (one.get("footer", {}).get("text", ""), 2048),
            (one.get("author", {}).get("name", ""), 256),
            *((field["name"], 256) for field in fields),
            *((field["value"], 1024) for field in fields),
        ]
        assert all(len(text) <= limit for text, limit in texts), "an embed part is long"
        assert len(fields) <= 25, "over 25 fields"
        assert all(field["name"] and field["value"] for field in fields), "empty field"
        links = [one.get(k, {}).get("url") for k in ("image", "thumbnail")]
        links += [one.get(k, {}).get("icon_url") for k in ("footer", "author")]
        assert all(
            LINK.fullmatch(link) for link in links if link
        ), "an image is no link"
        total += sum(len(text) for text, _ in texts)
    assert total <= 6000, f"the embeds hold {total} characters, over 6000"


def check(payload) -> None:
    """Refuses a message Discord refuses: too many components, too much text, parts over their limit."""
    payload = payload or {}
    parts = flat(payload.get("components"))
    check_controls(parts)
    check_embeds(payload.get("embeds") or [])
    assert len(payload.get("content") or "") <= 2000, "content is over 2000 characters"
    if (payload.get("flags") or 0) & V2:
        assert not payload.get("content"), "a v2 message cannot have content"
        assert not payload.get("embeds"), "a v2 message cannot have embeds"
    if any(one["type"] in V2_TYPES for one in parts):
        text = sum(len(one["content"]) for one in parts if one["type"] == 10)
        assert len(parts) <= 40, f"{len(parts)} components, over 40"
        assert text <= 4000, f"{text} characters of text, over 4000"
    else:
        rows = payload.get("components") or []
        assert len(rows) <= 5, "over 5 rows"
        assert all(row["type"] == 1 for row in rows), "a control is outside a row"


# The parts a modal can hold besides text: what Discord calls each, and the most options it takes.
MENU, BOX, UPLOAD, RADIO, CHECKS, CHECK = 3, 4, 19, 21, 22, 23
OPTIONS = {MENU: (1, 25), RADIO: (2, 10), CHECKS: (1, 10)}


def check_modal(data) -> None:
    """Refuses a modal Discord refuses."""
    rows = data["components"]
    assert 1 <= len(rows) <= 5, "a modal holds 1 to 5 parts"
    assert 1 <= len(data["title"]) <= 45, "a modal title is 1 to 45 characters"
    for row in rows:
        one = row["component"] if row["type"] == 18 else row["components"][0]
        named = row if row["type"] == 18 else one
        assert one["type"] == BOX or row["type"] == 18, "only a box may sit in a row"
        assert 1 <= len(named["label"]) <= 45, "a label is 1 to 45 characters"
        assert len(named.get("description") or "") <= 100, "a description is over 100"
        if one["type"] == BOX:
            assert len(one.get("value") or "") <= one.get(
                "max_length", 4000
            ), "long default"
            assert len(one.get("placeholder") or "") <= 100, "a placeholder is over 100"
        if one["type"] == UPLOAD:
            low, high = one.get("min_values", 0), one.get("max_values", 1)
            assert 0 <= low <= high <= 10 and high >= 1, "a field takes 1 to 10 files"
            assert low or not one.get("required", True), "a required field needs a file"
        if one["type"] in OPTIONS:
            least, most = OPTIONS[one["type"]]
            options = one["options"]
            assert least <= len(options) <= most, "a wrong number of options"
            values = [option["value"] for option in options]
            assert len(values) == len(set(values)), "two options share a value"
            for option in options:
                assert 1 <= len(option["label"]) <= 100, "an option label is 1 to 100"
                assert 1 <= len(option["value"]) <= 100, "an option value is 1 to 100"
            picked = sum(bool(option.get("default")) for option in options)
            many = one.get("max_values", 1) if one["type"] != RADIO else 1
            assert picked <= many, "more options are picked than may be"


def sent_part(one: dict, value) -> dict:
    """Gives what Discord sends back for one part of a modal: text, the picked option or options, or a tick."""
    sent = {"type": one["type"], "custom_id": one["custom_id"]}
    if one["type"] == UPLOAD:
        return {**sent, "values": value}
    if one["type"] in (MENU, CHECKS):
        values = [value] if isinstance(value, str) else list(value)
        offered = {option["value"] for option in one["options"]}
        assert set(values) <= offered, f"{values} is not offered"
        return {**sent, "values": values}
    if one["type"] == RADIO:
        offered = {option["value"] for option in one["options"]}
        assert value is None or value in offered, f"{value} is not offered"
    if one["type"] == CHECK:
        assert isinstance(value, bool), "a checkbox sends true or false"
    return {**sent, "value": value}


def mark(one: dict) -> str:
    """Gives a control's custom emote the way the code writes it, or nothing without one."""
    emoji = one.get("emoji") or {}
    return f"<:{emoji['name']}:{emoji['id']}>" if emoji.get("id") else ""


class Wire:
    """A client whose requests are recorded instead of sent; `press` and `submit` act as Discord."""

    def __init__(self, monkeypatch):
        self.client = commands.Bot("!", intents=discord.Intents.none())
        self.client.loop = asyncio.get_running_loop()
        self.state = self.client._connection
        self.state.user = discord.ClientUser(state=self.state, data=user(BOT))
        self.state.application_id = APP
        self.requests = []
        self.messages = {}
        self.ids = itertools.count(1000)
        self.originals = {}
        self.thinking = set()
        # The address of each request, which names the interaction it was made through.
        self.urls = []
        # Tokens Discord no longer takes, as after 15 minutes.
        self.dead = set()
        manage = discord.Permissions(
            manage_roles=True, view_channel=True, send_messages=True
        ).value
        self.state._add_guild_from_data(
            {
                "id": str(GUILD),
                "name": "Tavern",
                "roles": [
                    role(GUILD, 0),
                    role(LOW_ROLE, 1),
                    role(TOP_ROLE, 2, manage),
                    role(HIGH_ROLE, 3),
                ],
                "channels": [
                    {"id": str(CHANNEL), "type": 0, "name": "general", "position": 0},
                    {
                        "id": "31",
                        "type": 0,
                        "name": "closed",
                        "position": 1,
                        "permission_overwrites": [
                            {"id": str(BOT), "type": 1, "allow": "0", "deny": "2048"}
                        ],
                    },
                ],
                "members": [member(BOT, [TOP_ROLE])],
                "member_count": 3,
                "emojis": [],
                "stickers": [],
                "features": [],
            }
        )
        monkeypatch.setattr(webhooks.AsyncWebhookAdapter, "request", self.request)

    async def request(self, route, session=None, *, payload=None, **more):
        """Records a request and answers it the way Discord does."""
        multipart = more.get("multipart")
        assert not multipart, "the blocks send no files"
        self.requests.append((route.method, route.path, payload))
        self.urls.append(route.url)
        await asyncio.sleep(0)
        parts = route.url.split("/")
        if self.dead & set(parts):
            raise discord.NotFound(MagicMock(status=404), "Unknown Webhook")
        if route.path.endswith("/callback"):
            kind = payload["type"]
            if kind in (4, 7):
                check(payload["data"])
                self.store(parts[-2], payload["data"], kind == 7, parts[-3])
            if kind == 9:
                check_modal(payload["data"])
            if kind == 5:
                self.thinking.add(parts[-2])
            return {"interaction": {"id": "1", "type": 3}}
        if route.method == "DELETE":
            return self.messages.pop(self.target(route), None)
        if route.method == "GET":
            return self.messages[self.target(route)]
        check(payload)
        if route.method == "PATCH":
            return self.store(self.target(route), payload, True)
        sent = self.store(None, payload)
        if parts[-1] in self.thinking:
            self.thinking.remove(parts[-1])
            self.originals[parts[-1]] = int(sent["id"])
        return sent

    def target(self, route):
        """Gives the key of the message a request is about."""
        *_, token, _, message = route.url.split("/")
        return self.originals.get(token) if message == "@original" else int(message)

    def store(self, key, data, edit=False, interaction_id=None):
        """Keeps a message as sent or edited and gives its payload; one sent as an interaction's first answer names that interaction."""
        if isinstance(key, str):
            token = key
            key = self.originals.get(token) if edit else None
            if key is None:
                key = self.originals[token] = next(self.ids)
        elif key is None:
            key = next(self.ids)
        old = self.messages.get(key, {})
        first = interaction_id and not old
        named = {"interaction_metadata": metadata(interaction_id)} if first else {}
        message = {
            "id": str(key),
            "channel_id": str(CHANNEL),
            "author": user(BOT),
            "content": "",
            "timestamp": "2024-01-02T00:00:00+00:00",
            "edited_timestamp": None,
            "tts": False,
            "mention_everyone": False,
            "mentions": [],
            "mention_roles": [],
            "attachments": [],
            "embeds": [],
            "pinned": False,
            "type": 0,
            "flags": 0,
            "components": [],
            **named,
            **old,
            **{k: v for k, v in (data or {}).items() if v is not None or k in old},
        }
        if "flags" in (data or {}) and old:
            message["flags"] = old["flags"] | data["flags"]
        if message["flags"] & V2:
            assert not message["content"], "a v2 message cannot have content"
            assert not message["embeds"], "a v2 message cannot have embeds"
        self.messages[key] = message
        return message

    def command(self, who=AMY) -> discord.Interaction:
        """Gives the interaction of a slash command a member ran."""
        data = {"id": "3", "name": "settings", "type": 1}
        return discord.Interaction(data=self.payload(2, data, who), state=self.state)

    def interaction(self, kind, data, who=AMY, message=None):
        """Feeds discord.py a press or a sent modal and gives its token."""
        payload = self.payload(kind, data, who, message)
        self.state.parse_interaction_create(payload)
        return payload["token"]

    def payload(self, kind, data, who=AMY, message=None) -> dict:
        """Gives the payload Discord sends for an interaction."""
        token = f"token{next(self.ids)}"
        if message is not None:
            self.originals[token] = message
        about = {"message": self.messages[message]} if message is not None else {}
        return {
            **about,
            "id": str(next(self.ids)),
            "application_id": str(APP),
            "type": kind,
            "token": token,
            "version": 1,
            "guild_id": str(GUILD),
            "channel_id": str(CHANNEL),
            "channel": {"id": str(CHANNEL), "type": 0, "name": "general"},
            "member": member(who),
            "data": data,
            "attachment_size_limit": 1,
            "entitlements": [],
            "app_permissions": "8",
            "locale": "en-US",
        }

    async def settle(self):
        """Lets the callbacks discord.py scheduled run to their end."""
        for _ in range(20):
            await asyncio.sleep(0)

    def find(self, message, label):
        """Gives the payload of the control with this label or placeholder on a message."""

        def walk(parts):
            for one in parts:
                yield one
                yield from walk(one.get("components", []))
                if "accessory" in one:
                    yield one["accessory"]

        for one in walk(self.messages[message]["components"]):
            if label in (one.get("label"), one.get("placeholder"), mark(one)):
                return one
        raise AssertionError(f"no control {label!r} on message {message}")

    async def press(self, message, label, values=None, who=AMY, resolved=None):
        """Presses a button, or picks `values` in a select, on a message."""
        one = self.find(message, label)
        data = {"custom_id": one["custom_id"], "component_type": one["type"]}
        if values is not None:
            data.update(values=[str(v) for v in values], resolved=resolved or {})
        token = self.interaction(3, data, who, message)
        await self.settle()
        return token

    def modal(self):
        """Gives the payload of the modal that was opened last."""
        opened = [p for _, _, p in self.requests if (p or {}).get("type") == 9]
        return opened[-1]["data"]

    def token(self, key) -> str:
        """Gives the token of the interaction a message was first sent through."""
        return next(token for token, sent in self.originals.items() if sent == key)

    def filled(self, *values) -> dict:
        """Gives the data of the modal that was opened last with these values typed in, picked or ticked; a file is given as its name and content type, or None."""
        modal = self.modal()
        rows, files = [], {}
        for row, value in zip(modal["components"], values):
            box = row["component"] if row["type"] == 18 else row["components"][0]
            if box["type"] == UPLOAD:
                value = self.uploaded(value, files)
            sent = sent_part(box, value)
            if row["type"] == 18:
                rows.append({"type": 18, "component": sent})
            else:
                rows.append({"type": 1, "components": [sent]})
        data = {"custom_id": modal["custom_id"], "components": rows}
        return {**data, "resolved": {"attachments": files}} if files else data

    def uploaded(self, file, files: dict) -> list:
        """Gives the IDs a file field sends for a file, given as its name and content type, or for none, and keeps what Discord sends about the file."""
        if not file:
            return []
        number = str(next(self.ids))
        link = f"https://cdn/{number}"
        files[number] = {
            "id": number,
            "filename": file[0],
            "content_type": file[1],
            "size": 4,
            "url": link,
            "proxy_url": link,
        }
        return [number]

    async def submit(self, message, *values, who=AMY):
        """Sends the modal that was opened last with these values."""
        data = self.filled(*values)
        token = self.interaction(5, data, who, message)
        await self.settle()
        return token

    def sent(self, since=0):
        """Gives the requests made since a mark, as (method, last part of the path, callback type)."""
        return [
            (method, path.split("/")[-1], (payload or {}).get("type"))
            for method, path, payload in self.requests[since:]
        ]
