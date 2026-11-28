import datetime
import io

import discord
import pytz
from discord import app_commands
from discord.ext import commands

from commands.Birthday import birthdayStore as store
from commands.Birthday.birthdayTexts import (
    characters,
    characters_dict,
    days,
    month_map,
    months,
    months_short,
    timezones,
)
from utils.commands import SlashCommand
from utils.replies import NO, YES, confirm, failed, log, say


def utc_start(month, day, timezone):
    """Gives when a birthday starts in UTC, written `MM-DD HH:MM`."""
    start = pytz.timezone(timezone).localize(datetime.datetime(2024, month, day))
    return start.astimezone(pytz.utc).strftime("%m-%d %H:%M")


def menu(options):
    """Makes an autocomplete offering up to 25 of the options that hold what was typed."""

    async def autocomplete(interaction: discord.Interaction, current: str):
        found = [str(x) for x in options if current.lower() in str(x).lower()]
        return [app_commands.Choice(name=x, value=x) for x in found[:25]]

    return autocomplete


def wishes_at(timezone, whose="your"):
    """Gives the sentence saying when the wishes for a birthday in this timezone arrive."""
    return f"Wishes arrive at 00:00 in {whose} timezone, **{timezone}**."


@app_commands.guild_only()
class Birthday(commands.GroupCog, name="birthday"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        super().__init__()

    async def cog_load(self):
        """Makes the tables before the first command."""
        await store.create(self.bot.pool)

    @app_commands.command(
        name="sync", description="Sync data from Birthday Bot (Admin only)"
    )
    @app_commands.describe(file="The TXT file exported from Birthday Bot")
    @app_commands.checks.has_permissions(administrator=True)
    async def birthday_sync(
        self, interaction: discord.Interaction, file: discord.Attachment
    ) -> None:
        """Adds the birthdays in the file that were not in the last file synced."""
        await interaction.response.defer()

        with open("./assets/BirthdayBotData.txt", "r") as old:
            known = [
                int(entry.split("-")[1].split(" ")[1])
                for entry in old.read().split("●")[1:]
            ]
        await file.save("./assets/BirthdayBotData.txt")
        with open("./assets/BirthdayBotData.txt", "r") as new:
            entries = new.read().split("●")[1:]

        count = 0
        for entry in entries:
            parts = entry.split("-")
            month = month_map.get(parts[0].strip())
            if month is None:
                continue
            day = int(parts[1].split(":")[0].strip())
            user_id = int(parts[1].split(" ")[1])
            if user_id in known:
                continue
            timezone = "Atlantic/Azores"
            if "Time zone:" in entry:
                timezone = entry.split("Time zone: ")[1].strip()
                if timezone == "GMT":
                    timezone = "Atlantic/Azores"
            start = utc_start(month, day, timezone)
            if await store.find(self.bot.pool, user_id):
                continue
            await store.save(
                self.bot.pool, user_id, month, day, timezone, start, "None"
            )
            count += 1
        await interaction.followup.send(
            f"{YES} Added **{count}** new birthday{'' if count == 1 else 's'}."
        )

    @app_commands.command(name="set", description="Set your birth date and timezone")
    @app_commands.choices(
        month=[
            app_commands.Choice(name="January", value="1"),
            app_commands.Choice(name="February", value="2"),
            app_commands.Choice(name="March", value="3"),
            app_commands.Choice(name="April", value="4"),
            app_commands.Choice(name="May", value="5"),
            app_commands.Choice(name="June", value="6"),
            app_commands.Choice(name="July", value="7"),
            app_commands.Choice(name="August", value="8"),
            app_commands.Choice(name="September", value="9"),
            app_commands.Choice(name="October", value="10"),
            app_commands.Choice(name="November", value="11"),
            app_commands.Choice(name="December", value="12"),
        ]
    )
    @app_commands.autocomplete(
        day=menu(days),
        timezone=menu(timezones),
        character=menu(characters),
    )
    @app_commands.describe(
        month="The month of your birth date",
        day="The day of your birth date",
        timezone="The timezone you live in (find yours at https://arilyn.cc)",
        character="Your favorite Genshin character, who will wish you a happy birthday",
    )
    async def birthday_set(
        self,
        interaction: discord.Interaction,
        month: app_commands.Choice[str],
        day: str,
        timezone: str,
        character: str,
    ) -> None:
        """Saves the member's birthday after checking each thing they entered."""
        monthName = month.name
        month = int(month.value)

        if timezone not in timezones:
            return await say(
                interaction,
                f"{NO} That timezone isn't on the list. Pick one from the menu, or find yours at https://arilyn.cc.",
            )
        if not day.isdecimal() or int(day) not in days:
            return await say(
                interaction, f"{NO} That day isn't valid. Pick a day from the menu."
            )
        if character not in characters and character != "None":
            return await say(
                interaction,
                f"{NO} That character isn't on the list. Pick one from the menu.",
            )
        day = int(day)
        if day > (29 if month == 2 else 30 if month in [4, 6, 9, 11] else 31):
            return await say(
                interaction,
                f"{NO} **{monthName} {day}** isn't a calendar date. Pick a day that {monthName} has.",
            )
        display_utc_date = utc_start(month, day, timezone)
        await store.save(
            self.bot.pool,
            interaction.user.id,
            month,
            day,
            timezone,
            display_utc_date,
            character,
        )

        description = f"{YES} Your birthday is set to **{monthName} {day}**. {wishes_at(timezone)}"
        if (month, day) == (2, 29):
            description += (
                " In years without a February 29, they arrive on February 28."
            )
        if character != "None":
            description += f"\n**{character}** will be the one to wish you."
        embed = discord.Embed(
            title="Birthday Saved", description=description, color=0x04C607
        )
        if character != "None" and character in characters_dict:
            icon_link = characters_dict[character]["icon"]
            embed.set_thumbnail(url=icon_link)

        embed.set_footer(
            text="Missing your favorite character? Join discord.gg/BXkc8CC4uJ and let us know."
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="get", description="Get the birthday of a member")
    @app_commands.describe(
        user="The member whose birthday to show (yourself if not provided)",
    )
    async def birthday_get(
        self, interaction: discord.Interaction, user: discord.Member = None
    ) -> None:
        """Shows a member's birthday, or says that none is saved."""
        if user is None:
            user = interaction.user

        saved = await store.find(self.bot.pool, user.id)
        if saved is None:
            if user == interaction.user:
                problem = f"You haven't set your birthday yet. Set it with {SlashCommand('birthday set')}."
            else:
                problem = f"{user.mention} hasn't set a birthday."
            return await say(interaction, f"{NO} {problem}")
        date = f"**{months[saved['month'] - 1]} {saved['day']}**"
        if user == interaction.user:
            text = f"Your birthday is {date}. {wishes_at(saved['timezone'])}"
        else:
            text = f"{user.mention}'s birthday is {date}. {wishes_at(saved['timezone'], 'their')}"
        embed = discord.Embed(description=f":birthday: {text}", color=0xF1EE0C)
        character = saved["fav_character"]

        if character != "None" and character in characters_dict:
            icon_link = characters_dict[character]["icon"]
            embed.set_thumbnail(url=icon_link)

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="remove", description="Remove your saved birthday")
    async def birthday_remove(
        self,
        interaction: discord.Interaction,
    ) -> None:
        """Forgets the member's birthday once they confirm."""
        none = f"{NO} You don't have a birthday saved. Set one with {SlashCommand('birthday set')}."
        if await store.find(self.bot.pool, interaction.user.id) is None:
            return await say(interaction, none)
        pressed = await confirm(
            interaction,
            "Remove your birthday? This deletes your saved date, timezone and favorite character, and you won't get birthday wishes in any server.",
            "Remove Birthday",
        )
        if pressed is None:
            return
        if not await store.remove(self.bot.pool, interaction.user.id):
            return await pressed.response.edit_message(content=none, view=None)
        await pressed.response.edit_message(
            content=f"{YES} Your birthday was removed. You can set it again with {SlashCommand('birthday set')}.",
            view=None,
        )

    @app_commands.command(
        name="export",
        description="Export the birthdays of this server's members (Admin only)",
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def birthday_export(
        self,
        interaction: discord.Interaction,
    ) -> None:
        """Sends a file of every saved birthday whose member is in this server."""
        await interaction.response.defer(thinking=True)
        dated = []
        for saved in await store.everyone(self.bot.pool):
            try:
                date = datetime.datetime.strptime(
                    saved["display_utc_date"], "%m-%d %H:%M"
                )
            except ValueError:
                print(f"Invalid date found: {saved['display_utc_date']}")
                continue
            dated.append((date, saved))

        content = f"Birthdays in {interaction.guild.name}\n\n"
        for _, saved in sorted(dated, key=lambda pair: pair[0]):
            try:
                member = await interaction.guild.fetch_member(saved["user_id"])
            except Exception:
                continue
            content += f"● {months_short[saved['month']-1]}-{saved['day']} ({saved['timezone']}): {saved['user_id']} {member.name} | {saved['display_utc_date']} | {saved['fav_character']}\n"

        file = discord.File(io.BytesIO(content.encode()), "birthday_export.txt")
        await interaction.followup.send(file=file)

    @app_commands.command(
        name="enable", description="Enable birthday wishes in a channel"
    )
    @app_commands.describe(
        channel="The channel to send birthday wishes in",
        role="The role to give members on their birthday",
        create_birthday_thread="Whether to create a thread under each birthday wish",
    )
    @app_commands.checks.bot_has_permissions(
        manage_roles=True, create_public_threads=True, manage_webhooks=True
    )
    @app_commands.checks.has_permissions(
        manage_guild=True, manage_channels=True, manage_webhooks=True
    )
    async def birthday_enable(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        role: discord.Role,
        create_birthday_thread: bool = False,
    ) -> None:
        """Turns wishes on for the server, with a new webhook in the channel."""
        if role == interaction.guild.default_role:
            return await say(
                interaction,
                f"{NO} The everyone role can't be the birthday role. Pick a different role.",
            )

        try:
            webhook = await channel.create_webhook(
                name="Birthday Wishes",
                reason=f"Created by user ID: {interaction.user.id}",
            )
        except discord.HTTPException as error:
            log.warning("/birthday enable could not create a webhook: %s", error)
            return await say(
                interaction,
                f"{NO} I couldn't create a webhook in {channel.mention}. Check that I have the **Manage Webhooks** permission there and that the channel has room for one more webhook.",
            )
        await store.enable(
            self.bot.pool,
            interaction.guild.id,
            channel.id,
            webhook.id,
            role.id,
            create_birthday_thread,
        )

        thread = ", with a thread under each wish" if create_birthday_thread else ""
        embed = discord.Embed(
            title="Birthday Wishes Enabled",
            description=f"{YES} Members who set their birthday with {SlashCommand('birthday set')} get a wish in {channel.mention} and {role.mention} for the day{thread}.\n\n-# Next, make sure {role.mention} is below my highest role, or I can't give it.",
            colour=0x00FF00,
        )
        embed.timestamp = datetime.datetime.now(datetime.timezone.utc)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="disable", description="Disable birthday wishes in the server"
    )
    @app_commands.checks.has_permissions(manage_guild=True, manage_channels=True)
    async def birthday_disable(
        self,
        interaction: discord.Interaction,
    ) -> None:
        """Turns wishes off for the server once an admin confirms."""
        none = f"{NO} Birthday wishes aren't set up in this server yet. An admin can turn them on with {SlashCommand('birthday enable')}."
        place = await store.server(self.bot.pool, interaction.guild.id)
        if place is None:
            return await say(interaction, none)
        pressed = await confirm(
            interaction,
            f"Turn off birthday wishes in this server? This deletes the saved wish channel (<#{place['channel_id']}>), birthday role (<@&{place['role_id']}>) and thread choice. Members' birthdays are kept.",
            "Turn Off",
        )
        if pressed is None:
            return
        if not await store.disable(self.bot.pool, interaction.guild.id):
            return await pressed.response.edit_message(content=none, view=None)
        await pressed.response.edit_message(
            content=f"{YES} Birthday wishes are turned off. You can turn them on again with {SlashCommand('birthday enable')}.",
            view=None,
        )

    @birthday_sync.error
    @birthday_set.error
    @birthday_get.error
    @birthday_remove.error
    @birthday_export.error
    @birthday_enable.error
    @birthday_disable.error
    async def birthday_error(self, interaction: discord.Interaction, error: Exception):
        """Tells the member why the command failed, without the error text."""
        await failed(interaction, error)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Birthday(bot))
