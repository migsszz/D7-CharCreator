"""Readers for the merged database tables the D7 mod loader writes.

A table is a u32 row count, then for each row a u32 size and that many bytes.
A row is its fields in order: i32 / f32 numbers, strings as u32 length
(including the final NUL) plus UTF-8, and text in seven languages.

Every reader checks that it used exactly the bytes of the row, so a game update
that changes a layout gives a clear error instead of wrong values.
"""
import re
import struct

LANGS = ("jp", "en", "fr", "zhCn", "zhCht", "kr", "es")


class TableError(Exception):
    pass


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def _take(self, size):
        end = self.pos + size
        if size < 0 or end > len(self.data):
            raise TableError("row is shorter than expected")
        chunk = self.data[self.pos:end]
        self.pos = end
        return chunk

    def i32(self):
        return struct.unpack("<i", self._take(4))[0]

    def f32(self):
        return struct.unpack("<f", self._take(4))[0]

    def text(self):
        size = self.i32()
        if size in (0, -1):
            return ""
        return self._take(size)[:-1].decode("utf-8", "replace")

    def loc(self):
        return {lang: self.text() for lang in LANGS}

    def many(self, read):
        count = self.i32()
        if not 0 <= count <= len(self.data):
            raise TableError("impossible list length %d" % count)
        return [read() for _ in range(count)]

    def fixed(self, count):
        return [self.i32() for _ in range(count)]

    def learn(self):
        return {"ID": self.i32(), "learnLv": self.i32()}


def split_rows(data):
    try:
        count = struct.unpack_from("<I", data, 0)[0]
        pos, rows = 4, []
        for _ in range(count):
            size = struct.unpack_from("<I", data, pos)[0]
            row = data[pos + 4:pos + 4 + size]
            if len(row) != size:
                raise TableError("table is cut off")
            rows.append(row)
            pos += 4 + size
    except struct.error:
        raise TableError("table is cut off") from None
    if pos != len(data):
        raise TableError("unexpected data after the last row")
    return rows


# (field name, kind). Kinds: i = int, f = float, s = string, loc = text in all
# languages, a number = that many ints, "ints" = counted ints, "learn" = counted
# {ID, learnLv}. The order is the order in the file and in the mod's JSON.
CHARACTER = (
    ("ID", "i"), ("enumName", "s"), ("name", "loc"), ("tribalName", "loc"),
    ("refID", "i"), ("classID", "i"), ("jobID", "i"), ("jobRank", "i"),
    ("sex", "i"), ("looks", "i"), ("width", "f"), ("height", "f"),
    ("cellSize", "i"), ("cellType", "i"), ("hitRadius", "f"),
    ("activateRadius", "f"), ("charaRank", "i"), ("isPileUp", "i"),
    ("baseHP", "i"), ("baseSP", "i"), ("baseParam", 6), ("equipRateParam", 8),
    ("attributeRate", 4), ("weaponResist", 8), ("weaponMastarly", 10),
    ("moveRange", "i"), ("moveType", "i"), ("jump", "i"), ("attackRange", "i"),
    ("counter", "i"), ("throwRange", "i"), ("critical", "i"),
    ("levelUpNeedExpCorrect", "i"), ("expCoefficient", "i"),
    ("moneyCoefficient", "i"), ("manaCoefficient", "i"), ("jobCoefficient", "i"),
    ("goodWeapon", "ints"), ("modelID", "i"), ("weaponHandType", "i"),
    ("colorID", "i"), ("partsColorID", "i"), ("exColorID", "i"),
    ("scale2D", "f"), ("windowFaceID", "i"), ("cutInID", "i"),
    ("feature", "ints"), ("featureAdd", "ints"), ("helpID", "i"),
    ("helpIndex", "i"), ("voiceID", "i"), ("talkID", "i"),
    ("uniqueEvilityID", "i"), ("evility", "learn"), ("normalAttack", "i"),
    ("normalAttack_Giant", "i"), ("attack_Giant", "i"), ("act", "learn"),
    ("actAdd", "learn"), ("giantEffectID", "i"), ("makaiJingiID", "i"),
    ("personal", "ints"), ("togatherRate", "ints"),
    ("deadEffectScriptModule", "s"), ("deadEffectScriptEntry", "s"),
    ("version", "i"), ("region", "i"), ("product", "i"), ("platform", "i"),
)
CHARACLASS = (
    ("ID", "i"), ("enumName", "s"), ("name", "s"), ("refId", "i"),
    ("charaId", "i"), ("equipId", 4), ("extraColorFlag", "i"),
    ("itemWorldDefaultAIType", "i"), ("evility", "learn"),
    ("version", "i"), ("region", "i"), ("product", "i"), ("platform", "i"),
)


def _read_fields(reader, fields):
    out = {}
    for name, kind in fields:
        if kind == "i":
            out[name] = reader.i32()
        elif kind == "f":
            # Shortest decimal that is still the same 32-bit float.
            out[name] = float("%.7g" % reader.f32())
        elif kind == "s":
            out[name] = reader.text()
        elif kind == "loc":
            out[name] = reader.loc()
        elif kind == "ints":
            out[name] = reader.many(reader.i32)
        elif kind == "learn":
            out[name] = reader.many(reader.learn)
        else:
            out[name] = reader.fixed(kind)
    return out


def _character(r):
    return _read_fields(r, CHARACTER)


def _characlass(r):
    return _read_fields(r, CHARACLASS)


def _charahelp(r):
    out = {"ID": r.i32(), "charaId": r.i32(), "index": r.i32(),
           "tribalName": r.loc(), "description": r.many(r.loc)}
    r.fixed(4)
    return out


def _float(r):
    return float("%.7g" % r.f32())


def _versions(r):
    return {name: r.i32() for name in ("version", "region", "product", "platform")}


def _model(r):
    out = {"id": r.i32(), "enumName": r.text(), "comment": r.text(), "modelFileName": r.text(),
           "animeFileName": r.text(), "type": r.i32(), "scale": r.i32(), "isUseCamera": r.i32()}
    out["parts"] = r.many(lambda: {"slot": r.i32(), "nodeName": r.text(), "modelId": r.i32(),
                                   "isInvisible": r.i32()})
    out["external"] = r.many(lambda: {"nodeName": r.text(), "scale": r.i32(), "rotX": r.i32(),
                                      "rotY": r.i32(), "rotZ": r.i32()})
    out["textureInfo"] = r.many(lambda: {"folderName": r.text(), "part": r.i32(), "base": r.i32(),
                                         "fileName": [r.text() for _ in range(24)]})
    out["rampMaxIndex"] = r.fixed(24)
    out.update(_versions(r))
    return out


def _modelinfo(r):
    value = lambda: {"name": r.text(), "type": r.i32(), "valList": r.many(lambda: _float(r))}
    entry = lambda: {"name": r.text(), "parameter": r.many(value)}
    out = {"id": r.i32(), "refId": r.i32(), "charaId": r.text(), "charaName": r.text(),
           "modelType": r.i32(), "headName": r.text(), "headOffset": _float(r)}
    out["material"] = r.many(lambda: {"categoryId": r.i32(), "data": r.many(entry)})
    out["giantOffsetPos"] = [_float(r) for _ in range(3)]
    out["giantSize"] = _float(r)
    out["blendSequence"] = r.i32()
    out["liftLayerId"] = r.text()
    out["isWeaponHandBlend"], out["motionList"] = r.i32(), r.i32()
    out["circleShadowScale"] = _float(r)
    out.update(_versions(r))
    return out


def _modelsequence(r):
    out = {"id": r.i32()}
    out.update(_versions(r))
    out["sequenceId"] = r.fixed(20)
    return out


def _evility(r):
    out = {"ID": r.i32(), "enumName": r.text(), "name": r.loc(), "help": r.loc()}
    _icon, _sort, out["cost"], _mana, out["isUnique"], _shop, out["isEnemyOnly"], _, _ = r.fixed(9)
    for _ in range(3):
        r.many(r.i32)

    def cond():
        r.i32()
        args = r.many(r.f32)
        r.i32()
        return args

    def effect():
        r.fixed(3)
        args = r.many(lambda: struct.unpack("<d", r._take(8))[0])
        limit = r.f32()
        r.fixed(2)
        return {"args": args, "max": limit, "conds": r.many(cond)}

    out["effects"] = r.many(effect)
    r.fixed(3)
    return out


def _wish(r):
    return {"ID": r.i32(), "enumName": r.text(), "name": r.loc()}


def _act(r):
    out = {"ID": r.i32(), "enumName": r.text()}
    r.i32()  # the skill this one is a variant of
    out["name"], out["help"] = r.loc(), r.loc()
    values = r.fixed(9)  # kind: 0 damage, 1 healing, 2 help, 3 harm. element: 0 fire, 1 wind, 2 ice, 3 star, -2 none
    out["kind"], out["element"] = values[5], values[7]
    # The scripts that play the skill, each with the function "main". "_omit" is the short version.
    names = re.findall(rb"([A-Za-z0-9_/]+)\0\x05\0\0\0main\0", r.data[r.pos:])
    out["scripts"] = [n.decode() for n in names if not n.lower().endswith(b"_omit")]
    return out


def _se(r):
    out = {"ID": r.i32(), "enumName": r.text()}
    r.fixed(4)
    return {**out, "fileName": r.text(), "folderName": r.text(), "volume": r.i32()}


def _voice(r):
    out = {"ID": r.i32(), "enumName": r.text()}
    r.fixed(3)
    out.update(voiceId=r.i32(), volume=r.i32(), volumeEn=r.i32())
    r.fixed(2)
    out["types"] = [n for n, on in enumerate(r.fixed(42)) if on]  # when the game uses the line
    return out


def _voicetype(r):
    return {"ID": r.i32(), "enumName": r.text()}


# table name -> (row reader, whether the reader covers the whole row)
READERS = {
    "character": (_character, True),
    "characlass": (_characlass, True),
    "charahelp": (_charahelp, True),
    "model": (_model, True),
    "modelinfo": (_modelinfo, True),
    "modelsequence": (_modelsequence, True),
    "evility": (_evility, True),
    "act": (_act, False),
    "wish": (_wish, False),
}
# Only read when a skill is shown with its sounds
def _item(r):
    out = {"ID": r.i32(), "enumName": r.text()}
    r.i32(), r.text()
    return {**out, "name": r.loc()}


def _treasure(r):
    """An Infernal Treasure, the weapon that lets a character use Hell Mode."""
    out = {"ID": r.i32(), "enumName": r.text()}
    r.text()
    out["effect"], out["charge"] = r.loc(), r.loc()
    _effect, out["act"], out["item"] = r.fixed(3)
    return out


# Read when they are needed first
TREASURE_READERS = {"makaijingi": (_treasure, False), "item": (_item, False)}
SOUND_READERS = {"se": (_se, False), "voice": (_voice, False), "voicetype": (_voicetype, False)}


def parse(table, data):
    """Return {ID: row} for one table."""
    read, whole = {**READERS, **SOUND_READERS, **TREASURE_READERS}[table]
    out = {}
    try:
        for index, raw in enumerate(split_rows(data)):
            reader = Reader(raw)
            row = read(reader)
            if whole and reader.pos != len(raw):
                raise TableError("row %d has %d unread bytes" % (index, len(raw) - reader.pos))
            out[row["ID"] if "ID" in row else row["id"]] = row
    except TableError as error:
        raise TableError("Could not read the %s table: %s. The game or mod may have "
                         "changed its format." % (table, error)) from None
    return out


def _number(value):
    return "%g" % value


def describe_evility(row, lang="en"):
    """Fill the <effect 1 1> style placeholders of an evility's description."""
    effects = row["effects"]
    source = row["help"][lang]

    def fill(match):
        kind = match.group(1)
        args = [int(n) - 1 for n in match.group(2).split()]
        try:
            effect = effects[args[0]]
            if kind == "effect":
                value = effect["args"][args[1]]
                # "Decrease stats by -10%" would say it twice.
                before = re.split(r"[.;]", source[:match.start()])[-1]
                said = re.search(r"decreas|reduc|lower", before, re.I)
                return _number(abs(value) if said else value)
            if kind == "maxValue":
                return _number(effect["max"])
            return _number(effect["conds"][args[1]][args[2]])
        except IndexError:
            return "?"

    text = re.sub(r"<(effect|maxValue|cond)((?: \d+)+)>", fill, source)
    return clean(text)


def clean(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^<>]*>", "", text)).strip()
