# Portrait Scout

Finds the speaking creatures of an Infinity Engine mod - or a whole install (BG1EE, SoD, BG2EE, EET, IWDEE, and classic BG1, BG2, IWD) - and shows who talks, how much, what portrait each one has and where they turn up. Then it helps you fill the gaps: propose portraits, generate new ones, and export the lot as a WeiDU mod.

It only **reads** your game folder. Nothing there is installed, changed or deleted.

| Creature | Lines | Portrait | Race | Gender | Animation | CRE file(s) | Area(s) |
|---------------------------------------------------------------------------------|
| Skie | 21 | SKIEL | Human | Female | Thief Female Human | SKIE | AR0700 Docks District |
| Urnn Indigospit | 11 | L#SSMAG | Human | Male | Mage Male Human | L#SSMAG | AR1203 Firkraag's Dungeon |

![Portrait Scout gallery](screenshot.png)

## Requirements

- [Python](https://www.python.org/downloads/) 3.8 or newer **with tkinter** - the python.org installer has it (keep "tcl/tk and IDLE" ticked, and tick "Add python.exe to PATH"); Linux: `python3-tk`.
- [Pillow](https://pypi.org/project/pillow/) (`pip install pillow`) for generating portraits and JPG previews.
- A game folder (one with `chitin.key`). Not classic IWD2 or Planescape: Torment.
- Optional: [ffmpeg](https://ffmpeg.org) on PATH to play WAVC/ACM and Ogg sounds; [Near Infinity](https://github.com/Argent77/NearInfinity/releases) for the sprite view - its Windows installer brings its own Java, or put `NearInfinity.jar` in the Portrait Scout folder and install [Java](https://adoptium.net/).

**To generate portraits** you also need an image engine - none comes with Portrait Scout. Any one of:

| | needs |
|---|---|
| **Forge Neo** with FLUX.2 Klein (recommended), in `engine-neo\` | NVIDIA, 16 GB video memory, 16 GB RAM, ~30 GB disk |
| **Forge** with FLUX.1 dev (nf4), in `engine\` | ~8 GB video memory, ~15 GB disk |
| **Your own** - anything with an Automatic1111 / Forge API, any model, this machine or another | nothing to install |

Less video memory still works: **Video memory** under Setup's Defaults lists what your card has, and a smaller card loads the model in parts, slower. **Setup** (blue button, top right) has a tab for each of the three and shows only the steps of the one you pick. [generator/README.md](generator/README.md) has the model links and the `settings.json` for each.

## Use

1. Unzip into a folder of its own and run **Start Portrait Scout.bat** (or `python portrait_scout.py`). It writes its reports, pictures and mods beside itself, so keep it out of the game folder.
2. Set the **Game folder** (the one with `chitin.key`), then the **Mod folder** - empty, or the game folder, lists the whole install. Both are remembered.
3. Press **Analyze** (a minute or two on a large install).

| Tab | What it holds |
|---|---|
| **Gallery** | Creatures as cards with their portraits, 200 to a page. Opens here. |
| **Expanded** | The same, opened out: pictures made for every creature listed, to pick from. |
| **Table** | Every speaker, sortable, with lines, portrait, race, gender, animation, creature files and areas. |
| **Looks** | The words pictures are built from: `looks.json` for races and roles, and what is kept against one named creature. |
| **Propose** | Choose a picture for a creature, or make one, and crop it to a game portrait. |
| **Pool** | Every picture made and not used: hand out, import, mark, delete. |
| **Proposals** | Everything you have chosen a picture for, and the exports. |
| **Problems** | What stands between the proposals and an export. |

**Search** (**Ctrl+F**) filters Table and Gallery; every word must match. **Sort** orders by lines or name, as does clicking a table heading. **Party NPCs** off hides the joinable ones.

**Double-click** a creature for its lines: play the voiced ones, search them, and see "Where this comes from" when a speaker had to be worked out. Click a creature or CRE name to copy it; right-click a portrait to save it.

A `<ModName>-creatures.txt` report is written each time. **Creature list...**, beside the filters on Gallery and Table, saves it elsewhere - as `.csv` it writes more per creature: the small portrait, pixel sizes, dialog files, and a `notes` column saying how an uncertain speaker was worked out.

### One row, or several

Creatures merged only because they share a name and look alike - a mod's 27 "Commoner" - can be **decloned** into a row each, from the gallery card, the lines window or the portrait's right-click menu. Creatures sharing a single creature file are never split this way. Reading the mod's own files, a bunch the game can only name splits one creature per dialog.

Two creatures **of the same name** become one row only when they share a creature file or portrait, or do not differ in race, gender and animation - so two different "Guard" creatures stay apart. Different names are never merged. (`--merge-names` forces it by name alone.)

## Reading the mod's own files

When the mod is not installed in the game folder you picked, **Analyze** works from its own `.d`, `.tra`, `.tp2`, `.cre`, `.baf` and `.are` files instead of matching text against the installed game. (`--source` from the command line.)

- The mod need not be installed; all components get counted, and every line comes with its speaker.
- The game folder is still needed: it names the NPCs the mod only adds lines to (Imoen, Jaheira...).
- Crossmod dialogs that are not installed are undetectable and show as `Unknown (DIALOGNAME)`.
- **Show mod's own portraits only** switches the gallery to the pictures the mod itself ships.

## Proposing portraits

**Propose portrait...** on a gallery card or in a lines window opens the **Propose** tab for that creature. **Select image...** takes a picture from a file, **Generate** makes one; either way it joins the candidates, so the crop box applies. **Use this** cuts it to **169x266** or **210x330** and proposes it - **Head zoom** above 1 crops closer, and the yellow box shows what is kept.

A lines window names the others using that portrait, and **Use for others...** hands the picture to any of them. Proposals are kept per analyzed mod and come back when you analyze it again; **Saved sets...** on the Proposals tab holds earlier ones. **Hide generator settings** folds the description and pickers away, for when you are only choosing files.

### In bulk

**Propose from folder...** matches a folder of pictures to creatures **by file name** - `ACHEN.bmp` to `ACHEN.CRE`, which is how portrait projects and **Create mod** name theirs, so an exported set reads straight back in. It also matches the portrait name, so `HALFG3.bmp` covers every creature wearing HALFG3. Subfolders are read, existing proposals are left alone, and it says what would happen before writing anything.

**Select**, in the gallery toolbar, puts a tick box on every card, with **All**, **Proposals** and **None**. **Use portraits they have now** proposes, for each ticked creature, the portrait it wears in your game, copied out of `override`. A creature can look covered on your install only because another mod put a picture there; a mod built from that has a hole in it for everyone else. This finds them. Pictures from the base game are left out, and hand-picked proposals are not overwritten.

### The pool

Every picture made and not used is spare, and the **Pool** tab is all of them: search, narrow by race and sex, sort by newest, creature or folder. **Use for...** hands the ticked ones to creatures you pick - one picture to all of them, or several dealt out in turn, so twenty commoners get twenty faces at once.

**Import...** copies in pictures made anywhere else, whatever they are called. Those belong to nobody, so **Mark as...** says what is in one (a race, a sex, either left empty) and it sorts like the rest; several ticked pictures take one mark together. **Refresh** reads the folder again.

The pool is also down the right of the **Propose** tab, which is the way to use it when working creature by creature: what was made for the one in hand comes first, and **More...** opens the whole pool to pick from.

## Problems

Three sections: what is unanswered, what you have decloned, and **Settled** - what you fixed and what you did, with everything you ignored kept under it and able to come back.

Two kinds of problem. Two creatures wanting the **same creature file** with different pictures: the game keeps one portrait per file, so one would win and the other go quietly. And one creature **standing in several places** - six Bear Tribe Warriors in a room are six actors pointing at one file.

**Declone copy** answers both: it copies the creature file so each place wears its own face, the way HPS's Declone Areas NPCs does. The copies install as a component of their own, so whoever installs your mod can take the portraits and leave the copies.

## Generating portraits

The **Propose** tab works on the selected creature, or on nothing at all - pick Race, Gender and Role and it writes the description for you.

- **Description** comes from the creature's gender, race and animation, plus a face drawn from its own file. The same creature always gets the same face. Edit it freely; what you type wins.
- **Race**, **Gender** and **Role** start from the creature's file and do nothing until changed, which rewrites the description.
- **Role** is who they are - Fighter, Cleric, Mage, Thief, Monk, Soldier, Noble, Peasant, Beggar, Sailor, Courtesan - and picks what they wear. **Outfit** overrides that; the creature's colors go into it.
- **Look** is the skin (Flux paints clean young skin unless told otherwise), **Age**, **Mood** the expression, **Scars** None to Wounded, **Grime** Clean to Filthy.
- Sprites with a look of their own keep it: the Fat Man is drawn fat, bald and clean-shaven; the Ogre and Hobgoblin keep their horned helmets.
- **Background** is what is behind them; `{random}` picks one of the muted earth schemes in `background_palettes`.
- **LoRA** off drops the `<lora:...>` part - worth it for horns, green skin and anything a LoRA paints away.
- **Prompt** and **Generator settings** hold the words sent and the model, size, steps, sampler and CFG. **Test**, beside Save, asks your generator what it has and fills the model, sampler and scheduler lists from the answer.

All the word lists - `role_terms`, `outfit_terms`, `look_terms`, `scar_terms`, `grime_terms`, `mood_terms`, `sprite_terms`, `race_terms` - live in `generator/looks.json`, which the **Looks** tab edits without leaving the program. Its other sub-tab, **Individuals**, is what is kept against one named creature: its role and its look, with **Import notes...** to read them in from a guide (`.xlsx` or `.csv`).

### Start from: the face bank

The model paints nearly the same face for the same words, whatever the seed. **Start from** fixes that: each picture starts from a real face, which the words then turn into the character.

- **Face bank** (default): a new face for every picture, of the picture's own gender (`faces\human\male`, `faces\human\female`). `faces\human` covers any race without a folder of its own; children use `faces\child`. Faces are dealt like a shuffled deck. Monsters with a face like a person's - orcs, goblins, half-ogres, and an undead orc like any other - start from one too, and **Two passes** paints the creature over it. Beasts, kobolds, skeletons and ghosts are left to the words.
- **Its portrait**: starts from the creature's own portrait.
- **Nothing**: plain.

The number beside it is the strength (0.68; 0.6-0.72 works, lower keeps more of the start face). Bank pictures take 6 steps, set under `face_bank` in `generator/settings.json`. Any picture can be added to a bank folder - 656x1024 is best.

**Getting the faces:** press **Download faces** in **Setup**. It fetches `PortraitScout-faces.zip` from the [Realistic AI Face Bank](https://github.com/smeagolheart/PortraitScout/releases/tag/faces-realistic) release and unpacks it into `faces\`; the **Bank** list beside it picks which bank to get. The bank is released separately, so new faces need no new version of the program and a new version is no reason to download them again. The photos are synthetic faces from [SFHQ](https://github.com/SelfishGene/SFHQ-dataset) by David Beniaguev (MIT License) - nobody's likeness. Without them, Start from works as Nothing.

### Expanded: a picture for every creature

**Expanded** makes pictures for every creature listed in one go - the filters above decide which. Each gets **2** candidates (set by **Each**), made as Propose would make them. Generating takes 2-3 seconds a picture.

- **Click** a picture to propose it then and there: cut to the portrait size and head zoom set in Propose, exactly as **Use this**, and marked **✔ Proposed**. Click again to take it back.
- A creature with a portrait or proposal already shows it first as **Keep**, and is not made again.
- **Crop** moves the yellow box; **Reroll** makes new candidates; **Open in Propose** opens one by hand; **Discard unchosen** deletes the leftovers of every creature you have chosen for; **Hide picked** shows only what is left.
- **Stop** stops after the picture in hand, and **Generate** carries on where it left off.
- Left out: creatures with a proposal (unless **Redo proposed**), party NPCs (unless ticked). Creatures that already have a portrait are *included* - tick **Skip if has one** to leave them.

### Touching a portrait up

**Touch up** works on the picture after the engine has painted it, because the engine paints what it recognizes whatever the description says - a commoner comes out as handsome as a prince, a broken nose comes out straight. It works on a finished game portrait too, which joins the candidates in Propose, and a picture already portrait-sized comes back the same size.

Tabs for Skin, Lips, Spots, Shape and Picture. Skin, lips and a **spot color** for anything you click - an eye, a gem, a cloak trim - move the hue that is already there rather than painting over it. **Creases**, **grime** and a **ghostly** fade apply to the whole face.

Click to put a **shape point** down, then push the face out of shape (**Swell**) or cut it: a healed **scar** or fresh **wound**, with Length, Width, Angle, Ridge and Edge. A scar is mixed from the skin's own color where it falls, so it reads on a drow as well as a farmhand. **Light it** puts a glow or flame in the shape of an eye, with **Spill** and **Shadow**. **Paint these in** settles a pass and clears the marks; **Undo** takes back a step.

Ctrl+wheel zooms, so a 169x266 portrait is not worked on at stamp size.

## Create mod

**Create mod...** turns your proposals into a ready-to-install WeiDU mod in `mod\<name>\`, with a copy of WeiDU beside it taken from your game folder:

```
mod/
  setup-my_portraits.exe        a copy of WeiDU
  my_portraits/
    setup-my_portraits.tp2      the installer
    readme.txt                  what it is and how to install it
    portraits.txt               set, creature file, picture, creature, areas
    my_portraits.ini            so Project Infinity lists it
    portraits/blackhearts/      b!aster.bmp ...  portraits.txt
```

Each picture is named after its creature file and written into both portrait slots; any picture will do, as **Create mod...** cuts it to shape, shrinks it and saves a 24-bit BMP, so a square photo is cropped rather than squeezed. Each set - one per analyzed mod - is its own choice in the installer, offered twice: give the portraits to every creature listed, or only to those with none. Creatures not in your installed game are skipped.

Edit `portraits/<set>/portraits.txt` and create the mod again to change what installs. The same name updates that mod; another name starts a new one.

### Creatures a mod copies

A quest mod often builds a creature by copying one of the game's own - CotSC makes its Bassilus with `COPY_EXISTING ~BASSIL.CRE~ ~override/QRBSLUS.CRE~`. The copy keeps whatever the original had, portrait included; install the mod before whatever gave that original its portrait and the copy gets nothing, which is why a creature can lose its face on a reinstall.

Analyze reads the installer for those copies. A creature wearing a borrowed face is marked **borrowed**, the Portrait column reads `(none) <- FARM`, and its window names the file it came from. **Create mod...** writes them in so the copy keeps looking like the original whatever the install order. **Everything I see** does the lot; untick it to decide separately about copies of stock faces, and whether pictures are carried or only named.

## Sharing work

**Export work...** on the Proposals tab writes what you have proposed - pick the type in the save window. A `.zip` holds the pictures chosen, which creature each is for, what you set aside, what you decloned and what each picture was asked for, plus a readable `how-these-were-made.txt`. **Import work...** takes one in and matches the creatures to the ones here, which works even when the two of you read the mod differently. Anything you have already chosen is kept unless you say otherwise.

A `.txt` is the list alone, one line per creature file, to read or work from by hand.

**Preview page...** saves a single web page of the proposals at game size, with a search box - **Create mod...** puts one in the mod, and **Export work...** in the zip.

If a proposed picture is deleted, a red **Missing picture(s)...** button appears on the Proposals tab and points each one at another crop of the same picture where there is one.

## Columns

![Portrait Scout table view](screenshot2.png)

- **Lines**: NPC lines spoken (player replies excluded).
- **Portrait**: large portrait name, or `(none)`, `(file missing)`, `(creature not found)`.
- **Race / Gender / Animation**: from the creature file and the game's `race.ids` / `animate.ids`.
- **Area(s)**: maps the creature appears in - placed by the area file, made by a spawn point, or created by its script. Creatures seen only in a dialog have none.
- **CRE file(s)**: creature files sharing the dialog. **Bold** (`[brackets]` in the table) means the mod ships or names that file.
- **Proposed portrait**: your proposal (table only).

## Command line

```
python portrait_scout.py --cli "C:\Games\BG2EE" "C:\Games\BG2EE\MyMod" --out creatures.txt --csv creatures.csv
python portrait_scout.py --source "C:\Games\BG2EE\MyMod" --game "C:\Games\BG2EE" --out speakers.txt
```

`--cli` analyzes as the window does (`--merge-names` merges same-named creatures); `--source` reads the mod's own files. `--help` lists the rest.

## Tests

```
python test_portrait_scout.py
```

Covers what runs without a game folder, a window or an image engine: the .CRE struct offsets and the two readers that use them, the WeiDU `.d` parser, text normalizing, the color words a palette turns into, the mod-export helpers, and cutting a picture down to a game portrait.

## Notes

- It reads `chitin.key`, the archives, override and `dialog.tlk` directly. Only uncompressed archives, as in the Enhanced Editions.
- Without **Read the mod's own files**, matching is by text: accurate, not perfect. Unlinked speakers show as `Unknown (DIALOGNAME)`.
- If Portrait Scout cannot start, the error is kept in `temp\portrait_scout_error.txt`.
- Folders, proposals and your choices live in `portrait_scout.settings.json` next to the script; delete it to start over.
