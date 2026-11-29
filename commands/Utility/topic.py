import discord
import discord.ui
from discord import app_commands
from discord.ext import commands

from commands.Utility import topicStore as store
from shared.Tickets.tickets import generate
from utils.replies import NO, YES, failed, say

OWNER = 692254240290242601  # the only one who may accept or reject a topic
REVIEW_CHANNEL = 1026867655468126249  # where suggestions wait for the owner
OWNER_ONLY = f"{NO} Only the bot owner can review topic suggestions."
EXISTS = f"{NO} That topic is already saved."
ADDED = f"{YES} Topic added."


def suggested(message):
    """Gives the topic written on a suggestion, and the id of who suggested it."""
    by, topic = message.embeds[0].description.split("\n")[:2]
    return topic.split(": ", 1)[1], int(by.split(": ", 1)[1].strip("<@>"))


class TopicAcceptRejectView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Accept", style=discord.ButtonStyle.green, custom_id="accept_topic"
    )
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Opens the suggestion for the owner to edit before it is saved."""
        if interaction.user.id != OWNER:
            return await say(interaction, OWNER_ONLY)
        topic, suggester_id = suggested(interaction.message)
        modal = TopicModal(topic, suggester_id, interaction.message)
        await interaction.response.send_modal(modal)

    @discord.ui.button(
        label="Reject", style=discord.ButtonStyle.red, custom_id="reject_topic"
    )
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        """Marks the suggestion as rejected."""
        if interaction.user.id != OWNER:
            return await say(interaction, OWNER_ONLY)
        topic, _ = suggested(interaction.message)
        embed = discord.Embed(
            title="Topic Suggestion Rejected",
            description=f"Topic: {topic}",
            color=0xFF0000,
        )
        await interaction.message.edit(embed=embed, view=None)
        await interaction.response.defer()


class TopicModal(discord.ui.Modal, title="Edit Topic"):
    def __init__(self, topic, suggester_id, message):
        super().__init__()
        self.topic = topic
        self.suggester_id = suggester_id
        self.message = message
        self.topic_input = discord.ui.TextInput(
            label="Topic", default=topic, style=discord.TextStyle.paragraph
        )
        self.add_item(self.topic_input)

    async def on_submit(self, interaction: discord.Interaction):
        """Saves the edited topic unless that exact text is already saved."""
        edited_topic = self.topic_input.value
        pool = interaction.client.pool
        if await store.has(pool, edited_topic):
            return await say(interaction, EXISTS)
        await store.add(pool, edited_topic, self.suggester_id)
        embed = discord.Embed(
            title="Topic Suggestion Accepted",
            description=f"Added: {edited_topic}",
            color=0x00FF00,
        )
        await self.message.edit(embed=embed, view=None)
        await say(interaction, ADDED)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        """Tells the member the form failed and keeps the details in the log."""
        await failed(interaction, error)


class Topic(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self):
        """Makes the table before the first command."""
        await store.create(self.bot.pool)

    @app_commands.command(
        name="topic", description="Get a random Genshin topic to chat about"
    )
    @app_commands.guild_only()
    async def topic_get(self, interaction: discord.Interaction) -> None:
        """Posts one random topic."""
        await interaction.response.defer()
        embed = discord.Embed(title=await store.pick(self.bot.pool), color=0x00B0FF)
        embed.set_footer(text="🆕 Suggest a new topic with /add-topic.")
        await interaction.followup.send(embed=embed)

    @app_commands.command(
        name="add-topic", description="Suggest a new topic for /topic"
    )
    @app_commands.describe(topic="One topic per suggestion")
    async def topic_add(self, interaction: discord.Interaction, topic: str) -> None:
        """Sends a suggestion, with the saved topics most like it, to the owner."""
        await interaction.response.defer(ephemeral=True)
        channel = self.bot.get_channel(REVIEW_CHANNEL)
        all_topics_str = "\n".join(await store.queries(self.bot.pool))
        prompt = f"""Your task is to compare the new topic with the list of existing topics.
    Identify any topics (maximum 5) that are duplicates or very similar to the new topic (except the new topic itself).

    - Output a numbered list of similar topics, ordered from most similar to least similar.
    - If no similar topics are found, output exactly: "No similar topics found."
    - Do not include any extra commentary or headings.

    New topic:
    {topic}

    Existing topics:
    {all_topics_str}
    """
        similar = await generate(prompt)
        embed = discord.Embed(
            title="New Topic Suggestion",
            description=f"Suggested by: {interaction.user.mention}\nTopic: {topic}\n\nSimilar topics:\n{similar}",
            color=0xFFFF00,
        )
        ping = f"<@{OWNER}>"
        view = TopicAcceptRejectView()
        await channel.send(ping, embed=embed, view=view)
        await interaction.followup.send(
            f"{YES} Your topic suggestion was sent for review.\n\n> {topic}"
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Topic(bot))
