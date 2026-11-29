"""Who used the bot on which day, kept in Postgres so active-user counts survive a restart.

One row per member per server per day. A use outside a server is saved under server 0.
"""

KEPT_DAYS = 35
WINDOWS = {"1d": 1, "7d": 7, "30d": 30}
TABLE = """CREATE TABLE IF NOT EXISTS usage_active (
    day DATE NOT NULL,
    user_id BIGINT NOT NULL,
    guild_id BIGINT NOT NULL,
    PRIMARY KEY (day, user_id, guild_id)
)"""
COUNT = """SELECT count(DISTINCT user_id) AS users,
    count(DISTINCT guild_id) FILTER (WHERE guild_id <> 0) AS servers
    FROM usage_active WHERE day > $1::date - $2::int"""


async def create(pool):
    """Creates the table if it is not there yet."""
    await pool.execute(TABLE)


async def saw(pool, day, user_id, guild_id):
    """Saves that a member used the bot in a server on a day."""
    await pool.execute(
        "INSERT INTO usage_active VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
        day,
        user_id,
        guild_id,
    )


async def active(pool, day, days):
    """Gives how many members and servers used the bot in the days up to a day."""
    row = await pool.fetchrow(COUNT, day, days)
    return row["users"], row["servers"]


async def prune(pool, day):
    """Deletes the rows too old to count."""
    await pool.execute(
        "DELETE FROM usage_active WHERE day <= $1::date - $2::int", day, KEPT_DAYS
    )


async def setup(bot):
    pass
