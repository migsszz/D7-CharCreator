"""Reads a Disgaea 7 install and writes custom characters into its mods folder."""
import base64
import copy
import json
import os
import posixpath
import re
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path

from . import effects, importer, imports, looks, motion, scenery, sound, stage, tables, texture
from .archive import AssetError, Assets, pack, unpack
from .tables import LANGS

MOD = "d7cc_characters"          # our own mod folder, nothing else is written in mods/
MANIFEST = "d7cc.json"
BACKUPS = "d7cc_backups"
IMPORTS = "d7cc_imports"
TABLE_DIR = Path("mods/_generated/data/database")
ENABLED = Path("mods/_loader/enabled_mods.txt")
INI = Path("mkplugins/overlord_edition.ini")

# Unused by the game and by Overlord. Kept under 16384 like every ID the mod uses.
CHARACTER_IDS = range(12000, 14000)
WISH_IDS = range(1910, 2000)

# Every character gets its own numbers in these ranges, worked out from its two IDs.
MODEL_BASE = 401200000           # + (character ID - 12000)
FACE_BASE, TEXTURE_BASE = 4000, 23000  # + 10 * (wish ID - 1910)
TEXTURE_SLOTS = 8                # big portrait, small portrait, six cut-ins
MAX_PORTRAIT_COLORS = 6
TALK_BASE, TALK_STEP = 145000000, 100  # + step * (character ID - 12000), then 1 to 13 for the lines
TALK_LINES = 13
TALK_SCRIPT = "data/script/d7cc_talk.lua"
# The game keeps Hell Mode locked until a script releases it. Talking to the character does that.
TALK_LUA = b"""-- Runs when you talk to a character from the D7 Character Creator (arg1 = character ID).
local module = {}

function module.release(arg)
  GameReleaseMakaiJingi(arg.arg1)
end

return module
"""
# Overlord draws a custom portrait with the picture positions of window face 1010.
PORTRAIT_DONOR = 1010

# image -> (width, height)
IMAGES = {"portrait": (338, 338), "small": (72, 72), "cutin": (336, 1080)}

FEATURE_UNIQUE = 88
CLASS_EVILITY_LEVELS = (50, 100, 500, 3000, 6000)
MAX_EVILITIES = 6
MAX_ACTS = 28

STATS = ("ATK", "DEF", "INT", "RES", "HIT", "SPD")
APTITUDES = ("HP", "SP") + STATS
ELEMENTS = ("Fire", "Wind", "Water", "Star")
WEAPONS = ("Fist", "Sword", "Spear", "Bow", "Gun", "Axe", "Staff")
RESISTS = WEAPONS + ("Monster weapon",)
MASTERIES = WEAPONS + ("Monster (ATK)", "Monster (INT)", "Armor")

# spec key -> (row key, label, lowest, highest)
NUMBERS = {
    "baseHP": ("Base HP", 1, 999), "baseSP": ("Base SP", 1, 999),
    "moveRange": ("Move", 0, 20), "jump": ("Jump", 0, 99),
    "attackRange": ("Attack range", 1, 9), "counter": ("Counter", 0, 20),
    "throwRange": ("Throw", 0, 20), "critical": ("Critical %", 0, 100),
}
LISTS = {
    "baseParam": ("Base stat", STATS, 1, 999),
    "equipRateParam": ("Aptitude", APTITUDES, 0, 999),
    "attributeRate": ("Element resistance", ELEMENTS, -100, 100),
    "weaponResist": ("Weapon resistance", RESISTS, -100, 100),
    "weaponMastarly": ("Mastery", MASTERIES, 0, 100),
}


# These follow the model for every character in the game, so a new body brings its own.
BODY_FIELDS = ("width", "height", "cellSize", "cellType", "hitRadius", "activateRadius", "moveType",
               "weaponHandType", "partsColorID", "exColorID", "scale2D", "normalAttack",
               "normalAttack_Giant", "attack_Giant")

# What characters from older versions may not have yet.
BLANK = {"look": {"body": "own", "hair": "own", "face": "own", "size": 100, "colors": {},
                  "hidden": {}, "added": [], "paint": [], "bare": False}, "portrait": False, "cutin": False,
         "voice": "own", "treasure": "own"}
# What a voice can be tried with: label, kinds of lines
VOICE_LINES = (("Attack", ("ATTACK1", "ATTACK2", "POW_ATTACK")), ("Skill", ("ATTACK_DECLARE", "FINISH_BLOW")),
               ("Damage", ("DAMAGE",)), ("Defeat", ("DEFEAT",)), ("Healing", ("HEAL",)), ("Level up", ("LV_UP",)),
               ("Turn", ("TURN_START",)), ("Victory", ("STAGE_CLEAR",)))
STAND, DAMAGE = 0, 30000  # moves


class CreatorError(Exception):
    """A problem the user can read and act on."""


# ---------------------------------------------------------------- files

def read_text(path):
    # latin-1 maps every byte to itself, so text we do not touch stays identical.
    return path.read_bytes().decode("latin-1")


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".d7cc-tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    except OSError:
        temp.unlink(missing_ok=True)
        raise


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def newline_of(text):
    return "\r\n" if "\r\n" in text else "\n"


# ---------------------------------------------------------------- text edits

def enabled_add(text, mod):
    """Return enabled_mods.txt with mod listed."""
    if mod in [line.strip() for line in text.splitlines()]:
        return text
    nl = newline_of(text)
    if text and not text.endswith("\n"):
        text += nl
    return text + mod + nl


def _section(lines, name):
    """(first line after the header, end) of a section, or None."""
    start = None
    for index, line in enumerate(lines):
        header = re.match(r"\s*\[([^\]]*)\]", line)
        if header and start is not None:
            return start, index
        if header and header.group(1).strip().lower() == name.lower():
            start = index + 1
    return None if start is None else (start, len(lines))


def ini_rules(text, name):
    """Active rules of a section as {number: text after the = sign}."""
    lines = text.splitlines()
    section = _section(lines, name)
    out = {}
    for line in lines[slice(*section)] if section else ():
        match = re.match(r"\s*(\d+)\s*=\s*(.*?)\s*$", line)
        if match:
            out[int(match.group(1))] = match.group(2)
    return out


def ini_remove(text, name, key):
    lines = text.splitlines(keepends=True)
    section = _section(lines, name)
    if not section:
        return text
    drop = re.compile(r"\s*(?:%d\s*=|; d7cc %d\b)" % (key, key))
    start, end = section
    kept = [line for line in lines[start:end] if not drop.match(line)]
    return "".join(lines[:start] + kept + lines[end:])


def ini_set(text, name, key, value, label):
    if ini_rules(text, name).get(key) == value:
        return text
    nl = newline_of(text)
    label = re.sub(r"[^A-Za-z0-9 '._-]", "", label).strip()
    rule = ["; d7cc %d %s" % (key, label) + nl, "%d=%s" % (key, value) + nl]
    lines = ini_remove(text, name, key).splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += nl
    section = _section(lines, name)
    if not section:
        return "".join(lines + [nl, "[%s]" % name + nl] + rule)
    start, end = section
    # Right after the last rule: comments further down belong to the next section.
    spot = max((i + 1 for i in range(start, end) if re.match(r"\s*\d+\s*=", lines[i])), default=start)
    return "".join(lines[:spot] + rule + lines[spot:])


def recruit_rules(text):
    """Active [Recruit] rules as {wish ID: (character ID, rest)}."""
    out = {}
    for wish, value in ini_rules(text, "Recruit").items():
        match = re.match(r"(\d+)\s*(?:,(.*))?$", value)
        if match:
            out[wish] = (int(match.group(1)), (match.group(2) or "").strip())
    return out


# ---------------------------------------------------------------- finding the game

def check_folder(path):
    """Return the game folder for a path the user gave, or raise CreatorError."""
    text = str(path).strip().strip('"')
    if not text:
        raise CreatorError("Enter the folder that has Disgaea7.exe in it.")
    folder = Path(text).expanduser()
    if folder.name.lower() == "disgaea7.exe":
        folder = folder.parent
    if not (folder / "Disgaea7.exe").is_file():
        raise CreatorError("Disgaea7.exe is not in that folder.")
    if not (folder / "mods").is_dir():
        raise CreatorError("That game folder has no mods folder. Install the Overlord mod first.")
    if not (folder / TABLE_DIR / "character.dat").is_file():
        raise CreatorError("The mod loader has not written its tables yet. Start the game once "
                           "with the mod installed, reach the title screen, close it and try again.")
    return folder.resolve()


def steam_roots():
    roots = []
    try:
        import winreg
        for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
            for value in ("SteamPath", "InstallPath"):
                try:
                    with winreg.OpenKey(hive, key) as handle:
                        roots.append(Path(winreg.QueryValueEx(handle, value)[0]))
                except OSError:
                    pass
    except ImportError:
        pass
    home = Path.home()
    roots += [Path(r"C:\Program Files (x86)\Steam"), home / ".steam/steam",
              home / ".local/share/Steam"]
    return roots


def find_games(roots=None):
    """Look for the game next to this tool and in every Steam library."""
    found = []

    def offer(folder):
        try:
            folder = check_folder(folder)
        except (CreatorError, OSError):
            return
        if folder not in found:
            found.append(folder)

    if roots is None:
        for parent in Path(__file__).resolve().parents:
            if (parent / "Disgaea7.exe").is_file():
                offer(parent)
        roots = steam_roots()
    libraries = []
    for root in roots:
        libraries.append(root)
        try:
            vdf = (root / "steamapps/libraryfolders.vdf").read_text("utf-8", "replace")
        except OSError:
            continue
        libraries += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', vdf)]
    for library in libraries:
        try:
            for exe in (library / "steamapps/common").glob("*/Disgaea7.exe"):
                offer(exe.parent)
        except OSError:
            pass
    return found


# ---------------------------------------------------------------- the install

def _learn(rows):
    """Drop empty entries and repeats (a few vanilla characters list a skill twice)."""
    out = {}
    for r in rows:
        if r["ID"]:
            out.setdefault(r["ID"], {"ID": r["ID"], "learnLv": r["learnLv"]})
    return list(out.values())


# The joints that added pieces can follow. app.js has their names.
JOINTS = ("Head_M", "Neck_M", "Chest_M", "Spine1_M", "Root_M") + tuple(
    "%s_%s" % (name, side) for name in ("Scapula", "Shoulder", "Elbow", "Wrist", "Hip", "Knee", "Ankle") for side in "LR")
BIT = re.compile(r"[bhf]\d{1,3}\.\d{1,7}")


def _bits(names):
    """The names of loose pieces, sorted. Raises ValueError."""
    if not isinstance(names, list) or len(names) > 2000 or not all(isinstance(n, str) and BIT.fullmatch(n) for n in names):
        raise ValueError
    return sorted(set(names))


def _import_id(ref):
    """The number of an imported model, or None."""
    found = re.fullmatch(r"import(\d{1,6})", ref) if isinstance(ref, str) else None
    return int(found[1]) if found else None


def _look(look):
    """Whether a look needs a model of its own."""
    return bool(look["body"] != "own" or look["hair"] != "own" or look["face"] != "own" or look["colors"] or look["size"] != 100
                or look["hidden"] or look["added"] or look["paint"] or look["bare"])


def _talk_id(ident):
    return TALK_BASE + TALK_STEP * (ident - CHARACTER_IDS[0])


def _slots(wish):
    """(window face ID, first texture ID) of a character."""
    return FACE_BASE + 10 * (wish - WISH_IDS[0]), TEXTURE_BASE + 10 * (wish - WISH_IDS[0])


def _model_id(ident):
    return MODEL_BASE + ident - CHARACTER_IDS[0]


class Game:
    def __init__(self, folder):
        self.folder = check_folder(folder)
        self.mod = self.folder / "mods" / MOD
        self.lock = threading.RLock()
        self.tables = {}
        for name in tables.READERS:
            path = self.folder / TABLE_DIR / (name + ".dat")
            try:
                self.tables[name] = tables.parse(name, path.read_bytes())
            except FileNotFoundError:
                raise CreatorError("%s is missing. Start the game once with the mod "
                                   "installed." % path.name) from None
            except tables.TableError as error:
                raise CreatorError(str(error)) from None
        self.assets = Assets(self.folder, self._mods(), skip=(MOD,))
        self.sources = OrderedDict()
        self.scenes = None
        self.library = imports.Library(self.folder / IMPORTS, write_atomic)
        self.pending = None  # an imported model whose pictures are not ready
        self.sounds = self.voices = self.treasures = None

    def _mods(self):
        """Mods that are switched on, in loading order. Without a list the loader loads all."""
        try:
            lines = [line.strip() for line in read_text(self.folder / ENABLED).splitlines()]
            return [line for line in lines if re.match(r"[^#;/\\.][^/\\]*$", line)]
        except FileNotFoundError:
            return sorted(p.name for p in (self.folder / "mods").iterdir() if p.is_dir() and p.name[0] != "_")

    # ---- our own characters

    def manifest(self):
        """The saved characters, as {character ID: entry}."""
        path = self.mod / MANIFEST
        try:
            data = json.loads(path.read_text("utf-8"))
            return {int(e["id"]): {"id": int(e["id"]), "wish": int(e["wish"]), "spec": {**copy.deepcopy(BLANK), **e["spec"],
                                            "look": {**copy.deepcopy(BLANK["look"]), **e["spec"].get("look", {})}},
                                   "files": [str(f) for f in e.get("files", [])]}
                    for e in data["characters"]}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError):
            raise CreatorError("%s is damaged, so nothing was changed. Fix or move that file "
                               "first." % path) from None

    def _write_manifest(self, entries):
        write_atomic(self.mod / MANIFEST, json_bytes(
            {"about": "Written by the D7 Character Creator. Needed to edit or remove its characters.",
             "characters": [entries[key] for key in sorted(entries)]}))

    def other_mod_ids(self):
        """IDs in the JSON files of every other mod, switched on or not."""
        used = {name: {} for name in ("character", "characlass", "charahelp", "wish",
                                     "model", "modelinfo", "modelsequence", "texture", "talk")}
        for name, ids in used.items():
            for path in (self.folder / "mods").glob("*/databases/%s/*.json" % name):
                mod = path.parents[2].name
                number = re.match(r"\d+", path.name)
                if number and mod != MOD and not path.name.endswith(".merge.json"):
                    ids.setdefault(int(number.group()), mod)
        return used

    def _free_ids(self, entries):
        others = self.other_mod_ids()
        ini = self._ini_text() or ""
        rules, faces = recruit_rules(ini), ini_rules(ini, "PortraitAtlas")
        taken = {c for c, _ in rules.values()} | set(entries)
        for name in ("character", "characlass", "charahelp"):
            taken |= set(self.tables[name]) | set(others[name])
        for name in ("model", "modelinfo", "modelsequence"):
            taken |= {i - MODEL_BASE + CHARACTER_IDS[0] for i in others[name]}
        taken |= {CHARACTER_IDS[0] + (i - TALK_BASE) // TALK_STEP for i in others["talk"]}
        wishes = set(self.tables["wish"]) | set(others["wish"]) | set(rules)
        wishes |= {e["wish"] for e in entries.values()}
        for wish in WISH_IDS:
            face, first = _slots(wish)
            if any(face + n in faces for n in range(10)) or any(first + n in others["texture"] for n in range(10)):
                wishes.add(wish)
        try:
            return (next(i for i in CHARACTER_IDS if i not in taken),
                    next(i for i in WISH_IDS if i not in wishes))
        except StopIteration:
            raise CreatorError("There are no free character or wish IDs left.") from None

    # ---- what the page shows

    def bases(self):
        own = self.manifest()
        out = []
        for row in self.tables["character"].values():
            if row["ID"] in own or row["ID"] in CHARACTER_IDS or row["classID"] not in self.tables["characlass"]:
                continue
            if row["modelID"] not in self.tables["model"] or not row["name"]["en"]:
                continue
            out.append({"id": row["ID"], "name": tables.clean(row["name"]["en"]),
                        "title": tables.clean(row["tribalName"]["en"]),
                        "unique": FEATURE_UNIQUE in row["feature"], "tier": row["jobRank"],
                        "color": row["colorID"], "treasure": max(0, row["makaiJingiID"]), "monster": self._is_monster(row)})
        return out

    def evilities(self):
        return [{"id": r["ID"], "name": tables.clean(r["name"]["en"]), "cost": r["cost"],
                 "unique": bool(r["isUnique"]), "help": tables.describe_evility(r)}
                for r in self.tables["evility"].values()
                if r["ID"] and r["name"]["en"] and not r["isEnemyOnly"]]

    def acts(self):
        """Skills that some character learns, with who learns them."""
        users = {}
        for row in self.tables["character"].values():
            if row["ID"] in CHARACTER_IDS:
                continue
            for entry in row["act"] + row["actAdd"]:
                names = users.setdefault(entry["ID"], [])
                name = tables.clean(row["name"]["en"])
                if name and name not in names:
                    names.append(name)
        return [{"id": r["ID"], "name": tables.clean(r["name"]["en"]),
                 "help": tables.clean(r["help"]["en"]), "users": users[r["ID"]]}
                for r in self.tables["act"].values() if r["ID"] in users and r["name"]["en"]]

    def _base(self, base):
        row = self.tables["character"].get(base)
        if not row or base in CHARACTER_IDS or row["classID"] not in self.tables["characlass"] \
                or row["modelID"] not in self.tables["model"]:
            raise CreatorError("The base character is not in the game's tables. It may come from a "
                               "mod that is switched off.")
        return row

    def template(self, base):
        """A spec that makes an exact copy of the base character."""
        row = self._base(base)
        help_row = self.tables["charahelp"].get(row["helpID"])
        spec = {"base": base, "name": tables.clean(row["name"]["en"]),
                "title": tables.clean(row["tribalName"]["en"]),
                "description": [tables.clean(d["en"]) for d in help_row["description"][:3]] if help_row else [],
                "color": row["colorID"], "uniqueEvility": row["uniqueEvilityID"],
                "evility": _learn(row["evility"]), "act": _learn(row["act"]),
                "cost": 100, "level": 1,
                **copy.deepcopy(BLANK)}
        spec["description"] += [""] * (3 - len(spec["description"]))
        if not spec["evility"]:
            # Generic classes keep their evilities in the class row instead.
            klass = self.tables["characlass"][row["classID"]]
            spec["evility"] = [{"ID": e["ID"], "learnLv": lv}
                               for e, lv in zip(_learn(klass["evility"]), (1, 15, 30, 50, 75))]
        for key in list(NUMBERS) + list(LISTS):
            spec[key] = copy.copy(row[key])
        return {"spec": spec, "colors": self.color_count(row)}

    def _is_monster(self, row):
        """True for monsters, False for humanoids, None for things like treasure chests."""
        info = self.tables["modelinfo"].get(row["modelID"])
        return info["modelType"] == 0 if info else None

    def _body(self, base, look):
        """The character row whose model is the body."""
        return self._base(base if look["body"] == "own" else look["body"])

    def color_count(self, row):
        return max(self._colors(row), row["colorID"] + 1)

    def _colors(self, row):
        return max((sum(1 for f in t["fileName"] if f) for t in
                    self.tables["model"][row["modelID"]]["textureInfo"]), default=0)

    # ---- checking and building

    def check(self, spec):
        """Return a clean copy of spec, or raise CreatorError naming every problem."""
        if not isinstance(spec, dict):
            raise CreatorError("The character could not be read.")
        problems = []

        def number(value, label, low, high):
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                problems.append("%s must be a whole number from %d to %d." % (label, low, high))
                return low
            return value

        def text(value, label, limit, needed):
            value = re.sub(r"\s+", " ", value).strip() if isinstance(value, str) else ""
            if needed and not value:
                problems.append("%s is empty." % label)
            if len(value) > limit:
                problems.append("%s is longer than %d characters." % (label, limit))
            if re.search(r"[<>\x00-\x1f\ud800-\udfff]", value):
                problems.append("%s has characters the game treats specially (< or >)." % label)
            return value

        base = self._base(spec.get("base") if type(spec.get("base")) is int else None)
        original = self.template(base["ID"])["spec"]
        out = {"base": base["ID"], "name": text(spec.get("name"), "Name", 32, True),
               "title": text(spec.get("title"), "Title", 32, True)}
        lines = spec.get("description")
        lines = lines if isinstance(lines, list) else []
        out["description"] = [text(line, "Description line %d" % (i + 1), 60, False)
                              for i, line in enumerate((lines + ["", "", ""])[:3])]
        out["look"] = self._check_look(spec.get("look"), problems, number)
        out["color"] = number(spec.get("color"), "Color", 0,
                              self.color_count(self._body(base["ID"], out["look"])) - 1)
        out["treasure"] = spec.get("treasure", "own")
        if out["treasure"] != "own" and (type(out["treasure"]) is not int or
                                         out["treasure"] and out["treasure"] not in self._treasures()):
            problems.append("Choose the Infernal Treasure from the list.")
        out["voice"] = spec.get("voice", "own")
        if out["voice"] != "own" and (type(out["voice"]) is not int or out["voice"] and out["voice"] not in self._voices()):
            problems.append("The chosen voice is not in the game's tables.")
        out["cost"] = number(spec.get("cost"), "Mana cost", 0, 99999999)
        level = spec.get("level")
        out["level"] = "max" if level == "max" else number(level, "Starting level", 1, 10000)
        # A value the base already has is always allowed, even outside our limits.
        for key, (label, low, high) in NUMBERS.items():
            keep = original[key]
            out[key] = number(spec.get(key), label, min(low, keep), max(high, keep))
        for key, (label, names, low, high) in LISTS.items():
            values = spec.get(key)
            if not isinstance(values, list) or len(values) != len(names):
                problems.append("%s values are missing." % label)
                continue
            out[key] = [number(v, "%s %s" % (label, n), min(low, o), max(high, o))
                        for v, n, o in zip(values, names, original[key])]

        def learn(key, table, label, limit):
            rows = spec.get(key)
            rows = rows if isinstance(rows, list) else []
            result, seen = [], set()
            if len(rows) > limit:
                problems.append("There can be at most %d %s." % (limit, label))
            for row in rows[:limit]:
                ident = row.get("ID") if isinstance(row, dict) else None
                if type(ident) is not int or ident not in self.tables[table]:
                    problems.append("One of the %s is not in the game's tables." % label)
                    continue
                name = tables.clean(self.tables[table][ident]["name"]["en"]) or str(ident)
                if ident in seen:
                    problems.append("%s is listed twice." % name)
                seen.add(ident)
                result.append({"ID": ident, "learnLv": number(row.get("learnLv"), "Level for " + name, 0, 9999)})
            return sorted(result, key=lambda r: r["learnLv"])

        out["evility"] = learn("evility", "evility", "evilities", MAX_EVILITIES)
        out["act"] = learn("act", "act", "skills", MAX_ACTS)
        out["uniqueEvility"] = spec.get("uniqueEvility")
        if type(out["uniqueEvility"]) is not int or out["uniqueEvility"] not in self.tables["evility"]:
            problems.append("Choose a main evility.")
        elif out["uniqueEvility"] in [e["ID"] for e in out["evility"]]:
            problems.append("The main evility is also in the evility list.")
        for key in ("portrait", "cutin"):
            out[key] = spec.get(key) is True
        if (out["portrait"] or out["cutin"]) and not _look(out["look"]) and out["color"] >= MAX_PORTRAIT_COLORS:
            problems.append("Own pictures only work with the first %d colors. Pick one of those, or change "
                            "any color of the model." % MAX_PORTRAIT_COLORS)
        if problems:
            raise CreatorError("\n".join(problems))
        return out

    def _check_look(self, look, problems, number):
        look = look if isinstance(look, dict) else {}
        out = {"body": look.get("body", "own"), "hair": look.get("hair", "own"), "face": look.get("face", "own"),
               "size": number(look.get("size", 100), "Size", 25, 400), "colors": {},
               "hidden": {}, "added": [], "paint": [], "bare": look.get("bare") is True}
        for part in looks.PARTS:
            value = out[part]
            if value == "own":
                continue
            try:
                self._base(value if type(value) is int else None)
            except CreatorError:
                problems.append("The character chosen for the %s is not in the game's tables." % part)
                out[part] = "own"
            if part == "body" and out[part] != "own" and self._is_monster(self._base(value)) is None:
                problems.append("That character's model cannot be used as a body.")
                out[part] = "own"
        try:
            for part, names in look.get("hidden", {}).items():
                if part not in looks.PARTS:
                    raise ValueError
                if names:
                    out["hidden"][part] = _bits(names)
            out["added"] = self._check_added(look.get("added", []), problems, number)
            out["bare"] = out["bare"] and bool(out["added"])  # nobody can be invisible
            paint = look.get("paint", [])
            if not isinstance(paint, list) or len(paint) > 40 or not all(isinstance(n, str) for n in paint):
                raise ValueError
            out["paint"] = sorted(set(paint))
        except (AttributeError, TypeError, ValueError):
            problems.append("The pieces of this look could not be read.")
        parts = looks.PARTS + tuple("add%d" % item["id"] for item in out["added"])
        colors = look.get("colors", {})
        for part, changes in colors.items() if isinstance(colors, dict) else ():
            try:
                changes = {looks.hex_color(looks.parse_color(old)): looks.hex_color(looks.parse_color(new))
                           for old, new in changes.items()}
                if part not in parts or len(changes) > looks.MAX_GROUPS:
                    raise ValueError
            except (AttributeError, ValueError):
                problems.append("One of the colors could not be read.")
                continue
            changes = {old: new for old, new in changes.items() if old != new}
            if changes:
                out["colors"][part] = changes
        return out

    def _check_added(self, added, problems, number):
        """Pieces from other characters: {id, from, pieces, place and turn and size around their middle, joint}.

        place is in hundredths of the game's unit, turn in degrees and size in percent, all as x, y, z.
        """
        if not isinstance(added, list) or len(added) > looks.MAX_ADDED:
            raise ValueError
        out = []
        for item in added:
            made = {"id": item["id"] if type(item.get("id")) is int else 0, "from": item.get("from"),
                    "pieces": _bits(item.get("pieces")), "joint": item.get("joint", "")}
            if not 0 < made["id"] < 1000 or any(made["id"] == other["id"] for other in out) or not made["pieces"] \
                    or made["joint"] not in ("",) + JOINTS:
                raise ValueError
            for key, title, blank, low, high in (("place", "Position", 0, -1000, 1000), ("turn", "Turn", 0, -180, 180),
                                                 ("size", "Size", 100, 5, 1000)):
                values = item.get(key, [blank] * 3)
                if not isinstance(values, list) or len(values) != 3:
                    raise ValueError
                made[key] = [number(v, "%s of an added piece" % title, low, high) for v in values]
            ident = _import_id(made["from"])
            if ident:
                made["set"] = number(item.get("set", 0), "Colors of an imported model", 0, imports.MAX_SETS)
                if ident not in self.library.ids():
                    problems.append("An imported model of this character was removed. Import it again and add it anew.")
                    continue
                out.append(made)
                continue
            try:
                self._base(made["from"] if type(made["from"]) is int else None)
            except CreatorError:
                problems.append("A character that pieces were taken from is not in the game's tables.")
                continue
            out.append(made)
        return out

    # ---- looks

    def _source(self, character, variant):
        """The model of a character, from a small cache."""
        row = self._base(character)
        key = (row["modelID"], variant)
        with self.lock:
            if key not in self.sources:
                try:
                    self.sources[key] = looks.Source(self.assets, self.tables["model"][row["modelID"]], variant)
                except AssetError as error:
                    raise CreatorError("The model of %s cannot be used: %s." % (
                        tables.clean(row["name"]["en"]) or character, str(error).rstrip("."))) from None
                while len(self.sources) > 12:
                    self.sources.popitem(last=False)
            self.sources.move_to_end(key)
            return self.sources[key]

    # ---- imported models

    def _import(self, ident, number):
        key = ("import", ident, number)
        with self.lock:
            if key not in self.sources:
                self.sources[key] = self.library.source(ident, number)
                while len(self.sources) > 12:
                    self.sources.popitem(last=False)
            self.sources.move_to_end(key)
            return self.sources[key]

    def _forget(self, ident):
        for key in [k for k in self.sources if k[:2] == ("import", ident)]:
            del self.sources[key]

    def imports(self):
        return {"imports": self.library.list(), "fingers": imports.FINGERS}

    def import_read(self, files, model=None):
        """Read uploaded files. The page turns the pictures into textures, then calls import_save."""
        if not isinstance(files, list) or not files:
            raise CreatorError("Choose a model first.")
        try:
            given = [(f["name"][:300], base64.b64decode(f["data"], validate=True)) for f in files[:2000]]
        except (TypeError, ValueError, KeyError):
            raise CreatorError("The files could not be read.") from None
        found = importer.unpack_files(given)
        names = importer.model_names(found)
        if not names:
            raise CreatorError("There is no .dae, .glb or .gltf model in these files.")
        if model not in names:
            if len(names) > 1:
                return {"choose": names[:200]}
            model = names[0]
        made = importer.read(found, model)
        parts = imports.slots(made)
        with self.lock:
            self.pending = {"key": secrets.token_hex(8), "made": made, "slots": parts}
        encode = lambda some: {name: base64.b64encode(data).decode("ascii") for name, data in some.items()}
        return {"key": self.pending["key"], "name": posixpath.splitext(posixpath.basename(model))[0][:60],
                "slots": [{k: v for k, v in s.items() if k != "triangles"} for s in parts], "pictures": encode(made["pictures"]),
                "sets": [{"name": s["name"], "pictures": encode(s["pictures"])} for s in made["sets"]]}

    @staticmethod
    def _import_name(name):
        name = " ".join(name.split())[:60] if isinstance(name, str) else ""
        if not name or any(ord(c) < 32 for c in name):
            raise CreatorError("Give the imported model a name.")
        return name

    def import_save(self, key, name, sets):
        with self.lock:
            pending = self.pending
            if not pending or pending["key"] != key:
                raise CreatorError("Choose the model again.")
            name, made = self._import_name(name), []
            try:
                for one in sets[:imports.MAX_SETS]:
                    textures = [(t["width"], t["height"], t["mips"], base64.b64decode(t["data"], validate=True), t["clear"] is True)
                                for t in one["textures"]]
                    if len(textures) != len(pending["slots"]) or not all(
                            type(v) is int and v in imports.SIDES for t in textures for v in t[:2]) or not all(
                            type(t[2]) is int and 1 <= t[2] <= 14 for t in textures):
                        raise ValueError
                    made.append((str(one["name"])[:40], textures))
                if not made:
                    raise ValueError
            except (TypeError, ValueError, KeyError):
                raise CreatorError("The pictures of this model could not be read.") from None
            ident = self.library.add(name, pending["made"], pending["slots"], made)
            self.pending = None
            return {"id": ident}

    def import_change(self, ident, name, joints, facing):
        with self.lock:
            self.library.change(ident if type(ident) is int else 0, self._import_name(name), joints, facing)
            self._forget(ident)
        return {}

    def import_remove(self, ident):
        with self.lock:
            ident = ident if type(ident) is int else 0
            users = [e["spec"]["name"] for e in self.manifest().values()
                     if any(_import_id(item["from"]) == ident for item in e["spec"]["look"]["added"])]
            if users:
                raise CreatorError("This model is still used by %s." % ", ".join(users))
            self.library.remove(ident)
            self._forget(ident)
        return {}

    def look(self, base, color, look):
        """Combine a model. Raises CreatorError if that cannot be done."""
        hair, face = look["hair"], look["face"]
        own = self._body(base, look)["ID"]
        body = self._source(own, color)
        part = lambda item: self._import(_import_id(item["from"]), item["set"]) if _import_id(item["from"]) else other(item["from"])
        other = lambda who: body if who == own else self._source(who, self._base(who)["colorID"])
        try:
            return looks.Look(body, body if hair == "own" else other(hair),
                              body if face == "own" else other(face),
                              {looks.PARTS.index(part): set(names) for part, names in look["hidden"].items()},
                              [(item, part(item)) for item in look["added"]], look["bare"])
        except AssetError as error:
            raise CreatorError(str(error)) from None

    def _moves(self, body):
        """The moves of a body, and why there are none."""
        try:
            found = motion.moves(self.assets, self.tables["model"][body["modelID"]],
                                 self.tables["modelsequence"].get(body["modelID"]))
            return found, "" if found else "No animations were found for this body."
        except AssetError as error:
            return [], "The animations of this body cannot be shown: %s." % str(error).rstrip(".")

    def _scenes(self, body, skill):
        """(model rows of the scenes of a skill for this body, whether they were only guessed, script)."""
        row = self.tables["act"].get(skill)
        if not row:
            return [], False, None
        if self.scenes is None:
            self.scenes = [m for m in self.tables["model"].values() if m["enumName"].startswith("MODEL_ANIME_ACT")]
        info = self.tables["modelinfo"].get(body["modelID"])
        for script in row["scripts"]:
            try:
                rows, guessed = motion.read_scenes(self.assets, script, self.scenes)
            except AssetError:
                continue
            rows = [r for r in motion.fitting(rows, info["modelType"] if info else 0)
                    if self.assets.has(r["animeFileName"])]
            if rows:
                return rows, guessed, script
        return [], False, None

    def skills(self, spec, wanted):
        """For the list of moves: the skills with their scenes. Those without one have no id."""
        base, look, _, _ = self._shown(spec)
        body, out = self._body(base, look), []
        for skill in dict.fromkeys(s for s in wanted[:200] if type(s) is int) if isinstance(wanted, list) else ():
            if skill not in self.tables["act"]:
                continue
            name = tables.clean(self.tables["act"][skill]["name"]["en"]) or "Skill %d" % skill
            rows, guessed, _ = self._scenes(body, skill)
            for part in range(max(1, len(rows))):
                out.append({"id": "%d.%d" % (skill, part) if rows else None, "guessed": guessed,
                            "name": name + (" (part %d)" % (part + 1) if len(rows) > 1 else "")})
        return out

    def _scene(self, body, ident):
        """(model row, script, part) of a skill scene. ident: "skill.part"."""
        found = part = script = None
        if isinstance(ident, str) and re.fullmatch(r"\d{1,9}\.\d{1,3}", ident):
            skill, part = map(int, ident.split("."))
            found, _, script = self._scenes(body, skill)
        if not found or part >= len(found):
            raise CreatorError("This skill has no scene of its own.")
        return found[part], script, part

    def _stage(self, spec, ident, targets=1, enemy=None):
        """(model row of a scene, what its script does during it or None)."""
        klass = self.tables["characlass"].get(enemy["voiceID"]) if enemy else None
        base, look, _, _ = self._shown(spec)
        row, script, part = self._scene(self._body(base, look), ident)
        try:
            for data in motion.scripts(self.assets, script):
                found = stage.read(data, self.scenes, row, part, targets, klass["enumName"] if klass else None)
                if found:
                    return row, found
        except AssetError:
            pass
        return row, None

    def effects(self, spec, ident):
        """The effects and props of a skill scene."""
        row, acts = self._stage(spec, ident)
        try:
            return effects.read(self.assets, row["modelFileName"], row["animeFileName"], nodes=acts.nodes if acts else ())
        except AssetError as error:
            raise CreatorError("The effects cannot be shown: %s." % str(error).rstrip(".")) from None

    def scenery(self, spec, ident):
        """The ground and the sky of a skill scene, as far as the script and the files tell."""
        acts = self._stage(spec, ident)[1]
        out = {"known": acts is not None, "things": [], "models": [], "missing": []}
        named = {row["enumName"]: row for row in self.tables["model"].values()} if acts else {}
        for thing, steps in acts.things.items() if acts else ():
            row, light, filters = None, None, []
            if thing.kind == "model":
                row = named.get(thing.source) or self.tables["model"].get(thing.source)
            label = thing.source.replace("\\", "/").rsplit("/", 1)[-1] if thing.kind == "map" else \
                "the sky" if "SPHERE" in (row["enumName"] if row else str(thing.source)) else "a model"
            try:
                if thing.kind == "map":
                    made, lost, light, filters = scenery.read_map(self.assets, thing.source)
                    if lost:
                        out["missing"].append("%d piece%s of %s" % (lost, "s" if lost > 1 else "", label))
                elif row:
                    made = [(scenery.read_model(self.assets, row, thing.texture), [None])]
                else:
                    raise AssetError("unknown model")
            except AssetError:
                out["missing"].append(label)
                continue
            first = len(out["models"])
            out["models"] += [model for model, _ in made]
            out["things"].append({"steps": steps, "pieces": [[first + n, spots] for n, (_, spots) in enumerate(made)],
                                  "light": light, "filters": filters})
        out["missing"] = list(dict.fromkeys(out["missing"]))
        return out

    def screen(self, spec, ident):
        """Fades, blur and color filters of the screen and what the script does to the camera of the scene."""
        acts = self._stage(spec, ident)[1]
        return {"known": acts is not None, "fades": acts.fades if acts else [], "camera": acts.camera if acts else [],
                "shakes": acts.shakes if acts else [], "blurs": acts.blurs if acts else []}

    def _targets(self, spec, ident):
        """The places for enemies in a scene."""
        row = self._stage(spec, ident)[0]
        try:
            return effects.read_targets(self.assets, row["modelFileName"], row["animeFileName"])
        except AssetError as error:
            raise CreatorError("The enemies cannot be shown: %s." % str(error).rstrip(".")) from None

    def enemies(self, spec, ident, enemy, many):
        """Where the enemies of a skill scene are, and what the script does to them."""
        out, row = self._targets(spec, ident), self._base(enemy if type(enemy) is int else None)
        if not many:
            out["targets"] = out["targets"][:1]
        acts = self._stage(spec, ident, max(1, len(out["targets"])), row)[1]
        skill = self.tables["act"].get(int(ident.partition(".")[0]), {})
        out["damage"] = {"element": skill.get("element", -2), "kind": skill.get("kind", 0),
                         "numbers": [acts.numbers.get(n + 1, []) if acts else [] for n in range(len(out["targets"]))]}
        out["steps"] = [acts.enemies.get(n + 1, []) if acts else [] for n in range(len(out["targets"]))]
        return out

    def enemy(self, ident):
        """The model of an enemy with its two moves."""
        row = self._base(ident if type(ident) is int else None)
        spec = {"base": row["ID"], "color": row["colorID"], "look": BLANK["look"]}
        out = {"model": self.preview(spec), "scale": self.tables["model"][row["modelID"]]["scale"] / 100}
        for name, move in (("stand", STAND), ("damage", DAMAGE)):
            try:
                out[name] = self.move(spec, move)
            except CreatorError:
                out[name] = None
        return out

    def _voices(self):
        """{voice: {kind of line: [lines]}}"""
        if self.voices is None:
            lists, out = self._sound_tables(), {}
            kinds = {n: row["enumName"].replace("VOICE_TYPE_", "") for n, row in lists["voicetype"].items()}
            for ident, row in lists["voice"].items():
                own = out.setdefault(row["voiceId"], {})
                for kind in row["types"]:
                    own.setdefault(kinds.get(kind), []).append(ident)
            self.voices = out
        return self.voices

    def voice_list(self):
        """Every voice that has lines, with the characters who use it."""
        users, voices, first = {}, self._voices(), {}
        for row in self.tables["character"].values():
            name = tables.clean(row["name"]["en"])
            if row["ID"] not in CHARACTER_IDS and name:
                names = users.setdefault(row["voiceID"], [])
                first.setdefault(row["voiceID"], row)
                if name not in names:
                    names.append(name)
        return [{"id": 0, "name": "No voice", "title": "", "base": 0, "users": []}] + [
            {"id": n, "name": users[n][0], "title": tables.clean(first[n]["tribalName"]["en"]), "base": first[n]["ID"],
             "users": users[n][1:6]} for n in voices if n and n in users]

    def voice(self, base, ident):
        """Lines to try a voice with. ident: a voice or "own"."""
        ident = self._base(base if type(base) is int else None)["voiceID"] if ident == "own" else ident
        known = self._voices().get(ident, {}) if type(ident) is int else {}
        out = []
        for label, kinds in VOICE_LINES:
            ids = [n for kind in kinds for n in known.get(kind, ())]
            ids = [n for n in dict.fromkeys(ids) if any(self._sound_file("voice", n, lang)[0] for lang in sound.VOICES)][:20]
            if ids:
                out.append({"name": label, "ids": ids})
        return {"id": ident, "lines": out}

    def _treasures(self):
        """{ID: row}, without the names of the weapons if those cannot be read."""
        with self.lock:
            if self.treasures is None:
                found = {}
                for name in tables.TREASURE_READERS:
                    try:
                        found[name] = tables.parse(name, (self.folder / TABLE_DIR / (name + ".dat")).read_bytes())
                    except (FileNotFoundError, tables.TableError):
                        found[name] = {}
                for row in found["makaijingi"].values():
                    row["name"] = tables.clean(found["item"][row["item"]]["name"]["en"]) if row["item"] in found["item"] else ""
                self.treasures = found["makaijingi"]
            return self.treasures

    def treasure_list(self):
        """The Infernal Treasures with who has them."""
        users = {}
        for row in self.tables["character"].values():
            name = tables.clean(row["name"]["en"])
            if row["ID"] not in CHARACTER_IDS and name and name not in users.setdefault(row["makaiJingiID"], []):
                users[row["makaiJingiID"]].append(name)
        acts = {act["id"]: act["name"] for act in self.acts()}
        return [{"id": n, "name": row["name"] or "Treasure %d" % n, "effect": tables.clean(row["effect"]["en"]),
                 "charge": tables.clean(row["charge"]["en"]), "users": users.get(n, [])[:6],
                 "skill": acts.get(row["act"], "")}
                for n, row in self._treasures().items() if n > 0]

    def _sound_tables(self):
        with self.lock:
            if self.sounds is None:
                try:
                    self.sounds = {name: tables.parse(name, (self.folder / TABLE_DIR / (name + ".dat")).read_bytes())
                                   for name in tables.SOUND_READERS}
                except (FileNotFoundError, tables.TableError):
                    raise CreatorError("The game's lists of sounds could not be read.") from None
            return self.sounds

    def heard(self, spec, ident, enemy=None, many=False):
        """The sounds of a skill scene with their frames. enemy: the character that is hit, or None."""
        foe, count = self._base(enemy) if type(enemy) is int else None, 1
        if foe and many:
            count = max(1, len(self._targets(spec, ident)["targets"]))
        acts = self._stage(spec, ident, count, foe)[1]
        if not acts:
            return {"known": False, "sounds": [], "missing": 0}
        lists, voice = self._sound_tables(), spec.get("voice", "own")
        if voice == "own":
            voice = self._base(spec.get("base"))["voiceID"]
        out, missing = [], 0
        for event in acts.sounds:
            kind, ids = event["kind"], event["ids"]
            if kind == "enemy" and not foe:
                continue
            if kind in ("type", "enemy"):
                known = self._voices().get(foe["voiceID"] if kind == "enemy" else voice)
                if not known:  # a character without a voice
                    continue
                kind, ids = "voice", known.get(ids[0].replace("VOICE_TYPE_", ""), [])[:20]
            ids = [n for n in ids if any(self._sound_file(kind, n, lang)[0] for lang in sound.VOICES)]
            missing += not ids
            if ids:
                out.append({**event, "kind": kind, "ids": ids})
        return {"known": True, "sounds": out, "missing": missing}

    def _sound_file(self, kind, ident, lang):
        """(path or None, volume) of a sound effect or a line of a character."""
        row = self._sound_tables()[kind].get(ident)
        if kind == "se":
            path = row["folderName"] + row["fileName"] if row else ""
        else:
            path = "data/voice/%s/%08d.nlsd" % (lang, ident)
        if not path or not self.assets.has(path):
            return None, 1
        volume = row["volume" if lang == "jp" or kind == "se" else "volumeEn"] if row else 100
        return path, min(max(volume, 0), 400) / 100

    def sound(self, kind, ident, lang):
        """(volume, file) of one sound: Ogg Vorbis or WAV, as the game has it."""
        if kind not in ("se", "voice") or lang not in sound.VOICES:
            raise CreatorError("There is no such sound.")
        path, volume = self._sound_file(kind, ident, lang)
        if not path:  # some lines exist in one language only
            path, volume = self._sound_file(kind, ident, next(v for v in sound.VOICES if v != lang))
        if not path:
            raise CreatorError("This sound was not found in the game files.")
        try:
            return sound.read(self.assets.read(path), volume)
        except AssetError as error:
            raise CreatorError("This sound cannot be played: %s." % str(error).rstrip(".")) from None

    def move(self, spec, ident):
        """The keys of one move for the body of a spec."""
        base, look, color, _ = self._shown(spec)
        body = self._body(base, look)
        scene = isinstance(ident, str)
        if scene:
            row = self._scene(body, ident)[0]
            move = {"name": tables.clean(self.tables["act"][int(ident.partition(".")[0])]["name"]["en"]), "first": 0,
                    "file": row["animeFileName"]}
        else:
            move = next((m for m in self._moves(body)[0] if m["id"] == ident), None)
        if not move:
            raise CreatorError("This body does not have that move.")
        model = self._source(body["ID"], color).model
        try:
            data = motion.read_move(unpack(self.assets.read(move["file"]))[1], motion.paths(model.nodes),
                                    [n.decode("utf-8", "replace") for n in model.shaped_names()])
        except AssetError as error:
            raise CreatorError("The move %s cannot be shown: %s." % (move["name"], str(error).rstrip("."))) from None
        # Some scenes only have effects: the character plays a normal move before them.
        alone = scene and not any(model.nodes[node][2] >= 0 for node, _, _ in data["tracks"])
        return {**data, "scene": scene, "alone": alone, "first": move["first"] if move["first"] < data["frames"] else 0}

    def preview(self, spec):
        """The model for the page, from the parts of a spec that decide its shape."""
        base, look, color, colors = self._shown(spec)
        moves, note = self._moves(self._body(base, look))
        moves = [{key: m[key] for key in ("id", "name", "used")} for m in moves]
        # The page moves added pieces itself, so that it can do so at once.
        look["added"] = [{**item, "place": [0] * 3, "turn": [0] * 3, "size": [100] * 3} for item in look["added"]]
        return {**self.look(base, color, look).preview(), "colors": colors, "moves": moves, "movesNote": note}

    def _numbered(self, shape, look):
        """The colors of a look as {part number: {group number: new color}}."""
        colors = {}
        for index, part in shape.names.items():
            names = [looks.hex_color(c) for c in shape.sources[index].groups[index]]
            for old, new in look["colors"].get(part, {}).items():
                if old not in names:
                    raise CreatorError("The %s no longer has the color %s. Open Look and save again."
                                       % (part if index < len(looks.PARTS) else "added piece", old))
                colors.setdefault(index, {})[names.index(old)] = looks.parse_color(new)
        return colors

    def texture(self, spec, name):
        """A texture of the model with its new colors, to be painted on."""
        base, look, color, _ = self._shown(spec)
        shape = self.look(base, color, look)
        if name not in shape.textures:
            raise CreatorError("This model does not have that texture.")
        made, data = shape.recolored(name, self._numbered(shape, look))
        return self._painting(made, data)

    @staticmethod
    def _painting(made, data):
        return {"width": made.width, "height": made.height, "mips": made.mips, "data": base64.b64encode(data).decode("ascii")}

    def _paint_file(self, ident, name):
        return "data/model/character/d7cc_%d/%s" % (ident, name)

    def paints(self, ident):
        """The painted textures of a saved character."""
        entry, out = self.manifest().get(ident), {}
        if not entry:
            raise CreatorError("That character no longer exists.")
        for name in entry["spec"]["look"]["paint"]:
            if "files/" + self._paint_file(ident, name) not in entry["files"]:
                continue
            try:
                made = texture.Texture((self.mod / "files" / self._paint_file(ident, name)).read_bytes())
            except (OSError, AssetError):
                continue  # the page says so
            out[name] = self._painting(made, made.data)
        return out

    def _painted(self, name, made, ident, given):
        """The file of a painted texture. None: it stays as it is."""
        if given is None:
            path = self.mod / "files" / self._paint_file(ident, name)
            try:
                old = texture.Texture(path.read_bytes())
            except (OSError, AssetError):
                raise CreatorError("The painted texture %s is missing. Load it again." % name) from None
            if (old.width, old.height, old.mips) != (made.width, made.height, made.mips):
                raise CreatorError("The painted texture %s no longer fits the model. Load it again." % name)
            return None
        try:
            data = base64.b64decode(given, validate=True)
        except (TypeError, ValueError):
            data = b""
        if len(data) != len(made.data):
            raise CreatorError("The painted texture %s could not be read. Load it again." % name)
        return texture.write_bc1(made, data)

    def _shown(self, spec):
        """(base, look, color, number of colors) of a spec that may not be finished yet."""
        problems = []

        def number(value, label, low, high):
            return value if type(value) is int and low <= value <= high else low
        spec = spec if isinstance(spec, dict) else {}
        base = spec.get("base") if type(spec.get("base")) is int else None
        look = self._check_look(spec.get("look"), problems, number)
        if problems:
            raise CreatorError("\n".join(problems))
        colors = self.color_count(self._body(base, look))
        color = number(spec.get("color"), "", 0, colors - 1)
        return base, look, color, colors

    def _build_look(self, spec, ident, paints=None):
        """(rows, files) of a character with a model of its own."""
        look, number = spec["look"], _model_id(ident)
        base = self._body(spec["base"], look)
        shape = self.look(spec["base"], spec["color"], look)
        colors, paints = self._numbered(shape, look), paints if isinstance(paints, dict) else {}
        if not all(name in shape.textures for name in look["paint"]):
            raise CreatorError("A painted texture does not belong to this model any more. Open Look and save again.")
        folder = "data/model/character/d7cc_%d/" % ident
        row = copy.deepcopy(self.tables["model"][base["modelID"]])
        order = [t["fileName"][0].lower() for t in row["textureInfo"]]
        names = sorted(shape.textures, key=lambda n: order.index(n.lower()) if n.lower() in order else len(order))
        files = {}
        for n in names:
            files[folder + n] = self._painted(n, shape.recolored(n, {})[0], ident, paints.get(n)) if n in look["paint"] \
                else texture.write_bc1(*shape.recolored(n, colors))
        if shape.changed:
            row["modelFileName"] = folder + "RIG_d7cc_%d.nmbm" % ident
            files[row["modelFileName"]] = b"\1\0\0\0\xff\xff\xff\xff\x0c\0\0\0" + pack(shape.write(), 9)
        tag = "MODEL_CHARA_D7CC_%d" % ident
        row.update(id=number, enumName=tag, comment=tag, scale=round(row["scale"] * look["size"] / 100))
        row["textureInfo"] = [{"folderName": folder, "part": 0, "base": 0, "fileName": [n] + [""] * 23}
                              for n in names]
        rows = {"model/%d_%s.json" % (number, tag): row}
        for table in ("modelinfo", "modelsequence"):
            old = self.tables[table].get(base["modelID"])
            if old:
                rows["%s/%d_%s.json" % (table, number, tag)] = new = copy.deepcopy(old)
                new["id"] = number
                if table == "modelinfo" and look["face"] != "own":
                    # Eyebrow settings go with the face.
                    donor = self.tables[table].get(self.tables["character"][look["face"]]["modelID"])
                    if donor:
                        new["material"] = copy.deepcopy(donor["material"])
        return rows, files

    # ---- pictures

    def _texture_file(self, ident, kind):
        return "data/texture/d7cc_%d_%s" % (ident, kind)

    def image(self, ident, kind):
        """A saved picture as RGBA, for the page."""
        if ident not in self.manifest() or kind not in ("portrait", "cutin"):
            raise CreatorError("There is no such picture.")
        try:
            data = (self.mod / "files" / (self._texture_file(ident, kind) + ".nltx")).read_bytes()
        except FileNotFoundError:
            raise CreatorError("The saved picture is missing. Choose it again.") from None
        wide, high = IMAGES[kind]
        return texture.read_pixels(data, 1 if kind == "portrait" else 0, wide, high)

    def _pictures(self, spec, ident, images):
        """{path: bytes} for new pictures. Checks that the ones to keep exist."""
        files, images = {}, images if isinstance(images, dict) else {}
        for key, kinds in (("portrait", ("portrait", "small")), ("cutin", ("cutin",))):
            if not spec[key]:
                continue
            given = [images.get(k) for k in kinds]
            if not any(given):
                paths = [self._texture_file(ident, k) + ".nltx" for k in kinds]
                if not all((self.mod / "files" / p).is_file() for p in paths):
                    raise CreatorError("Choose a picture for the %s, or switch it off."
                                       % ("portrait" if key == "portrait" else "cut-in"))
                files.update({p: None for p in paths})
                continue
            for kind, data in zip(kinds, given):
                wide, high = IMAGES[kind]
                try:
                    data = base64.b64decode(data, validate=True)
                    if len(data) != wide * high * 4:
                        raise ValueError
                except (TypeError, ValueError):
                    raise CreatorError("The picture could not be read. Choose it again.") from None
                if kind == "cutin":
                    made = texture.write_pixels(wide, high, texture.swap_red_blue(data))
                else:
                    # One copy per color, at the places the game expects them.
                    step, edge, size = (340, 1, (2048, 512)) if kind == "portrait" else (85, 7, (512, 128))
                    made = texture.write_cells(size, texture.swap_red_blue(data), wide,
                                               [edge + step * n for n in range(MAX_PORTRAIT_COLORS)], edge)
                files[self._texture_file(ident, kind) + ".nltx"] = made
        return files

    def _texture_rows(self, spec, ident, wish):
        first = _slots(wish)[1]
        out = {}

        def add(number, kind, resident, size):
            name = self._texture_file(ident, kind)
            tag = "TEX_ID_D7CC_%d_%s" % (ident, kind.upper()) + ("_%d" % number if kind == "cutin" else "")
            out["texture/%d_%s.json" % (number, tag)] = {
                "id": number, "enumName": tag, "comment": tag, "fileName": {lang: name for lang in LANGS},
                "isResident": resident, "width": size[0], "height": size[1],
                "version": 0, "region": 0, "product": 0, "platform": 0}
        if spec["portrait"]:
            add(first, "portrait", 1, (0, 0))
            add(first + 1, "small", 1, (0, 0))
        if spec["cutin"]:
            for n in range(self._picture_colors(spec)):
                add(first + 2 + n, "cutin", 0, IMAGES["cutin"])
        return out

    def _picture_colors(self, spec):
        """How many color variants our own pictures have to serve."""
        if _look(spec["look"]):
            return 1
        return max(min(self._colors(self.tables["character"][spec["base"]]), MAX_PORTRAIT_COLORS), spec["color"] + 1)

    def build(self, spec, ident, wish):
        """Return {path inside databases/: row} for a checked spec."""
        base = self.tables["character"][spec["base"]]
        everywhere = lambda value: {lang: value for lang in LANGS}
        tag = re.sub(r"[^A-Z0-9]+", "_", spec["name"].upper()).strip("_") or "CHARACTER"
        tag = "D7CC_%d_%s" % (ident, tag)

        row = copy.deepcopy(base)
        # The layout every unique character added by Overlord uses.
        row.update(ID=ident, enumName="CHARA_" + tag, name=everywhere(spec["name"]),
                   tribalName=everywhere(spec["title"]), refID=1, classID=ident, helpID=ident,
                   helpIndex=0, jobRank=0, charaRank=0, personal=[0], colorID=spec["color"],
                   uniqueEvilityID=spec["uniqueEvility"],
                   evility=spec["evility"] or [{"ID": 0, "learnLv": 0}],
                   act=spec["act"] or [{"ID": 0, "learnLv": 0}],
                   version=100, region=0, product=0, platform=0)
        if FEATURE_UNIQUE not in row["feature"]:
            row["feature"].append(FEATURE_UNIQUE)
        for key in list(NUMBERS) + list(LISTS):
            row[key] = spec[key]
        if spec["voice"] != "own":
            row["voiceID"] = spec["voice"]
        if spec["treasure"] != "own":
            row["makaiJingiID"] = spec["treasure"]
        talks = {}
        if row["makaiJingiID"] > 0:
            row["talkID"] = _talk_id(ident)
            talks = self._talk_rows(ident)
        if _look(spec["look"]):
            body = self._body(spec["base"], spec["look"])
            row.update({key: body[key] for key in BODY_FIELDS}, modelID=_model_id(ident), colorID=0)
        face, first = _slots(wish)
        if spec["portrait"]:
            row["windowFaceID"] = face
        if spec["cutin"]:
            row["cutInID"] = first + 2

        old = self.tables["characlass"][base["classID"]]
        levels = {e["ID"]: e["learnLv"] for e in old["evility"]}
        klass = {
            "ID": ident, "enumName": "CHARA_CLASS_" + tag, "name": spec["name"], "refId": -1,
            "charaId": ident, "equipId": old["equipId"], "extraColorFlag": old["extraColorFlag"],
            "itemWorldDefaultAIType": old["itemWorldDefaultAIType"],
            "evility": [{"ID": e["ID"], "learnLv": levels.get(e["ID"], lv)}
                        for e, lv in zip(spec["evility"], CLASS_EVILITY_LEVELS)] or [{"ID": 0, "learnLv": 0}],
            "version": 0, "region": 0, "product": 0, "platform": 0}
        helps = {
            "ID": ident, "charaId": ident, "index": 0, "tribalName": everywhere(spec["title"]),
            "description": [everywhere(line) for line in spec["description"]],
            "version": 0, "region": 0, "product": 0, "platform": 0}
        bill = {
            "ID": wish, "enumName": "WISH_" + tag, "name": everywhere("Recruit " + spec["name"]),
            "helpText": everywhere(spec["name"] + " joins your party."), "no": wish, "rank": 1,
            "difficulty": 0, "bonusRank": 20, "cost": spec["cost"], "correction": 30,
            "requiredLevel": 0, "bribeBase": 2100, "bribeCorrection": 10, "isVote": 1, "isUseOnce": 0,
            "conditionOnFlag": [], "conditionOffFlag": [], "setFlagOn": [], "setFlagOff": [],
            "version": 0, "region": 0, "product": 0}
        return {"character/%d_CHARA_%s.json" % (ident, tag): row,
                "characlass/%d_CHARA_CLASS_%s.json" % (ident, tag): klass,
                "charahelp/%d_%s.json" % (ident, tag): helps,
                "wish/%d_WISH_%s.json" % (wish, tag): bill, **talks}

    def _talk_rows(self, ident):
        """What the character says in the base. Each line also releases Hell Mode."""
        text = lambda value: {"text": {lang: value for lang in LANGS}, "talkNo": 0}

        def command(number, words=("", ""), numbers=(), lines=("",)):
            return {"id": number, "condOnFlag": [], "condOffFlag": [], "textArg": list(words),
                    "numArg": (list(numbers) + [0] * 10)[:10], "textLine": [text(line) for line in lines]}
        out = {}
        for n in range(1, TALK_LINES + 1):
            tag = "TALK_BASE_D7CC_%d_%02d" % (ident, n)
            # The same steps as the lines of Overlord's own characters.
            out["talk/%d_%s.json" % (_talk_id(ident) + n, tag)] = {
                "id": _talk_id(ident) + n, "enumName": tag, "condOnFlag": [], "condOffFlag": [],
                "commands": [command(1), command(201, numbers=[3]), command(201, numbers=[4]),
                             command(6, (Path(TALK_SCRIPT).stem, "release"), [ident]),
                             command(2, (tag, ""), [0, 2], ("My Infernal Treasure is ready.", "Hell Mode is all mine to use!")),
                             command(5), command(202, numbers=[3]), command(202, numbers=[4]), command(3)],
                "version": 0, "region": 0, "product": 0, "platform": 0}
        return out

    # ---- writing

    def _ini_text(self):
        try:
            return read_text(self.folder / INI)
        except FileNotFoundError:
            return None

    def _edit(self, relative, text, new):
        """Replace a file we do not own, keeping a dated copy of the old one."""
        if new == text:
            return
        path = self.folder / relative
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for attempt in range(1000):
            suffix = "" if not attempt else "-%d" % attempt
            backup = self.folder / BACKUPS / ("%s.%s%s" % (path.name, stamp, suffix))
            if not backup.exists():
                break
        write_atomic(backup, path.read_bytes())
        write_atomic(path, new.encode("latin-1"))

    def _own_files(self, ident, wish):
        first = _slots(wish)[1]
        rows = [("character", ident), ("characlass", ident), ("charahelp", ident), ("wish", wish)]
        rows += [(table, _model_id(ident)) for table in ("model", "modelinfo", "modelsequence")]
        rows += [("talk", _talk_id(ident) + n) for n in range(1, TALK_LINES + 1)]
        rows += [("texture", first + n) for n in range(TEXTURE_SLOTS)]
        for table, number in rows:
            yield from (self.mod / "databases" / table).glob("%d_*.json" % number)
        yield from (self.mod / "files/data/texture").glob("d7cc_%d_*.nltx" % ident)
        yield from (self.mod / ("files/data/model/character/d7cc_%d" % ident)).glob("*.n*")

    def _ini_edit(self, text, entry):
        """The Overlord settings with every line one of our characters needs."""
        ident, wish, spec = entry["id"], entry["wish"], entry["spec"]
        face, first = _slots(wish)
        text = ini_set(text, "Recruit", wish, "%d,%s" % (ident, spec["level"]), spec["name"])
        count = self._picture_colors(spec)
        if spec["portrait"]:
            text = ini_set(text, "PortraitAtlas", face, "%d,%d,%d,%d" % (PORTRAIT_DONOR, first, first + 1, count),
                           spec["name"])
        else:
            text = ini_remove(text, "PortraitAtlas", face)
        if _look(spec["look"]) or spec["portrait"] or spec["cutin"]:
            return ini_set(text, "PaletteMenu", ident, str(count), spec["name"])
        return ini_remove(text, "PaletteMenu", ident)

    def save(self, spec, ident=None, images=None, paints=None):
        """Create (ident None) or update a character. Returns its entry."""
        with self.lock:
            entries = self.manifest()
            spec = self.check(spec)
            ini = self._ini_text()
            if ini is None:
                raise CreatorError("mkplugins/overlord_edition.ini is missing. New characters are "
                                   "recruited through the Overlord mod, so install it first.")
            if ident is None:
                ident, wish = self._free_ids(entries)
            elif ident in entries:
                wish = entries[ident]["wish"]
            else:
                raise CreatorError("That character no longer exists.")
            rows, files = self.build(spec, ident, wish), self._pictures(spec, ident, images)
            if any(name.startswith("talk/") for name in rows):
                files[TALK_SCRIPT] = TALK_LUA
            rows.update(self._texture_rows(spec, ident, wish))
            if _look(spec["look"]):
                more, extra = self._build_look(spec, ident, paints)
                rows.update(more)
                files.update(extra)
            data = {"databases/" + name: json_bytes(row) for name, row in rows.items()}
            data.update({"files/" + name: content for name, content in files.items()})
            entries[ident] = entry = {"id": ident, "wish": wish, "spec": spec, "files": sorted(data)}
            new_ini = self._ini_edit(ini, entry)
            # The manifest goes first: it is what lets us clean up if a later step fails.
            self._write_manifest(entries)
            keep = {self.mod / name for name in data}
            for name, content in data.items():
                if content is not None:  # None: a picture that stays as it is
                    write_atomic(self.mod / name, content)
            for path in list(self._own_files(ident, wish)):
                if path not in keep:
                    path.unlink()
            self._drop_script(entries)
            # Without this file the loader loads every mod, so do not create it.
            enabled = self.folder / ENABLED
            if enabled.is_file():
                text = read_text(enabled)
                self._edit(ENABLED, text, enabled_add(text, MOD))
            self._edit(INI, ini, new_ini)
            return entry

    def remove(self, ident):
        with self.lock:
            entries = self.manifest()
            entry = entries.pop(ident, None)
            if not entry:
                raise CreatorError("That character no longer exists.")
            ini = self._ini_text()
            if ini is not None:
                new = ini_remove(ini, "Recruit", entry["wish"])
                new = ini_remove(new, "PortraitAtlas", _slots(entry["wish"])[0])
                self._edit(INI, ini, ini_remove(new, "PaletteMenu", ident))
            for path in list(self._own_files(ident, entry["wish"])):
                path.unlink()
            try:
                (self.mod / ("files/data/model/character/d7cc_%d" % ident)).rmdir()
            except OSError:
                pass  # never made, or holds something that is not ours
            self._drop_script(entries)
            self._write_manifest(entries)

    def _drop_script(self, entries):
        if not any("files/" + TALK_SCRIPT in entry["files"] for entry in entries.values()):
            (self.mod / "files" / TALK_SCRIPT).unlink(missing_ok=True)

    def characters(self):
        """Our characters with anything that stops them from working."""
        entries = self.manifest()
        others = self.other_mod_ids()
        ini = self._ini_text() or ""
        enabled = self.folder / ENABLED
        listed = not enabled.is_file() or MOD in [l.strip() for l in read_text(enabled).splitlines()]
        out = []
        for ident, entry in sorted(entries.items()):
            wish, problems = entry["wish"], []
            clash = {others[t][ident] for t in ("character", "characlass", "charahelp") if ident in others[t]}
            if wish in others["wish"]:
                clash.add(others["wish"][wish])
            clash |= {others[t][_model_id(ident)] for t in ("model", "modelinfo", "modelsequence")
                      if _model_id(ident) in others[t]}
            clash |= {others["texture"][_slots(wish)[1] + n] for n in range(TEXTURE_SLOTS)
                      if _slots(wish)[1] + n in others["texture"]}
            clash |= {mod for i, mod in others["talk"].items() if 0 < i - _talk_id(ident) <= TALK_LINES}
            if clash:
                problems.append("Uses the same ID as the mod %s." % ", ".join(sorted(clash)))
            if len(list(self._own_files(ident, wish))) < 4 or \
                    not all((self.mod / name).is_file() for name in entry["files"]):
                problems.append("Some of its files are missing. Save it again.")
            try:
                ready = listed and self._ini_edit(ini, entry) == ini
            except KeyError:
                ready = True  # the base is gone, which is reported below
            if not ready:
                problems.append("Not switched on in the mod's settings (a mod update can reset them). "
                                "Save it again.")
            try:
                base = tables.clean(self._base(entry["spec"].get("base"))["name"]["en"])
            except CreatorError as error:
                base = "?"
                problems.append(str(error))
            out.append({**entry, "baseName": base, "problems": problems})
        return out
