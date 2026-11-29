# Cards

How a drawn card looks, and the one place it is drawn from. Every card under `/mora`, the Customize page under its Settings included, is built on `commands/Events/cardBase.py`. A new card uses the same pieces, so cards cannot drift apart. The look is Genshin Impact's menus: a parchment page, dark navy headings, thin gold lines, four-point stars and diamonds.

The rules for what members see in [voice.md](voice.md) hold on a card too: show it, keep sentences off the card, the same thing looks the same everywhere, and nothing is joined by a dot symbol.

## Palette

All colours are named once, at the top of `cardBase.py`.

| Name | Hex | Used for |
|---|---|---|
| `PARCHMENT` | `#ECE5D8` | The page |
| `PAPER` | `#F4EFE5` | The inside of a section |
| `RULE` | `#D6CBB6` | Thin lines between rows |
| `NAVY`, `INK` | `#3B4255` | Names and numbers, the edge of a bar, the foot of a tile |
| `BAR_SLOT` | `#E2D9C7` | The empty part of a bar |
| `NIGHT` | `#2D3344` | The foot of a tile, the darker navy |
| `SOFT` | `#837A69` | Labels, notes, what is locked or not yet reached |
| `MIST` | `#BEBAB2` | Quiet text on navy |
| `GOLD` | `#D3BC8E` | Lines, stars, diamonds, the note in a heading |
| `AMBER` | `#E0A43C` | The filled part of a bar |
| `BROWN` | `#9C6B32` | A value that stands out on paper: a rank, an elite reward, a perk |
| `GREEN` | `#76A034` | Done, earned |
| `RED` | `#CC5244` | Broken or lost |
| `PYRO` | `#EF7A35` | Element tone, a perk's number |
| `HYDRO` | `#4CC2F1` | Element tone, the Stats page, the Weekly quests |
| `ANEMO` | `#74C2A8` | Element tone, the Kingdom page |
| `ELECTRO` | `#C695EB` | Element tone, the XP pages, the Monthly quests |
| `DENDRO` | `#A5C83B` | Element tone, the Daily quests |
| `CRYO` | `#9FD6E3` | Element tone, the Settings pages |
| `GEO` | `#FAB632` | Element tone, the Profile pages |
| `FIRST_PLACE`, `SECOND_PLACE`, `THIRD_PLACE` | `#D6A034`, `#96A0B0`, `#B0764E` | The plate of a rank of 1, 2 or 3 |

Each page has one element tone (`TONES` in `moraCards.py`), and the tone carries the page: the star of its strip, the band of every section (`band`: the tone darkened halfway to `NIGHT`, so cream reads on it, with the star's tab in the full tone), and the paper inside the section, tinted a little toward it (`TINT`). A section may take another tone when its content has one of its own: a cycle of quests (`CYCLES`), the Elite column, a kingdom's rank and each building by its level. The rest of the colour comes from pictures and tiles, not from words: the currency and chest icons, the rarity tile in front of each quest, record, setting, reward and list row (`QUEST_SIGNS`, `RECORD_SIGNS`, `SETTING_SIGNS`), a role's own colour on its name, and the perk numbers (`PERK_TONES`). A coloured word is always passed through `readable` first.

A member's accent colour replaces amber in bars and the graph line, and colours their name on the profile banner. It is never used raw: `readable` lightens or darkens it, keeping its hue, until it shows on what is behind it, and `bar_fill` keeps a bar apart from both its navy track and the cream page. Text on a picture has a dark edge and a shadow, and the picture is darkened behind it. Headings are always navy, whatever the accent.

A member's font is used for all text on their cards. A character their font cannot draw (Chinese, Japanese, Korean) is drawn in the card's own font (`pieces`).

## Numbers

A number is written in full with commas under a million and short from there (`number`): `999,999`, `1.3M`, `2M`, `12B`. `short` keeps one decimal under a hundred of a unit and never ends in `.0`. A place is `#1,934`. A number is never cut with periods: `count` writes it short and then makes it smaller until it fits.

## Shapes

- **The page** is 720 wide, drawn at twice that and saved as a PNG. It has a double gold line around it with a diamond in each corner. No rounded boxes, no shadows under panels, no see-through dark panels.
- **The strip** on top is the same on every page: the member's own background, darkened, with their avatar on the left inside what they wear around it (their profile frame, else their Discord avatar decoration), then a four-point star in the page's tone and the page's name, and the member and server on the right. A gold line with a diamond in the middle closes it. When the background or frame moves, the strip is sent as its own GIF above a still page. A title is not on the strip; it is on the Balance page under it.
- **A section** (`section`) is a heading band in the page's tone with two cut corners, a star on a tab, the name in cream and an optional note on the right, over a box of paper tinted with the same tone and edged in it.
- **A number** is a soft label with a big ink value. `stat` puts them on one row with a small diamond, `cell` stacks them and centres them.
- **A progress bar** (`bar`) is a pale slot with pointed ends and a navy edge, filled in amber. An empty bar is only the slot; any progress shows at least a sliver of fill; a cream diamond marks where the fill ends once the bar is 15% full, always inside the bar, and a full bar has none. Done is green.
- **A graph** has round amounts up its side (`scale`: steps of 1, 2, 2.5 or 5 times a power of ten, ending over the highest amount), a firmer line at zero whenever the history went under it, dates along the bottom (`dates`), and a fill under the line that fades down. The line ends at the total printed above it.
- **A switch** (`switch`) is a green plate with a tick and `On`, or a pale plate edged in red with a cross and `Off`.
- **A list row** is 38 tall with a thin line between rows: a mark, the name, an optional middle column, then a date or a bar, and the number on the right, which every row of a group keeps in one column. A long list is drawn as sections, one per heading, like every other card. A long name is cut with three periods, never wrapped into the next column.
- **A mark** (`mark`) is an empty diamond for not yet, a green diamond with a tick for done. A brown star means pinned.
- **An item tile** (`tile`) is the game's item tile: a gradient by rarity (1 grey, 2 green, 3 blue, 4 purple, 5 gold) with cut corners, the picture or a drawn sign on it, and a navy foot under it with the amount or level in cream. A tile with no amount has a small gold diamond in its foot.
- **A reward** on a quest row is a small plate with the XP it pays, in the page's tone while open and green once earned. The last row of a group is the extra for finishing all of them: one diamond per quest, filled as they are done, the count, and the extra XP.
- **Empty** (`empty`) is a short gold divider with a diamond, and two or three words saying what is missing, always inside a section under its heading.
- **Locked** is a padlock (`lock`) in place of the mark or next to the reason, soft text, and a grey tile with a padlock in place of the picture.
- **A price** (`price`) is the coin and the amount, with the price before a discount struck through to its left.

## Drawing one

A card is a plain function that takes `look` (the member's background, accent and font) and a dict of what to show, and returns a `BytesIO`. It reads no database and does not talk to Discord. PIL is imported inside the functions.

```python
card = Card.page(height, look, "Stats", (member_name, server_name))
top = card.section(EDGE, y, WIDTH - EDGE * 2, 120, "Records")
card.stat(EDGE + 12, top + 3, 300, "Active days", "112")
return card.png("stats")
```

Send it with `await render(draw_stats, look, data)`, which draws in a thread under `DRAW_LOCK`, one card at a time.

Then look at it, in every state it can be in: nothing yet, full, locked, a very long name, a huge number, a light and a busy background. `tests/test_mora_cards.py` draws every card with those.

## Emojis

Every button and menu choice under `/mora` has an emoji, set in one dict, `EMOJIS` in `commands/Events/mora.py`: the name of the picture, its id as an application emoji, and the plain emoji shown while the id is 0. The pictures are 128 by 128 transparent PNGs in `assets/emojis/`, which is not in git because they are Genshin Impact item icons (copyright HoYoverse, taken from `enka.network/ui/UI_ItemIcon_<number>.png`). Upload each as an application emoji under its name and put the id in the dict.

| Name | Shown on | Game icon |
|---|---|---|
| `mora_profile` | Profile tab | Adventure EXP, `102` |
| `mora_stats` | Stats tab | Hero's Wit book, `104003` |
| `mora_xp` | XP tab | EXP crystals, `104013` |
| `mora_kingdom` | Kingdom tab | Crown of Insight, `104319` |
| `mora_settings` | Settings tab | gear gadget, `220021` |
| `mora_balance` | Balance | Mora coin, `202` |
| `mora_items` | Items | crystal, `113021` |
| `mora_milestones` | Milestones | goblet, `220005` |
| `mora_sigils` | Sigils | Electro Sigil, `107014` |
| `mora_quests` | Quests | Adventurer's Experience notes, `104002` |
| `mora_track` | Track | Intertwined Fate, `223` |
| `mora_preferences` | Preferences | Genesis Crystal, `203` |
| `mora_customize` | Customize | shell, `141` |
| `mora_chests` | Chest drops switch | Realm Currency coin, `204` |
| `mora_minigames` | Minigames switch | Acquaint Fate, `224` |
| `mora_sigil_drops` | Sigil drops switch | crescent sigil, `107012` |
| `mora_restore` | Restore Streak choices | Primogem, `201` |
| `mora_another` | Another Amount choice | Masterless Stardust, `222` |

## Speed

`/mora` reads the member's look (cosmetics, Elite, avatar, decoration) and their four totals at the same time, and the first Balance uses those totals instead of reading them again. A place across all servers comes from one count of everyone's totals, kept in memory for five minutes per currency (`TOTALS` in `mora.py`) and made again in the background when it is old; the member's own total is always read fresh. Cards are saved at PNG effort 2 (`PNG_EFFORT` in `cardBase.py`), half the time of 6 for a file about a sixth larger.
