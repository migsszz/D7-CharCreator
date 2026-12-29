"""Reads a Disgaea 7 install and writes custom characters into its mods folder."""
import copy
import json
import os
import re
import threading
import time
from pathlib import Path

from . import tables
from .tables import LANGS

MOD = "d7cc_characters"          # our own mod folder, nothing else is written in mods/
MANIFEST = "d7cc.json"
BACKUPS = "d7cc_backups"
TABLE_DIR = Path("mods/_generated/data/database")
ENABLED = Path("mods/_loader/enabled_mods.txt")
INI = Path("mkplugins/overlord_edition.ini")

# Unused by the game and by Overlord. Kept under 16384 like every ID the mod uses.
CHARACTER_IDS = range(12000, 14000)
WISH_IDS = range(1910, 2000)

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


def _recruit_section(lines):
    """(first line after the header, end) of [Recruit], or None."""
    start = None
    for index, line in enumerate(lines):
        header = re.match(r"\s*\[([^\]]*)\]", line)
        if header and start is not None:
            return start, index
        if header and header.group(1).strip().lower() == "recruit":
            start = index + 1
    return None if start is None else (start, len(lines))


def recruit_rules(text):
    """Active [Recruit] rules as {wish ID: (character ID, rest)}."""
    lines = text.splitlines()
    section = _recruit_section(lines)
    out = {}
    for line in lines[slice(*section)] if section else ():
        match = re.match(r"\s*(\d+)\s*=\s*(\d+)\s*(?:,(.*))?$", line)
        if match:
            out[int(match.group(1))] = (int(match.group(2)), (match.group(3) or "").strip())
    return out


def recruit_remove(text, wish):
    lines = text.splitlines(keepends=True)
    section = _recruit_section(lines)
    if not section:
        return text
    drop = re.compile(r"\s*(?:%d\s*=|; d7cc %d\b)" % (wish, wish))
    start, end = section
    kept = [line for line in lines[start:end] if not drop.match(line)]
    return "".join(lines[:start] + kept + lines[end:])


def recruit_set(text, wish, character, level, label):
    nl = newline_of(text)
    label = re.sub(r"[^A-Za-z0-9 '._-]", "", label).strip()
    rule = ["; d7cc %d %s" % (wish, label) + nl, "%d=%d,%s" % (wish, character, level) + nl]
    if recruit_rules(text).get(wish) == (character, str(level)):
        return text
    lines = recruit_remove(text, wish).splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += nl
    section = _recruit_section(lines)
    if not section:
        return "".join(lines + [nl, "[Recruit]" + nl] + rule)
    start, end = section
    # Right after the last rule: comments further down belong to the next section.
    spot = max((i + 1 for i in range(start, end) if re.match(r"\s*\d+\s*=", lines[i])), default=start)
    return "".join(lines[:spot] + rule + lines[spot:])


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

    # ---- our own characters

    def manifest(self):
        """The saved characters, as {character ID: entry}."""
        path = self.mod / MANIFEST
        try:
            data = json.loads(path.read_text("utf-8"))
            return {int(e["id"]): {"id": int(e["id"]), "wish": int(e["wish"]), "spec": dict(e["spec"])}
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
        used = {name: {} for name in ("character", "characlass", "charahelp", "wish")}
        for name, ids in used.items():
            for path in (self.folder / "mods").glob("*/databases/%s/*.json" % name):
                mod = path.parents[2].name
                number = re.match(r"\d+", path.name)
                if number and mod != MOD and not path.name.endswith(".merge.json"):
                    ids.setdefault(int(number.group()), mod)
        return used

    def _free_ids(self, entries):
        others = self.other_mod_ids()
        rules = recruit_rules(self._ini_text() or "")
        taken = {c for c, _ in rules.values()} | set(entries)
        for name in ("character", "characlass", "charahelp"):
            taken |= set(self.tables[name]) | set(others[name])
        wishes = set(self.tables["wish"]) | set(others["wish"]) | set(rules)
        wishes |= {e["wish"] for e in entries.values()}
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
                        "unique": FEATURE_UNIQUE in row["feature"], "tier": row["jobRank"]})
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
                "cost": 100, "level": 1}
        spec["description"] += [""] * (3 - len(spec["description"]))
        if not spec["evility"]:
            # Generic classes keep their evilities in the class row instead.
            klass = self.tables["characlass"][row["classID"]]
            spec["evility"] = [{"ID": e["ID"], "learnLv": lv}
                               for e, lv in zip(_learn(klass["evility"]), (1, 15, 30, 50, 75))]
        for key in list(NUMBERS) + list(LISTS):
            spec[key] = copy.copy(row[key])
        return {"spec": spec, "colors": self.color_count(row)}

    def color_count(self, row):
        return max(self.tables["model"][row["modelID"]]["colors"], row["colorID"] + 1)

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
        out["color"] = number(spec.get("color"), "Color", 0, self.color_count(base) - 1)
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
        if problems:
            raise CreatorError("\n".join(problems))
        return out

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
                "wish/%d_WISH_%s.json" % (wish, tag): bill}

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
        for table, number in (("character", ident), ("characlass", ident), ("charahelp", ident), ("wish", wish)):
            yield from (self.mod / "databases" / table).glob("%d_*.json" % number)

    def save(self, spec, ident=None):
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
            files = self.build(spec, ident, wish)
            entries[ident] = {"id": ident, "wish": wish, "spec": spec}
            # The manifest goes first: it is what lets us clean up if a later step fails.
            self._write_manifest(entries)
            keep = {self.mod / "databases" / name for name in files}
            for name, row in files.items():
                write_atomic(self.mod / "databases" / name, json_bytes(row))
            for path in list(self._own_files(ident, wish)):
                if path not in keep:
                    path.unlink()
            # Without this file the loader loads every mod, so do not create it.
            enabled = self.folder / ENABLED
            if enabled.is_file():
                text = read_text(enabled)
                self._edit(ENABLED, text, enabled_add(text, MOD))
            self._edit(INI, ini, recruit_set(ini, wish, ident, spec["level"], spec["name"]))
            return entries[ident]

    def remove(self, ident):
        with self.lock:
            entries = self.manifest()
            entry = entries.pop(ident, None)
            if not entry:
                raise CreatorError("That character no longer exists.")
            ini = self._ini_text()
            if ini is not None:
                self._edit(INI, ini, recruit_remove(ini, entry["wish"]))
            for path in list(self._own_files(ident, entry["wish"])):
                path.unlink()
            self._write_manifest(entries)

    def characters(self):
        """Our characters with anything that stops them from working."""
        entries = self.manifest()
        others = self.other_mod_ids()
        rules = recruit_rules(self._ini_text() or "")
        enabled = self.folder / ENABLED
        listed = not enabled.is_file() or MOD in [l.strip() for l in read_text(enabled).splitlines()]
        out = []
        for ident, entry in sorted(entries.items()):
            wish, problems = entry["wish"], []
            clash = {others[t][ident] for t in ("character", "characlass", "charahelp") if ident in others[t]}
            if wish in others["wish"]:
                clash.add(others["wish"][wish])
            if clash:
                problems.append("Uses the same ID as the mod %s." % ", ".join(sorted(clash)))
            if len(list(self._own_files(ident, wish))) < 4:
                problems.append("Some of its files are missing. Save it again.")
            if not listed or rules.get(wish, (None,))[0] != ident:
                problems.append("Not switched on in the mod's settings (a mod update can reset them). "
                                "Save it again.")
            try:
                base = tables.clean(self._base(entry["spec"].get("base"))["name"]["en"])
            except CreatorError as error:
                base = "?"
                problems.append(str(error))
            out.append({**entry, "baseName": base, "problems": problems})
        return out
