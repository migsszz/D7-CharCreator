# D7 Character Creator

Makes new recruitable characters for **Disgaea 7 Complete** with the Overlord mod (PC).

A new character starts as a copy of one that is already in the game. You choose:

- name, title and description
- the look, with a live 3D preview: any color of the skin, hair, face and outfit, and the size
- animations in the preview: idle, walk, attacks and more, with a timeline
- the scenes of your character's special skills, with their effects, props, ground, sky, sounds,
  voices, enemies, damage numbers, fades, shakes, blur and color filters, and with the light and fog of
  the map, seen through the camera of the game or your own
- body, hair and face from any other character (experimental)
- single pieces, such as shoulder armor, collars or belts: hide them, move, turn and resize them, or add
  some from any other character (experimental)
- your own textures: save them as pictures, paint on them and load them again (experimental)
- your own models from `.dae`, `.glb` or `.gltf` files, as the whole character or as single pieces (experimental)
- the voice, from any other character or none, with lines to try
- Hell Mode: any Infernal Treasure in the game, or none (see below)
- your own portrait and cut-in, from a picture file or straight from the 3D view, in any pose
- base stats, aptitudes, masteries, resistances, movement, counter, critical
- main evility, learned evilities and skills, with the level each is learned at
- mana cost of the recruit bill and starting level

## Hell Mode

- A character can use Hell Mode if they have an Infernal Treasure. The game keeps it locked until a script
  releases it, so **talk to your character once in the base** after recruiting them. Their usual lines there are
  replaced by one about the treasure.
- A character who already joined you keeps the treasure they have. Set it before you recruit them.
- The seven heroes' treasures also have a special attack in the game. The creator does not add it.
- If it stays locked, the game's own bill "Freely Use Infernal Treasures!" can give a treasure to any character.

## Pieces and textures

- Under **Look > Pieces**, switch on "Click the character to choose its pieces" and click. Chosen pieces turn orange.
  "Move or resize" takes them off as a group with its own sliders.
- "Add pieces from someone else" shows a second character to click on. Added pieces get their own colors.
- A piece is whatever the game's artists left loose. What is one with the body cannot be taken off alone. Very
  small pieces go with the larger one next to them.
- Added pieces follow the same joints as on the original. If one bends oddly, choose a single joint under
  "Moves with". Pieces from monsters usually need that, and some moving.
- Pieces can cut through the body in some moves. Play a few to check.
- A character can have 8 groups of added pieces.
- Hiding a piece can show a hole, because the game's models have nothing under some clothes.
- **Look > Your own textures** saves each texture as a PNG. Paint on it in any image editor, keep its size, and load
  it. The layout is a second PNG with the outlines of the model, to use as a layer. Places that are see-through in
  your picture keep the original.
- A painted texture is final: the color swatches no longer change it. Choose the colors first.
- The game's texture format holds few colors per 4 × 4 pixels, so very fine details get a little rougher.
- Painted textures are kept in `mods/d7cc_characters`. Keep your own pictures as well.

## Import a model

1. Choose who the character is based on. The model gets the moves, skills and size of that character's body.
2. Under **Look > Your own models**, choose **Import a model** and pick the model file and all its pictures
   together, or one `.zip` with everything.
3. **Use as whole character** replaces the game's model. **Choose pieces** adds only some of it, for example a braid
   or a shoulder guard. Pieces can be moved, turned, resized and hung on any joint.
4. Watch some moves in the preview. If an arm or leg goes the wrong way, open **Name and joints** and correct which joint is
   which, or where the model looks.

From Blender, use **File > Export > glTF 2.0** with the format **glTF Binary (.glb)**, and leave the compression off.

- A model with a skeleton of two arms and two legs works best. Names from Mixamo, Rigify, Unreal and VRM are
  known, others are guessed from the shape. The arms may point straight to the sides.
- The proportions of arms, legs and body change to those of the game's character, because the moves need it.
  Try another body if it looks odd.
- A model without a skeleton moves as one stiff piece. That is right for armor and other hard things.
- There is no expression, no moving mouth, and no swinging hair or cloth in an imported model.
- See-through parts such as flames are left out, because the game shows characters without them.
- Pictures become 8 to 2048 pixels wide and high. Those of 256 or less are enlarged with sharp pixels.
- Folders next to the pictures with other versions of them, such as `Red/skin.png`, become color sets to choose from. A
  texture you painted yourself stays the same in all of them.
- At most 120,000 points. The game's own characters have about 40,000 to 50,000.
- Only share models that you made or may share.

## Good to know about looks

- Very similar colors share one swatch, so changing pale skin can also change a cream cape. A strong
  shadow can be a swatch of its own.
- A new body brings its own animations, size and basic attack. Stats, skills, voice and head stay. The skin
  is matched to the face.
- A humanoid with a monster body, or the other way round, may have broken weapon moves and skills.
- "Hair" is everything that moves with the head, so hats, horns and ears come along.
- Swapped hair moves stiffly with the head. Expressions that the new face does not have do nothing.
- Animations play without weapons, effects, camera moves and any physics the game adds. A move that looks
  right here still has to be checked in the game.
- Skill scenes are close to the game, not the same: glow, the shadows of the ground and a few shakes are missing. Cliffs show one texture from top to bottom, and
  some simple shapes on maps are left out. The page says what it could not find or show. Effects need a
  browser that can show the game's textures; Chrome, Edge and Firefox on a PC can.
- The damage number is an example that you type in, because the real damage depends on the battle. Most skills
  show their number only after the scene; here it comes with the first hit. The colors, the bounce and the
  time are those of the game, the letters and their size are not.
- Blur that a skill's script asks for is copied from how the game draws it. The even (Gaussian) blur has a
  guessed strength.
- The light of a map uses the colors, directions and places of its lights from the game. How bright they make the
  ground is a guess, and characters keep their own colors. Fog and color correction use the formulas of the game.
  Of the filters that a script can turn on, sepia and negative are shown. The tone of sepia is a guess.
- Sounds come from the skill's script. When the game picks a line at random, so does the preview. Echo and other sound effects are missing.
- Pictures taken from the 3D view never include effects, ground, sky, enemies or fades, so that their background stays clear.
- The enemies in a scene are all the same character, which you can choose. They stand until the scene hits them.
- A new voice is used wherever the game picks a line for the character. Lines that belong to a skill, such as
  those of story characters, stay as they are.
- Copies of a character inside a scene keep the original look.
- Skills that play on the map, like most magic, have no scene of their own.
- A scene made for another character only moves the joints that both have.
- Hand poses for holding weapons are not in the list of moves.
- A character with a changed look has one color set. "Change Colors" in the game has nothing to offer.
- Models are not made here. Make them in a program like Blender and import them, or combine and paint what is in the game.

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
| `d7cc_imports/` | The models you imported. Characters that use one need it when you change them, but not in the game. |
| `mods/_loader/enabled_mods.txt` | Adds `d7cc_characters`, if the file exists. |
| `mkplugins/overlord_edition.ini` | Adds a line per character under `[Recruit]`, and under `[PortraitAtlas]` and `[PaletteMenu]` if it has its own look or pictures. |
| `d7cc_backups/` | A dated copy of those two files from before each change. |

The tool reads models and textures from the game's `.dat` archives and from the mods that are switched on.
It never changes them.

IDs in use: characters 12000-13999, bills 1910-1999, models 401200000-401201999, textures 23000-23899, window
faces 4000-4899. IDs that another installed mod uses are skipped.

## Development

Python standard library only.

    python -m unittest
    python -m d7cc --game "path/to/game" --no-browser

- `d7cc/tables.py` reads the merged tables in `mods/_generated/data/database`
- `d7cc/game.py` finds the game, checks a character and writes the files
- `d7cc/archive.py`, `d7cc/texture.py` and `d7cc/model.py` read and write the game's file formats
- `d7cc/motion.py` reads the animations and finds the scenes of skills
- `d7cc/effects.py` reads the effects and props of skill scenes
- `d7cc/script.py` follows the Lua scripts of skills, as text or compiled, without running anything else
- `d7cc/stage.py` notes what a script plays, shows and does to the camera, and when
- `d7cc/scenery.py` reads battle maps and skies, `d7cc/sound.py` reads sounds
- `d7cc/looks.py` splits models into parts, finds their colors and combines them
- `d7cc/importer.py` reads models made elsewhere, `d7cc/imports.py` fits them to a body of the game and keeps them
- `d7cc/server.py` and `d7cc/web/` are the local page

The tests use made-up data. Do not commit files from the game, a mod or a save.
