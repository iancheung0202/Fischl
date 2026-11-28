import datetime
import random
import re

import discord
from discord import app_commands
from discord.ext import commands
from enkapy import Enka

from commands.CoOp import coOpStore as store
from commands.CoOp import coOpTexts as texts
from commands.CoOp import reputationStore
from utils.commands import SlashCommand
from utils.replies import NO, YES, confirm, failed, log, say

# Each region's name, the setting holding its helper role, and its embed colour.
REGIONS = (
    ("NA", "na_role_id", 0x6161F9),
    ("EU", "eu_role_id", 0x50C450),
    ("Asia", "asia_role_id", 0xF96262),
    ("SAR", "sar_role_id", 0xF7D31A),
)
# Liyue Harbor's Carry Committee may claim a request in any region.
CARRY = {1073116154798809098: 1145946099270549535}


def not_set_up():
    """Gives the reply for a server where co-op is off."""
    return (
        f"{NO} Co-op isn't set up in this server yet. "
        f"An admin can turn it on with {SlashCommand('co-op setup')}."
    )


def no_channel():
    """Gives the reply for a server whose co-op channel was deleted."""
    return (
        f"{NO} The co-op channel no longer exists. An admin can pick a new one by "
        f"running {SlashCommand('co-op disable')} and then {SlashCommand('co-op setup')}."
    )


async def closeCoOpRequest(interaction):
    match = re.search(r"<@(\d+)>", interaction.message.content)
    if match:
        userID = match.group(1)
    else:
        userID = " "
    if (
        str(userID) == str(interaction.user.id)
        or interaction.user.guild_permissions.administrator
    ):
        embed = interaction.message.embeds[0]
        await interaction.response.edit_message(
            content=texts.closed(interaction.message.content),
            embed=embed,
            view=CoOpViewResolved(),
        )
    else:
        await interaction.response.send_message(texts.NOT_REQUESTER, ephemeral=True)


class CoOpHelpModal(discord.ui.Modal):

    def __init__(self, title=texts.FORM, uid_default=None, wl_default=None):
        super().__init__(title=title, timeout=None)
        self.uid = discord.ui.TextInput(
            label="Your UID",
            style=discord.TextStyle.short,
            placeholder=texts.UID_HINT,
            required=True,
            default=str(uid_default) if uid_default else "",
            max_length=10,
        )
        self.wl = discord.ui.TextInput(
            label="Your World Level",
            style=discord.TextStyle.short,
            placeholder="Your World Level, 0 to 9",
            required=True,
            default=str(wl_default) if wl_default else "",
            max_length=1,
        )
        self.runs = discord.ui.TextInput(
            label="Number of Runs",
            style=discord.TextStyle.short,
            placeholder=texts.RUNS_HINT,
            required=True,
            max_length=2,
        )
        self.request = discord.ui.TextInput(
            label="Your Help Request",
            style=discord.TextStyle.long,
            placeholder=texts.REQUEST_HINT,
            required=True,
            max_length=2000,
        )
        self.add_item(self.uid)
        self.add_item(self.wl)
        self.add_item(self.runs)
        self.add_item(self.request)

    async def on_submit(self, interaction: discord.Interaction):
        pool = interaction.client.pool
        uid_value = self.uid.value.strip()
        if uid_value:
            await store.save_uid(pool, interaction.user.id, uid_value)

        settings = await store.server(pool, interaction.guild.id)
        coop_channel = interaction.client.get_channel(settings["channel_id"])
        if coop_channel is None:
            await interaction.response.send_message(no_channel(), ephemeral=True)
            return
        region, role, embedColor = next(
            found for found in REGIONS if found[0] in self.title
        )
        helperRole = interaction.guild.get_role(settings[role])
        embedTitle = f"{region} Region Co-op Request"

        embed = discord.Embed(description=texts.steps(embedTitle), color=embedColor)
        embed.add_field(name="UID", value=f"> {self.uid.value}", inline=True)
        embed.add_field(name="World Level", value=f"> WL{self.wl.value}", inline=True)
        embed.add_field(
            name="Runs",
            value=f"> {self.runs.value} run{'s' if self.runs.value.isdigit() and int(self.runs.value) > 1 else ''}",
            inline=True,
        )
        embed.add_field(name="Request", value=f"> {self.request.value}", inline=False)
        try:
            embed.set_footer(
                icon_url=interaction.guild.icon.url, text=interaction.guild.name
            )
        except Exception:
            embed.set_footer(text=interaction.guild.name)
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)

        emote = random.choice(
            ["<:yae_hi:1364813223307645000>", "<:lumine_hello:1364813205016412211>"]
        )
        msg = await coop_channel.send(
            content=texts.asking(emote, interaction.user, helperRole),
            embed=embed,
            view=CoOpView(),
        )

        await interaction.response.send_message(
            texts.sent(msg.jump_url), ephemeral=True
        )
        thread = await msg.create_thread(
            name=f"{interaction.user.name} - {embedTitle}", auto_archive_duration=1440
        )

        try:
            old = await store.take_panel(pool, interaction.channel.id)
            if old is not None:
                oldMsg = None
                try:
                    oldMsg = await interaction.channel.fetch_message(old)
                    await oldMsg.delete()
                except Exception:
                    pass
                newMsg = await interaction.channel.send(
                    oldMsg.content,
                    embed=oldMsg.embeds[0],
                    view=CoOpButtonViewSystem(),
                )
                await store.stick_panel(pool, interaction.channel.id, newMsg.id)
        except Exception as error:
            log.warning("co-op panel was not sent again", exc_info=error)


class UnClaimButton(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label=texts.UNCLAIM, style=discord.ButtonStyle.red, custom_id="unclaimsystem"
    )
    async def unclaimsystem(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        id = texts.request_id(interaction.message.content)
        ogMsg = await interaction.channel.fetch_message(id)
        embed = ogMsg.embeds[0]
        desc = texts.without_claim(embed.description, interaction.user)
        if desc is None:
            await interaction.response.send_message(
                content=texts.NOT_CLAIMED, ephemeral=True
            )
            return
        embed.description = desc
        content = ogMsg.content
        await ogMsg.edit(content=content, embed=embed, view=CoOpView())
        thread = await interaction.guild.fetch_channel(id)
        await thread.send(texts.left(interaction.user))
        await interaction.response.send_message(content=texts.UNCLAIMED, ephemeral=True)


class CoOpView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label=texts.CLAIM, style=discord.ButtonStyle.green, custom_id="accepthelpsystem"
    )
    async def accepthelpsystem(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        thread = await interaction.guild.fetch_channel(interaction.message.id)
        match = re.search(r"<@(\d+)>", interaction.message.content)
        if match:
            userID = match.group(1)
        else:
            userID = " "
        if str(userID) == str(interaction.user.id):
            await interaction.response.send_message(texts.OWN_REQUEST, ephemeral=True)
            return

        if str(interaction.user.id) in interaction.message.embeds[0].description:
            await interaction.response.send_message(
                texts.already_claimed(interaction.message.id),
                view=UnClaimButton(),
                ephemeral=True,
            )
            return

        oldembed = interaction.message.embeds[0]
        if oldembed.description.count("Claimed by") >= 3:
            await interaction.response.send_message(texts.FULL, ephemeral=True)
            return

        settings = await store.server(interaction.client.pool, interaction.guild.id)
        if settings is None:
            await interaction.response.send_message(not_set_up(), ephemeral=True)
            return
        description = interaction.message.embeds[0].description
        wanted = next(
            (role for region, role, _ in REGIONS if region in description), None
        )
        allowed = {
            settings[wanted] if wanted else None,
            CARRY.get(interaction.guild.id),
        }
        correct = any(role.id in allowed for role in interaction.user.roles)

        if not (correct):
            await interaction.response.send_message(texts.NO_ROLE, ephemeral=True)
            return

        await thread.send(texts.joined(interaction.user))
        embed = interaction.message.embeds[0]
        embed.description = texts.claim_line(interaction.user) + embed.description
        content = interaction.message.content
        await interaction.message.edit(content=content, embed=embed, view=CoOpView())
        await interaction.response.send_message(
            texts.claimed(interaction.message.id),
            view=UnClaimButton(),
            ephemeral=True,
        )

    @discord.ui.button(
        label=texts.CLOSE, style=discord.ButtonStyle.red, custom_id="closehelpsystem"
    )
    async def closehelp(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        await closeCoOpRequest(interaction)

    @discord.ui.button(
        label=texts.COPY,
        style=discord.ButtonStyle.grey,
        custom_id="copyrawuidsystem",
    )
    async def copyrawuid(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        await interaction.response.send_message(
            texts.uid_in(interaction.message), ephemeral=True
        )


class CoOpViewResolved(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label=texts.CLOSED,
        style=discord.ButtonStyle.grey,
        custom_id="closehelpsystem",
        disabled=True,
    )
    async def resolved(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        pass


class CoOpButtonViewSystem(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def fetch_uid_and_wl(self, interaction):
        try:
            uid = int(await store.uid(interaction.client.pool, interaction.user.id))
        except Exception:
            uid = None

        wl = None
        if uid:
            try:
                client = Enka()
                await client.load_lang()
                user = await client.fetch_user(uid)
                wl = user.player.worldLevel
            except Exception as error:
                log.info("Enka gave no world level: %s", error)
                wl = None
        return uid, wl

    async def ask(self, interaction, button):
        """Opens the request form for the button's region."""
        if await store.server(interaction.client.pool, interaction.guild.id) is None:
            await interaction.response.send_message(not_set_up(), ephemeral=True)
            return
        uid, wl = await self.fetch_uid_and_wl(interaction)
        modal = CoOpHelpModal(
            title=f"{texts.FORM} - {button.label}",
            uid_default=uid,
            wl_default=str(wl) if wl is not None else None,
        )
        await interaction.response.send_modal(modal)

    @discord.ui.button(
        label="NA", style=discord.ButtonStyle.blurple, custom_id="nasystem"
    )
    async def na(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label="EU", style=discord.ButtonStyle.blurple, custom_id="eusystem"
    )
    async def eu(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label="Asia", style=discord.ButtonStyle.blurple, custom_id="asiasystem"
    )
    async def asia(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)

    @discord.ui.button(
        label="SAR", style=discord.ButtonStyle.blurple, custom_id="sarsystem"
    )
    async def sar(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.ask(interaction, button)


def reputation_panel(max_rep, roles):
    """Gives the embed of the reputation settings with the limit and the role rewards."""
    embed = discord.Embed(
        title="Reputation",
        description=f"Reputation is on. Members can give up to **{max_rep}** rep points at once.",
        color=discord.Color.blurple(),
    )
    shop = "".join(
        f"{idx}. <@&{role_id}> • {texts.points(cost)} \n"
        for idx, (role_id, cost) in enumerate(roles.items(), start=1)
    )
    embed.add_field(name="Role Rewards", value=shop or "None", inline=False)
    return embed


def reputation_off():
    """Gives the embed of the reputation settings while the system is off."""
    return discord.Embed(
        title="Reputation Is Off",
        description="Reputation is off in this server. Press **Set Up Reputation** to turn it on.",
        color=0xFF0000,
    )


class CoOpRepEnableView(discord.ui.View):
    def __init__(self):
        super().__init__()

    async def refresh(self, interaction):
        """Shows the settings as they are now on the message the buttons sit on."""
        pool, guild_id = interaction.client.pool, interaction.guild.id
        max_rep = await reputationStore.max_rep(pool, guild_id)
        if max_rep is None:
            embed = reputation_off()
        else:
            roles = await reputationStore.rewards(pool, guild_id)
            embed = reputation_panel(max_rep, roles)
        await interaction.edit_original_response(embed=embed, view=CoOpRepEnableView())

    @discord.ui.button(
        label="Set Up Reputation",
        style=discord.ButtonStyle.green,
        custom_id="enable_rep_system",
    )
    async def enable_rep_system(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        enableModal = CoOpRepEnableModal()
        await interaction.response.send_modal(enableModal)
        await enableModal.wait()
        await self.refresh(interaction)

    @discord.ui.button(
        label="Turn Off Reputation",
        style=discord.ButtonStyle.red,
        custom_id="disable_rep_system",
    )
    async def disable_rep_system(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        pool, guild_id = interaction.client.pool, interaction.guild.id
        if await reputationStore.max_rep(pool, guild_id) is None:
            await say(interaction, f"{NO} Reputation is already off in this server.")
            return
        count = len(await reputationStore.rewards(pool, guild_id))
        answer = await confirm(
            interaction,
            "Turn off reputation in this server? This deletes the point limit and "
            f"all {count} role reward{'' if count == 1 else 's'}. Members keep "
            "their rep points.",
            "Turn Off Reputation",
        )
        if answer is None:
            return
        await reputationStore.disable(pool, guild_id)
        await answer.response.edit_message(
            content=f"{YES} Reputation is off in this server.", view=None
        )
        try:
            await interaction.followup.edit_message(
                interaction.message.id, embed=reputation_off()
            )
        except discord.HTTPException:
            pass

    async def both_on(self, interaction, action):
        """Says whether co-op and reputation are both on, telling the admin when they are not."""
        pool, guild_id = interaction.client.pool, interaction.guild.id
        if (
            await store.server(pool, guild_id)
            and await reputationStore.max_rep(pool, guild_id) is not None
        ):
            return True
        await say(
            interaction,
            f"{NO} Turn on both co-op and reputation before you {action} a reward.",
        )
        return False

    @discord.ui.button(
        label="Add Reward",
        style=discord.ButtonStyle.green,
        custom_id="addrepreward",
        row=1,
    )
    async def addrepreward(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        if not await self.both_on(interaction, "add"):
            return
        addRewardModel = AddRewardModel()
        await interaction.response.send_modal(addRewardModel)
        await addRewardModel.wait()
        await self.refresh(interaction)

    @discord.ui.button(
        label="Remove Reward",
        style=discord.ButtonStyle.red,
        custom_id="removerepreward",
        row=1,
    )
    async def removerepreward(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        if not await self.both_on(interaction, "remove"):
            return
        removeRewardModel = RemoveRewardModel()
        await interaction.response.send_modal(removeRewardModel)
        await removeRewardModel.wait()
        await self.refresh(interaction)


def whole(text):
    """Gives the whole number a member typed, or None when it is not one."""
    try:
        return int(text)
    except ValueError:
        return None


ROLE_ID_HINT = "Right-click the role and choose Copy Role ID"
NOT_ROLE_ID = f"{NO} That isn't a role ID. {ROLE_ID_HINT}, then paste the number here."


class AddRewardModel(discord.ui.Modal, title="Add Role Reward"):
    role_id = discord.ui.TextInput(
        label="Role ID",
        style=discord.TextStyle.short,
        placeholder=ROLE_ID_HINT,
        required=True,
        max_length=50,
    )
    cost = discord.ui.TextInput(
        label="Rep Points Needed",
        style=discord.TextStyle.short,
        placeholder="A whole number, such as 25",
        required=True,
        max_length=10,
    )

    async def on_submit(self, interaction: discord.Interaction):
        pool, guild_id = interaction.client.pool, interaction.guild.id
        role_id, cost = self.role_id.value.strip(), self.cost.value.strip()
        try:
            if await reputationStore.max_rep(pool, guild_id) is None:
                text = f"{NO} Reputation is off in this server. Turn it on first."
            elif whole(cost) is None:
                text = f"{NO} The rep points needed must be a whole number."
            elif not role_id.isdecimal() or int(role_id) >= 2**63:
                text = NOT_ROLE_ID
            elif not await reputationStore.add_reward(
                pool, guild_id, int(role_id), whole(cost)
            ):
                text = f"{NO} <@&{role_id}> is already a reward in this server."
            else:
                text = (
                    f"{YES} Added <@&{role_id}> as a reward for members who reach "
                    f"{texts.points(whole(cost))}."
                )
            await say(interaction, text)
        finally:
            self.stop()

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await failed(interaction, error)


class RemoveRewardModel(discord.ui.Modal, title="Remove Role Reward"):
    role_id = discord.ui.TextInput(
        label="Role ID",
        style=discord.TextStyle.short,
        placeholder=ROLE_ID_HINT,
        required=True,
        max_length=50,
    )

    async def on_submit(self, interaction: discord.Interaction):
        pool, guild_id = interaction.client.pool, interaction.guild.id
        role_id = str(self.role_id).strip()
        try:
            roles = await reputationStore.rewards(pool, guild_id)
            if not roles:
                await say(interaction, f"{NO} This server has no role rewards.")
            elif not role_id.isdecimal() or int(role_id) not in roles:
                await say(interaction, f"{NO} That role isn't a reward in this server.")
            else:
                answer = await confirm(
                    interaction,
                    f"Remove the <@&{role_id}> reward "
                    f"({texts.points(roles[int(role_id)])})? Members who already "
                    "earned the role keep it.",
                    "Remove Reward",
                )
                if answer is not None:
                    await reputationStore.remove_reward(pool, guild_id, int(role_id))
                    await answer.response.edit_message(
                        content=f"{YES} Removed the <@&{role_id}> reward.", view=None
                    )
        finally:
            self.stop()

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await failed(interaction, error)


class CoOpRepEnableModal(discord.ui.Modal, title="Set Up Reputation"):

    maxrep = discord.ui.TextInput(
        label="Most Rep Points per Gift",
        style=discord.TextStyle.short,
        placeholder="A whole number; 999 if left empty",
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            if str(self.maxrep):
                try:
                    max_rep = int(str(self.maxrep))
                    if abs(max_rep) >= 2**63:
                        raise ValueError
                except ValueError:
                    await say(interaction, f"{NO} The limit must be a whole number.")
                    return
            else:
                max_rep = 999  # Default value

            pool, guild_id = interaction.client.pool, interaction.guild.id
            new = await reputationStore.enable(pool, guild_id, max_rep)
            await say(
                interaction,
                f"{YES} Reputation is {'on' if new else 'updated'}. Members can give "
                f"up to {texts.points(max_rep)} at once with `-giverep @member amount`.",
            )
        finally:
            self.stop()

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await failed(interaction, error)


@app_commands.guild_only()
class CoOp(commands.GroupCog, name="co-op"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    async def cog_load(self):
        await store.create(self.bot.pool)

    @app_commands.command(
        name="disable", description="Turn off co-op requests in this server"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def coop_disable(self, interaction: discord.Interaction) -> None:
        pool = interaction.client.pool
        settings = await store.server(pool, interaction.guild.id)
        if settings is None:
            await say(interaction, f"{NO} Co-op is already off in this server.")
            return
        answer = await confirm(
            interaction,
            "Turn off co-op in this server? This deletes the saved co-op channel "
            f"(<#{settings['channel_id']}>) and the four helper roles. Panels "
            "already posted will stop taking requests.",
            "Turn Off Co-op",
        )
        if answer is None:
            return
        await store.disable(pool, interaction.guild.id)
        await answer.response.edit_message(
            content=f"{YES} Co-op is off in this server. Run "
            f"{SlashCommand('co-op setup')} to turn it on again.",
            view=None,
        )

    @coop_disable.error
    async def coop_disable_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        await failed(interaction, error)

    @app_commands.command(
        name="panel", description="Send a co-op request panel to this channel"
    )
    @app_commands.describe(
        is_sticky_panel="Keep the panel as the last message in this channel",
        message="Text shown above the panel",
        title="Title of the panel's embed",
        description="Description of the panel's embed",
        color="Color of the embed, as a hex code or a color name",
        thumbnail="Image URL for the small picture in the embed's top right corner",
        image="Image URL for the large picture at the bottom of the embed",
        footer="Small text at the bottom of the embed",
        footer_icon="Type anything to show the server icon beside the footer text",
        footer_time="Show the time the panel was sent",
    )
    @app_commands.checks.bot_has_permissions(
        create_public_threads=True, send_messages_in_threads=True
    )
    @app_commands.checks.has_permissions(manage_messages=True, manage_guild=True)
    async def coop_panel(
        self,
        interaction: discord.Interaction,
        is_sticky_panel: bool,
        message: str = None,
        title: str = None,
        description: str = None,
        color: str = None,
        thumbnail: str = None,
        image: str = None,
        footer: str = None,
        footer_icon: str = None,
        footer_time: bool = None,
    ) -> None:
        embed = None
        if color is not None:
            try:
                color = await commands.ColorConverter().convert(interaction, color)
            except commands.BadArgument:
                color = None
        if color is None:
            color = discord.Color.default()
        if title is not None or description is not None:
            embed = discord.Embed(color=color)
        elif thumbnail or image or footer or footer_time:
            await say(
                interaction,
                f"{NO} Give the panel a `title` or a `description` to use the other "
                "embed options.",
            )
            return
        if title is not None:
            embed.title = title
        if description is not None:
            embed.description = description
        if thumbnail is not None:
            embed.set_thumbnail(url=thumbnail)
        if image is not None:
            embed.set_image(url=image)
        if footer is not None:
            if footer_icon is not None:
                embed.set_footer(text=footer, icon_url=interaction.guild.icon.url)
            else:
                embed.set_footer(text=footer)
        if footer_time:
            embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
        msgContent = ""
        if message is not None:
            msgContent = message
        newMsg = await interaction.channel.send(
            content=msgContent, embed=embed, view=CoOpButtonViewSystem()
        )
        if is_sticky_panel:
            pool = interaction.client.pool
            try:
                old = await store.take_panel(pool, interaction.channel.id)
                if old is not None:
                    await (await interaction.channel.fetch_message(old)).delete()
            except Exception:
                pass
            await store.stick_panel(pool, interaction.channel.id, newMsg.id)

        await say(
            interaction,
            f"{YES} Co-op panel sent."
            f"{' It will stay the last message in this channel.' if is_sticky_panel else ''}"
            f" Wrong channel? Delete the panel and run {SlashCommand('co-op panel')} "
            "in the right one.",
        )

    @coop_panel.error
    async def coop_panel_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        await failed(interaction, error)

    @app_commands.command(
        name="setup", description="Set up co-op requests in this server"
    )
    @app_commands.describe(
        co_op_channel="Channel where co-op requests are posted",
        na_helper_role="Role pinged for NA requests",
        eu_helper_role="Role pinged for EU requests",
        asia_helper_role="Role pinged for Asia requests",
        sar_helper_role="Role pinged for SAR requests",
    )
    @app_commands.checks.bot_has_permissions(
        create_public_threads=True, send_messages_in_threads=True, manage_channels=True
    )
    @app_commands.checks.has_permissions(manage_messages=True, manage_guild=True)
    async def coop_setup(
        self,
        interaction: discord.Interaction,
        co_op_channel: discord.TextChannel,
        na_helper_role: discord.Role,
        eu_helper_role: discord.Role,
        asia_helper_role: discord.Role,
        sar_helper_role: discord.Role,
    ) -> None:
        pool = interaction.client.pool
        settings = await store.server(pool, interaction.guild.id)
        if settings is not None:
            await say(
                interaction,
                f"{NO} Co-op is already on, with requests posted in "
                f"<#{settings['channel_id']}>. To change the channel or roles, run "
                f"{SlashCommand('co-op disable')} and then "
                f"{SlashCommand('co-op setup')} again.",
            )
            return

        await store.enable(
            pool,
            interaction.guild.id,
            co_op_channel.id,
            na_helper_role.id,
            eu_helper_role.id,
            asia_helper_role.id,
            sar_helper_role.id,
        )

        await interaction.response.send_message(
            f"{YES} Co-op is on. Requests will be posted in {co_op_channel.mention}.\n"
            f"Next, run {SlashCommand('co-op panel')} in the channel where members "
            "should ask for help."
        )

    @coop_setup.error
    async def coop_setup_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        await failed(interaction, error)

    @app_commands.command(
        name="reputation",
        description="Turn on, edit, or turn off reputation in this server",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def coop_reputation(
        self,
        interaction: discord.Interaction,
    ) -> None:
        pool, guild_id = interaction.client.pool, interaction.guild.id
        max_rep = await reputationStore.max_rep(pool, guild_id)
        if max_rep is None:
            embed = reputation_off()
        else:
            embed = reputation_panel(
                max_rep, await reputationStore.rewards(pool, guild_id)
            )
        await interaction.response.send_message(
            embed=embed, view=CoOpRepEnableView(), ephemeral=True
        )

    @coop_reputation.error
    async def coop_reputation_error(
        self, interaction: discord.Interaction, error: Exception
    ):
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CoOp(bot))
