# Cards

How a drawn card looks, and the one place it is drawn from. Every card under `/mora`, and the profile card `/customize` previews, is built on `commands/Events/cardBase.py`. A new card uses the same pieces, so cards cannot drift apart. The look is Genshin Impact's menus: a parchment page, dark navy headings, thin gold lines, four-point stars and diamonds.

The rules for what members see in [voice.md](voice.md) hold on a card too: show it, keep sentences off the card, the same thing looks the same everywhere, and nothing is joined by a dot symbol.

## Palette

| Name | Colour | Used for |
|---|---|---|
| `PARCHMENT` | 236, 229, 216 | The page |
| `PAPER` | 244, 239, 229 | The inside of a section |
| `NAVY` | 59, 66, 85 | Headings, the empty part of a bar, tags |
| `INK` | navy text | Names and numbers |
| `SOFT` | grey-brown text | Labels, notes, what is locked or not yet reached |
| `GOLD` | 211, 188, 142 | Lines, stars, diamonds, the note in a heading |
| `AMBER` | 224, 164, 60 | The filled part of a bar |
| `BROWN` | dark gold text | A value that stands out on paper: a rank, an elite reward, a perk |
| `GREEN` | 118, 160, 52 | Done |
| `RED` | 204, 82, 68 | Broken or lost |

A member's accent colour replaces amber in bars and the graph line, and colours their name on the profile banner. It is never used raw: `readable` lightens or darkens it, keeping its hue, until it shows on what is behind it, and `bar_fill` keeps a bar apart from both its navy track and the cream page. Text on a picture has a dark edge and a shadow, and the picture is darkened behind it. Headings are always navy, whatever the accent.

A member's font is used for all text on their cards. A character their font cannot draw (Chinese, Japanese, Korean) is drawn in the card's own font (`pieces`).

## Numbers

A number is written in full with commas under a million and short from there (`number`): `999,999`, `1.3M`, `2M`, `12B`. `short` keeps one decimal under a hundred of a unit and never ends in `.0`. A place is `#1,934`. A number is never cut with periods: `count` writes it short and then makes it smaller until it fits.

## Shapes

- **The page** is 720 wide, drawn at twice that and saved as a PNG. It has a double gold line around it with a diamond in each corner. No rounded boxes, no shadows under panels, no see-through dark panels.
- **The banner** on top is a strip of the member's own background, darkened, with a four-point star and the page's name on the left and the member and server on the right. A gold line with a diamond in the middle closes it. The profile card has a taller banner with the avatar, frame, names and title.
- **A section** (`section`) is a navy heading plate with two cut corners, a star, the name and an optional gold note on the right, over a paper box with a thin line around it.
- **A number** is a soft label with a big ink value. `stat` puts them on one row with a small diamond, `cell` stacks them and centres them.
- **A progress bar** (`bar`) is a navy bar with pointed ends, filled in amber, with a cream diamond where the fill ends. A full bar has no diamond. Done is green.
- **A list row** is 38 tall with a thin line between rows: a mark, the name, an optional middle column, then a date or a bar, and the number on the right, which every row of a group keeps in one column. A long list is drawn as sections, one per heading, like every other card. A long name is cut with three periods, never wrapped into the next column.
- **A mark** (`mark`) is an empty diamond for not yet, a green diamond with a tick for done. A brown star means pinned.
- **An item tile** (`tile`) is the game's item tile: a gradient by rarity (1 grey, 2 green, 3 blue, 4 purple, 5 gold) with cut corners, the picture or a drawn sign on it, and a navy foot under it with the amount or level in cream. A tile with no amount has a small gold diamond in its foot.
- **Empty** (`empty`) is a short gold divider with a diamond, and two or three words saying what is missing, always inside a section under its heading.
- **Locked** is a padlock (`lock`) in place of the mark or next to the reason, soft text, and a grey tile with a padlock in place of the picture.
- **A price** (`price`) is the coin and the amount, with the price before a discount struck through to its left.

## Drawing one

A card is a plain function that takes `look` (the member's background, accent and font) and a dict of what to show, and returns a `BytesIO`. It reads no database and does not talk to Discord. PIL is imported inside the functions.

```python
card = Card.page(height, look, "Statistics", (member_name, server_name))
top = card.section(EDGE, y, WIDTH - EDGE * 2, 120, "Records")
card.stat(EDGE + 12, top + 3, 300, "Active days", "112")
return card.png("stats")
```

Send it with `await render(draw_stats, look, data)`, which draws in a thread under `DRAW_LOCK`, one card at a time.

Then look at it, in every state it can be in: nothing yet, full, locked, a very long name, a huge number, a light and a busy background. `tests/test_mora_cards.py` draws every card with those.
