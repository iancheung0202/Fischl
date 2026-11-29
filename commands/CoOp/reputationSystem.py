"""Rep points: /rep show, /rep give and /rep top, and the `-rep`, `-giverep` and `-toprep` messages that do the same."""

import asyncpg
import discord
from discord import app_commands
from discord.ext import commands

from commands.CoOp import reputationStore as store
from commands.CoOp.coOpTexts import points
from utils.commands import SlashCommand
from utils.replies import NO, YES, failed, say

USAGE = f"{NO} Use `-giverep @member amount`, for example `-giverep @Fischl 1`."
NOT_FOUND = f"{NO} I can't find that member in this server."
NOBODY = "Nobody in this server has rep points yet."
# The members a leaderboard lists when no number is given, and the most it lists.
USUAL, MOST = 10, 50


def not_set_up():
    """Gives the reply to a slash command in a server where reputation is off."""
    return (
        f"{NO} Reputation isn't set up in this server yet. "
        f"An admin can turn it on with {SlashCommand('co-op settings')}."
    )


async def refuse(interaction, text):
    """Takes back the public "thinking" answer of a deferred command and tells only the member why."""
    await interaction.delete_original_response()
    await interaction.followup.send(text, ephemeral=True)


def mentioned(word):
    """Gives the user id in a mention or a bare id."""
    return int(word.replace("<@", "").replace(">", ""))


async def shown(pool, guild_id, member):
    """Gives the sentence saying how many rep points a member has."""
    found = await store.points(pool, guild_id, member.id)
    return f"**{member.name}** has **{points(found)}**."


async def board(pool, guild, count):
    """Gives the embed of the members with the most rep points, or None when nobody here has any."""
    lines = []
    for row in await store.top(pool, guild.id, count):
        try:
            user = await guild.fetch_member(row["user_id"])
        except discord.HTTPException:
            continue
        lines.append(f"{len(lines) + 1}. **{user.name}** - **{row['points']}**\n")
    if not lines:
        return None
    return discord.Embed(
        title=f"Reputation Leaderboard - Top {count}",
        description="".join(lines),
        color=0xEB7660,
    )


def refusal(giver_id, user_id, amount, most):
    """Gives why reps cannot be given, or None when they can."""
    if amount > most:
        return f"{NO} You can give at most {points(most)} at once."
    if user_id == giver_id:
        return f"{NO} You can't give rep points to yourself."
    if amount <= 0:
        return f"{NO} Give at least 1 rep point."


async def earned(member, before, after, rewards):
    """Gives the member every role whose cost this gift took them to, with an embed for each."""
    embeds = []
    for role_id, cost in rewards.items():
        role = member.guild.get_role(role_id)
        if role is None or not before < cost <= after:
            continue
        try:
            await member.add_roles(role)
        except discord.HTTPException:
            continue
        embeds.append(
            discord.Embed(
                description=f"🎉 **{member.name}** earned the {role.mention} role!",
                color=discord.Color.green(),
            )
        )
    return embeds[:10]


async def gift(pool, guild_id, member, amount):
    """Adds rep points to a member; gives the sentence saying so and an embed for each role it earned them."""
    try:
        after = await store.give(pool, guild_id, member.id, amount)
    except asyncpg.exceptions.NumericValueOutOfRangeError:
        return f"{NO} **{member.name}** can't hold that many rep points.", []
    rewards = await store.rewards(pool, guild_id)
    embeds = await earned(member, after - amount, after, rewards)
    text = f"{YES} Gave **{points(amount)}** to **{member.name}**. They now have **{after}**."
    return text, embeds


async def show(message, pool):
    """Answers `-rep` with a member's reps, the author's when nobody valid is named."""
    try:
        member = await message.guild.fetch_member(
            mentioned(message.content.split(" ")[1])
        )
    except Exception:
        member = message.author
    await message.channel.send(await shown(pool, message.guild.id, member))


async def leaderboard(message, pool):
    """Answers `-toprep` with the server's members holding the most reps."""
    try:
        count = min(max(int(message.content.split(" ")[1]), 1), MOST)
    except Exception:
        count = USUAL
    embed = await board(pool, message.guild, count)
    if embed is None:
        return await message.channel.send(NOBODY)
    await message.channel.send(embed=embed)


async def give(message, pool, most):
    """Answers `-giverep @user amount`."""
    parts = message.content.split(" ")
    if len(parts) < 3:
        return await message.reply(USAGE)
    try:
        user_id, amount = mentioned(parts[1]), int(parts[2])
    except ValueError:
        return await message.reply(USAGE)
    problem = refusal(message.author.id, user_id, amount, most)
    if problem:
        return await message.reply(problem)
    try:
        member = await message.guild.fetch_member(user_id)
    except discord.HTTPException:
        return await message.reply(NOT_FOUND)
    text, embeds = await gift(pool, message.guild.id, member, amount)
    await message.channel.send(text, embeds=embeds)


MESSAGES = {"-rep": show, "-toprep": leaderboard}


@app_commands.guild_only()
class ReputationSystem(commands.GroupCog, name="rep"):
    """The /rep commands and the `-rep`, `-toprep` and `-giverep` messages of the reputation system."""

    def __init__(self, bot):
        self.client = bot
        super().__init__()

    async def cog_load(self):
        await store.create(self.client.pool)

    @commands.Cog.listener()
    async def on_message(self, message):
        text = message.content.lower()
        if message.author.bot or not message.guild or not text.startswith("-"):
            return
        word = text.split()[0]
        if word not in ("-rep", "-toprep", "-giverep"):
            return
        pool = self.client.pool
        most = await store.max_rep(pool, message.guild.id)
        if most is None:
            return
        if word in MESSAGES:
            await MESSAGES[word](message, pool)
        else:
            await give(message, pool, most)

    async def limit(self, interaction):
        """Acknowledges the command; gives the most rep points one gift can hold, or says reputation is off and gives None."""
        await interaction.response.defer()
        most = await store.max_rep(self.client.pool, interaction.guild.id)
        if most is None:
            await refuse(interaction, not_set_up())
        return most

    @app_commands.command(name="show", description="See a member's rep points")
    @app_commands.describe(user="The member to look at (yourself if left empty)")
    async def rep_show(
        self, interaction: discord.Interaction, user: discord.Member = None
    ) -> None:
        """Says how many rep points a member has."""
        if await self.limit(interaction) is None:
            return
        member = user or interaction.user
        text = await shown(self.client.pool, interaction.guild.id, member)
        await interaction.followup.send(text)

    @app_commands.command(
        name="give", description="Give rep points to a member who helped you"
    )
    @app_commands.describe(
        user="The member to give rep points to",
        amount="The rep points to give",
    )
    async def rep_give(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        amount: app_commands.Range[int, 1],
    ) -> None:
        """Gives rep points to a member, with the roles they earn."""
        most = await self.limit(interaction)
        if most is None:
            return
        problem = refusal(interaction.user.id, user.id, amount, most)
        if problem:
            return await refuse(interaction, problem)
        pool, guild_id = self.client.pool, interaction.guild.id
        text, embeds = await gift(pool, guild_id, user, amount)
        await interaction.followup.send(text, embeds=embeds)

    @app_commands.command(
        name="top", description="See the members with the most rep points"
    )
    @app_commands.describe(count="How many members to list, 1 to 50 (10 if left empty)")
    async def rep_top(
        self,
        interaction: discord.Interaction,
        count: app_commands.Range[int, 1, MOST] = USUAL,
    ) -> None:
        """Lists the members with the most rep points."""
        if await self.limit(interaction) is None:
            return
        embed = await board(self.client.pool, interaction.guild, count)
        if embed is None:
            return await interaction.followup.send(NOBODY)
        await interaction.followup.send(embed=embed)

    async def cog_app_command_error(self, interaction, error):
        """Says a member who is not in the server cannot be found, and puts any other failure in plain words."""
        if isinstance(error, app_commands.TransformerError):
            return await say(interaction, NOT_FOUND)
        await failed(interaction, error)


async def setup(bot):
    await bot.add_cog(ReputationSystem(bot))
