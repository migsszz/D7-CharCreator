"""Builds a tiny made-up game folder. No real game data is used in the tests."""
import struct
from pathlib import Path

from d7cc import game as g
from d7cc import tables as t


def i32(*values):
    return struct.pack("<%di" % len(values), *values)


def text(value):
    raw = value.encode("utf-8") + b"\0"
    return i32(len(raw)) + raw


def loc(value):
    return text(value) * 7


def learn(rows):
    return i32(len(rows)) + b"".join(i32(r["ID"], r["learnLv"]) for r in rows)


def fields(layout, row):
    out = b""
    for name, kind in layout:
        value = row.get(name)
        if kind == "i":
            out += i32(value or 0)
        elif kind == "f":
            out += struct.pack("<f", value or 0)
        elif kind == "s":
            out += text(value or "")
        elif kind == "loc":
            out += "".encode().join(text(value[l]) for l in t.LANGS) if isinstance(value, dict) else loc(value or "")
        elif kind == "ints":
            out += i32(len(value or []), *(value or []))
        elif kind == "learn":
            out += learn(value or [])
        else:
            out += i32(*(value or [10] * kind))
    return out


def table(rows):
    return i32(len(rows)) + b"".join(i32(len(r)) + r for r in rows)


def model(ident, colors):
    names = b"".join(text("t%d" % i if i < colors else "") for i in range(24))
    return (i32(ident) + text("MODEL") + text("") * 3 + i32(0, 0, 0) + i32(0) + i32(0)
            + i32(1) + text("folder") + i32(0, 0) + names + i32(*[0] * 28))


def evility(ident, name, help_text="", enemy=0, value=25):
    effect = i32(1, 0, 0) + i32(1) + struct.pack("<d", value) + struct.pack("<f", 3) + i32(0, 0) \
        + i32(1) + i32(1, 1) + struct.pack("<f", 2) + i32(0)
    return (i32(ident) + text("EV") + loc(name) + loc(help_text) + i32(0, 0, 2, 0, 0, 0, enemy, 0, 0)
            + i32(0, 0, 0) + i32(1) + effect + i32(0, 0, 0))


def act(ident, name):
    return i32(ident) + text("ACT") + i32(0) + loc(name) + loc("Hits <b>hard</b>") + i32(1, 2, 3)


HERO = dict(ID=10, enumName="CHARA_HERO", name="Hero", tribalName="Brave", refID=1, classID=10,
            jobID=17, width=0.8, baseHP=30, baseSP=20, attributeRate=[0, 25, -50, 0], moveRange=5,
            jump=20, attackRange=1, modelID=100, helpID=10, uniqueEvilityID=1, feature=[88, 3],
            evility=[{"ID": 2, "learnLv": 1}], act=[{"ID": 500, "learnLv": 1}, {"ID": 500, "learnLv": 9}],
            personal=[0], version=100)
MAGE = dict(HERO, ID=1011, enumName="CHARA_MAGE", name="Mage", classID=1010, helpID=1010, feature=[3],
            evility=[{"ID": 0, "learnLv": 0}], act=[{"ID": 501, "learnLv": 1}], colorID=2, jobRank=0,
            charaRank=1, personal=[1010, 1011], uniqueEvilityID=3)

INI = ("; settings\r\n[Recruit]\r\n; caf\xe9\r\n1200=10,max\r\n;1210=11,max\r\n\r\n"
       "; next section\r\n[Other]\r\n1910=5\r\n")


def tables(extra_characters=()):
    klass = lambda i, ev: fields(t.CHARACLASS, dict(ID=i, enumName="C", name="c", refId=-1, charaId=i,
                                                    equipId=[1, 2, 0, 0], evility=ev))
    help_row = lambda i: i32(i, i, 0) + loc("Brave") + i32(3) + loc("One.") + loc("Two.") + loc("") + i32(0, 0, 0, 0)
    return {
        "character": table([fields(t.CHARACTER, c) for c in (HERO, MAGE) + tuple(extra_characters)]),
        "characlass": table([klass(10, [{"ID": 2, "learnLv": 77}]), klass(1010, [{"ID": 2, "learnLv": 50}])]),
        "charahelp": table([help_row(10), help_row(1010)]),
        "model": table([model(100, 4)]),
        "evility": table([evility(1, "Main"), evility(2, "Boost", "Gain <effect 1 1>%, up to <maxValue 1> (<cond 1 1 1>)."),
                          evility(3, "Magic"), evility(4, "Boss only", enemy=1)]),
        "act": table([act(500, "Slash"), act(501, "Fire"), act(502, "Unused")]),
        "wish": table([i32(1200) + text("W") + loc("Recruit") + i32(1)]),
    }


def make_game(folder):
    folder = Path(folder)
    (folder / g.TABLE_DIR).mkdir(parents=True)
    (folder / "mods/_loader").mkdir()
    (folder / "mkplugins").mkdir()
    (folder / "Disgaea7.exe").write_bytes(b"")
    for name, data in tables().items():
        (folder / g.TABLE_DIR / (name + ".dat")).write_bytes(data)
    (folder / g.INI).write_bytes(INI.encode("latin-1"))
    (folder / g.ENABLED).write_bytes(b"# list\r\noverlord_edition")
    return folder
