import sys

sys.dont_write_bytecode = True

import os
import threading

import asyncpg
import discord
import firebase_admin
import psutil
from assets.secret import (
    DATABASE_PASSWORD,
    DATABASE_PATH,
    DATABASE_URL,
    DATABASE_USER,
    DISCORD_TOKEN,
)
from discord.ext import commands
from firebase_admin import credentials

from utils.activity import app as activity
from utils.commands import sync
from utils.controls import BotControlServer
from utils.persistent import views
from utils.replies import WENT_WRONG
from utils.uptime import app

cred = credentials.Certificate(DATABASE_PATH)
default_app = firebase_admin.initialize_app(cred, {"databaseURL": DATABASE_URL})


class Fischl(commands.AutoShardedBot):
    apology = WENT_WRONG

    def __init__(self):
        intents = discord.Intents.all()
        super().__init__(
            command_prefix="-",
            intents=intents,
            application_id=732422232273584198,
            help_command=None,
            member_cache_flags=discord.MemberCacheFlags.none(),
            chunk_guilds_at_startup=False,
        )

    async def setup_hook(self):
        self.pool = await asyncpg.create_pool(
            database="db",
            user=DATABASE_USER,
            password=DATABASE_PASSWORD,
            host="localhost",
        )

        for directory in ["cogs", "commands", "shared"]:
            for path, _, files in os.walk(directory):
                for name in files:
                    if name.endswith(".py"):
                        try:
                            extension = os.path.join(path, name).replace("/", ".")[:-3]
                            await self.load_extension(extension)
                            print(f"Loaded {extension} in {self.user}")
                        except Exception as e:
                            print(f"Failed to load {extension}: {e}")

        await sync(self.tree)

        for view in views:
            self.add_view(view())

        control = BotControlServer(self, port=8086)
        self.loop.create_task(control.start())

    async def on_ready(self):
        threading.Thread(
            target=lambda: app.run(host="0.0.0.0", port=8083, use_reloader=False),
            daemon=True,
        ).start()
        threading.Thread(
            target=lambda: activity.run(host="0.0.0.0", port=8087, use_reloader=False),
            daemon=True,
        ).start()
        print(f"{self.user} has connected to Discord!")

        print(f"CPU Usage: {psutil.cpu_percent()}%")
        print(
            f"Memory Usage: {psutil.Process(os.getpid()).memory_info().rss / 1024 / 1024} MB ({psutil.Process(os.getpid()).memory_percent()}%)"
        )


bot = Fischl()
bot.run(DISCORD_TOKEN)
