import datetime
import socket

import discord
import psutil
from aioprometheus import Counter, Gauge, Histogram
from aioprometheus.service import Service
from discord import app_commands
from discord.ext import commands, tasks

from cogs import usageStore as store

OK, FAILED = "ok", "failed"
# Seconds: Discord drops a command not answered within 3, and a deferred one may take longer.
BUCKETS = (0.5, 1.0, 3.0, 10.0)
KINDS = {
    discord.InteractionType.application_command: "command",
    discord.InteractionType.modal_submit: "form",
}
MENUS = {
    discord.ComponentType.string_select.value,
    discord.ComponentType.user_select.value,
    discord.ComponentType.role_select.value,
    discord.ComponentType.mentionable_select.value,
    discord.ComponentType.channel_select.value,
}
NAME_LENGTH = 40


def today() -> datetime.date:
    """Gives the day in UTC."""
    return datetime.datetime.now(datetime.timezone.utc).date()


def kind_of(interaction) -> str:
    """Gives what a member did: command, button, menu, form or autocomplete."""
    if interaction.type == discord.InteractionType.autocomplete:
        return "autocomplete"
    if interaction.type == discord.InteractionType.component:
        menu = (interaction.data or {}).get("component_type") in MENUS
        return "menu" if menu else "button"
    return KINDS.get(interaction.type, "other")


def full_names(tree) -> list:
    """Gives every slash command of the bot by its full name, such as "birthday settings"."""
    return [
        command.qualified_name
        for command in tree.walk_commands()
        if isinstance(command, app_commands.Command)
    ]


class MetricsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.prom_service = Service()
        self.setup_metrics()
        self.seen = set()
        self.pruned = None
        self.start_prometheus.start()
        self.update_system_stats.start()
        self.update_bot_stats.start()
        self.update_active.start()

    def setup_metrics(self):
        self.events_counter = Counter(
            "events_total",
            "Number of events.",
            const_labels={"host": socket.gethostname()},
        )
        self.commands_counter = Counter(
            "commands_total",
            "Number of commands invoked.",
            const_labels={"host": socket.gethostname()},
        )

        self.command_seconds = Histogram(
            "command_seconds",
            "Seconds from a command being used to it finishing.",
            buckets=BUCKETS,
        )
        self.guild_commands = Counter(
            "guild_commands_total", "Number of commands invoked in each server."
        )
        self.interactions = Counter(
            "interactions_total", "Number of commands, buttons, menus and forms used."
        )
        self.features = Counter(
            "feature_events_total", "Number of times each feature did its work."
        )
        self.active_users = Gauge("active_users", "Members who used the bot lately.")
        self.active_servers = Gauge(
            "active_servers", "Servers where the bot was used lately."
        )

        self.bot_guilds = Gauge("bot_guilds", "Number of guilds the bot is in.")
        self.bot_latency = Gauge("bot_latency_seconds", "Heartbeat latency in seconds.")

        self.cpu_usage_percent = Gauge("cpu_usage_percent", "CPU usage percentage.")
        self.memory_used_gb = Gauge("memory_used_gb", "Memory used in GB.")
        self.memory_total_gb = Gauge("memory_total_gb", "Total memory available in GB.")
        self.memory_percent = Gauge("memory_percent", "Memory usage percentage.")
        self.ram_usage_gb = Gauge("ram_usage_gb", "RAM usage in GB (RSS).")

    def cog_unload(self):
        self.start_prometheus.cancel()
        self.update_system_stats.cancel()
        self.update_bot_stats.cancel()
        self.update_active.cancel()

    async def cog_load(self):
        """Makes the table before the first use is saved."""
        await store.create(self.bot.pool)

    def start_at_zero(self) -> None:
        """Lists every command with no uses yet, so its first use counts as one."""
        for name in full_names(self.bot.tree):
            self.commands_counter.set({"command": name, "status": OK}, 0)

    @tasks.loop(seconds=10, count=1)
    async def start_prometheus(self):
        self.start_at_zero()
        await self.prom_service.start(addr="0.0.0.0", port=9091)
        try:
            self.prom_service._runner._server._kwargs["access_log"] = None
        except Exception as e:
            print(f"Error occurred while disabling access log: {e}")

        print(f"Prometheus metrics available at: {self.prom_service.metrics_url}")

    @tasks.loop(seconds=10)
    async def update_system_stats(self):
        try:
            cpu_percent = psutil.cpu_percent(interval=0.1)
            self.cpu_usage_percent.set({}, cpu_percent)
            mem_usage = psutil.virtual_memory()
            memory_used_gb = mem_usage.used / (1024**3)
            memory_total_gb = mem_usage.total / (1024**3)
            memory_percent = mem_usage.percent
            self.memory_used_gb.set({}, memory_used_gb)
            self.memory_total_gb.set({}, memory_total_gb)
            self.memory_percent.set({}, memory_percent)
            ram_usage_gb = (
                mem_usage.rss / (1024**3)
                if hasattr(mem_usage, "rss")
                else memory_used_gb
            )
            self.ram_usage_gb.set({}, ram_usage_gb)
        except Exception as e:
            print(f"System stats update failed: {e}")

    @tasks.loop(seconds=30)
    async def update_bot_stats(self):
        try:
            self.bot_guilds.set({}, len(self.bot.guilds))
            lat = float(self.bot.latency) if self.bot.latency is not None else 0.0
            self.bot_latency.set({}, lat)
        except Exception as e:
            print(f"Bot stats update failed: {e}")

    @tasks.loop(minutes=1)
    async def update_active(self):
        """Counts the members and servers of the last day, week and month."""
        try:
            day = today()
            for window, days in store.WINDOWS.items():
                users, servers = await store.active(self.bot.pool, day, days)
                self.active_users.set({"window": window}, users)
                self.active_servers.set({"window": window}, servers)
            if self.pruned != day:
                self.seen = {key for key in self.seen if key[0] == day}
                await store.prune(self.bot.pool, day)
                self.pruned = day
        except Exception as e:
            print(f"Active stats update failed: {e}")

    async def saw(self, user_id, guild_id) -> None:
        """Saves that a member used the bot today, once per member and server."""
        key = (today(), user_id, guild_id or 0)
        if key in self.seen:
            return
        self.seen.add(key)
        try:
            await store.saw(self.bot.pool, *key)
        except Exception as e:
            self.seen.discard(key)
            print(f"Active user not saved: {e}")

    def count_command(self, interaction, status) -> None:
        """Counts a finished command by full name, by server and by how long it took."""
        command = interaction.command
        name = command.qualified_name if command else "unknown"
        self.commands_counter.inc({"command": name, "status": status})
        took = discord.utils.utcnow() - interaction.created_at
        self.command_seconds.observe({"command": name}, max(took.total_seconds(), 0))
        guild = interaction.guild
        if guild:
            labels = {"guild_id": str(guild.id), "guild": guild.name[:NAME_LENGTH]}
            self.guild_commands.inc(labels)

    @start_prometheus.before_loop
    @update_system_stats.before_loop
    @update_bot_stats.before_loop
    @update_active.before_loop
    async def before_tasks(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_app_command_completion(self, interaction, command):
        self.count_command(interaction, OK)

    @commands.Cog.listener()
    async def on_app_command_failure(self, interaction, error):
        """Counts a command that raised; the command error handler sends this."""
        self.count_command(interaction, FAILED)

    @commands.Cog.listener()
    async def on_interaction(self, interaction):
        """Counts what was used, and the member as active unless they were only typing."""
        kind = kind_of(interaction)
        self.interactions.inc({"kind": kind})
        if kind != "autocomplete":
            await self.saw(interaction.user.id, interaction.guild_id)

    @commands.Cog.listener()
    async def on_usage(self, feature, kind, guild_id=None, user_id=None):
        """Counts a feature doing its work, such as a ticket opened or a minigame started."""
        self.features.inc({"feature": feature, "kind": kind})
        if user_id:
            await self.saw(user_id, guild_id)

    @commands.Cog.listener()
    async def on_socket_event_type(self, event_type):
        self.events_counter.inc({"event": event_type})


async def setup(bot):
    await bot.add_cog(MetricsCog(bot))
