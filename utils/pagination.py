import contextlib
from typing import List, Optional

import discord
from discord.ui import View

from shared.Utility.panels import FIRST_EMOJI as SUPER_PREV_EMOJI
from shared.Utility.panels import LAST_EMOJI as SUPER_NEXT_EMOJI
from shared.Utility.panels import NEXT_EMOJI
from shared.Utility.panels import PREVIOUS_EMOJI as PREV_EMOJI
from shared.Utility.panels import Jump, page_of, switch_off
from utils.replies import NOT_YOURS


class BasePaginationView(View):
    """The page buttons under a list of embeds, the same five every list has, left out when there is one page; they stay, greyed out, once the view times out."""

    def __init__(
        self,
        pages: List[discord.Embed],
        initial_author: Optional[discord.User] = None,
        timeout: float = 300,
    ):
        super().__init__(timeout=timeout)
        self.pages = pages
        self.page = 0
        self.initial_author = initial_author
        self.message: Optional[discord.Message] = None
        self._update_button_states()
        if len(pages) < 2:
            self.clear_items()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.initial_author and self.initial_author != interaction.user:
            await interaction.response.send_message(
                NOT_YOURS,
                ephemeral=True,
            )
            return False
        if self.message is None:
            self.message = interaction.message
        return True

    def _update_button_states(self) -> None:
        """Greys out the ways past either end and writes where the member is on the middle button."""
        last = max(0, len(self.pages) - 1)
        self.super_prev_button.disabled = self.prev_button.disabled = self.page == 0
        self.super_next_button.disabled = self.next_button.disabled = self.page >= last
        self.here_button.label = page_of(self.page, last + 1)

    async def on_timeout(self) -> None:
        """Greys out every control in place, so the page stays readable and nothing vanishes."""
        switch_off(self)
        message = self.message
        if isinstance(message, discord.InteractionCallbackResponse):
            message = message.resource
        if message:
            with contextlib.suppress(discord.HTTPException):
                await message.edit(view=self)
        self.stop()

    async def show(self, interaction: discord.Interaction, page: int) -> None:
        """Turns to a page."""
        self.page = max(0, min(page, len(self.pages) - 1))
        self._update_button_states()
        await interaction.response.edit_message(embed=self.pages[self.page], view=self)

    @discord.ui.button(emoji=SUPER_PREV_EMOJI, custom_id="super_prev")
    async def super_prev_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.show(interaction, 0)

    @discord.ui.button(emoji=PREV_EMOJI, custom_id="prev")
    async def prev_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.show(interaction, self.page - 1)

    @discord.ui.button(custom_id="here")
    async def here_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        """Asks for a page to jump to."""
        await interaction.response.send_modal(
            Jump(self.page, len(self.pages), self.jump)
        )

    async def jump(self, page: int, interaction: discord.Interaction) -> None:
        """Turns to the page typed in the form, unless the buttons have timed out since."""
        if self.is_finished():
            return await interaction.response.defer()
        await self.show(interaction, page)

    @discord.ui.button(emoji=NEXT_EMOJI, custom_id="next")
    async def next_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.show(interaction, self.page + 1)

    @discord.ui.button(emoji=SUPER_NEXT_EMOJI, custom_id="super_next")
    async def super_next_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.show(interaction, len(self.pages) - 1)
