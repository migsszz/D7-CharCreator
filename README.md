# D7 Character Creator

Makes new recruitable characters for **Disgaea 7 Complete** with the Overlord mod (PC).

A new character starts as a copy of one that is already in the game. It keeps that character's model,
animations, portrait and voice. You choose:

- name, title, description and color
- base stats, aptitudes, masteries, resistances, movement, counter, critical
- main evility, learned evilities and skills, with the level each is learned at
- mana cost of the recruit bill and starting level

New portraits, recolors and custom models are not supported yet.

## Use it

1. Install the Overlord mod and start the game once, up to the title screen. The mod loader writes the
   tables this tool reads. Then close the game.
2. Install [Python](https://www.python.org/downloads/) 3.8 or newer if you do not have it.
3. Download this repository (**Code > Download ZIP**), unpack it and double-click `D7CharCreator.bat`.
   The tool opens in your browser. It runs only on your computer.
4. Make a character, start the game, and pass the "Recruit ..." bill in the Dark Assembly.

**Back up your save first.** If a character is in your party, dismiss them and save before you remove
them here. A save that still has a removed character may not load.

After you update Overlord, open the tool again. If the update reset the mod's settings, the character
shows a warning. Open it and save it again to fix that.

## What it changes

| File in the game folder | Change |
| --- | --- |
| `mods/d7cc_characters/` | Everything about your characters. No other mod folder is changed. |
| `mods/_loader/enabled_mods.txt` | Adds `d7cc_characters`, if the file exists. |
| `mkplugins/overlord_edition.ini` | Adds one line per character under `[Recruit]`. |
| `d7cc_backups/` | A dated copy of those two files from before each change. |

Characters use IDs 12000-13999 and bills use IDs 1910-1999. IDs that another installed mod uses are skipped.

## Development

Python standard library only.

    python -m unittest
    python -m d7cc --game "path/to/game" --no-browser

- `d7cc/tables.py` reads the merged tables in `mods/_generated/data/database`
- `d7cc/game.py` finds the game, checks a character and writes the files
- `d7cc/server.py` and `d7cc/web/` are the local page

The tests use made-up data. Do not commit files from the game, a mod or a save.
