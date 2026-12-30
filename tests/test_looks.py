import base64
import json
import random
import struct
import unittest
from unittest import mock

from d7cc import archive, game as g, looks, motion, scenery, script, sound, stage, texture
from d7cc.archive import AssetError
from d7cc.model import Model
from tests import fake
from tests.test_game import Case


class Files(unittest.TestCase):
    def test_pack(self):
        for size in (0, 1, 14, 15, 16, 269, 270, 271, 70000):
            data = bytes(random.Random(size).choices(range(256), k=size))
            self.assertEqual(archive.unpack(b"head" + archive.pack(data, 8)), (b"head", data))

    def test_unpack(self):
        make = lambda mode, body, size: archive.MAGIC + struct.pack("<3I", mode, 20 + len(body), size) + body
        # LZ4: "ab", then 7 bytes from 2 back, then "!"
        self.assertEqual(archive.unpack(make(9, b"\x23ab\x02\x00\x10!", 10))[1], b"ababababa!")
        # Mode 4: 3 plain bytes, then each of the three kinds of copy
        body = b"\x03abc" + b"\x92" + b"\xc1\x02" + b"\xe0\x10\x01"
        self.assertEqual(archive.unpack(make(4, body, 12))[1], b"abcabcabcbcb"[:3] + b"ab" + b"cab" + b"abab")
        for bad in (b"", b"xx", make(5, b"", 0), make(9, b"\x23ab\x09\x00\x10!", 10), make(9, b"\x20ab", 3),
                    make(4, b"\xe0", 5), make(9, b"", 1 << 31)):
            with self.assertRaises(AssetError):
                archive.unpack(bad)


class Scripts(unittest.TestCase):
    def follow(self, body, before=""):
        calls = []

        def host(name, given):
            calls.append((name, *(v.label if isinstance(v, script.Unknown) else v for v in given)))
            return script.Unknown()
        text = "%s\nlocal m = {}\nfunction m.main(arg)\n%s\nend\nreturn m" % (before, body)
        self.assertTrue(script.follow(text.encode(), host))
        return calls

    def test_language(self):
        self.assertEqual(self.follow("A(1 + 2 * 3 ^ 2, -2 ^ 2, 7 // 2, 7 % 4, 1 .. 2, 0x10, not nil, 'a\\'b')"),
                         [("A", 19, -4, 3, 3, "12", 16, True, "a'b")])
        self.assertEqual(self.follow("local t = {1, 2, x = 5, [9] = 6}; A(#t, t.x, t[9], t.y); t[3] = 1; A(#t)"),
                         [("A", 2, 5, 6, None), ("A", 3)])
        self.assertEqual(self.follow("for i = 3, 1, -1 do if i == 1 then break end A(i) end"), [("A", 3), ("A", 2)])
        self.assertEqual(self.follow("for k, v in pairs({b = 1}) do A(k, v) end for _, v in ipairs({4, 5}) do A(v) end"),
                         [("A", "b", 1), ("A", 4), ("A", 5)])
        self.assertEqual(self.follow("local n = 0 repeat n = n + 1 until n > 2 while n < 5 do n = n + 1 end A(n)"), [("A", 5)])
        self.assertEqual(self.follow("A(f(1, 2, 3))", "local function f(a, ...) return a, ... end"), [("A", 1, 2, 3)])
        self.assertEqual(self.follow("local ok, x = pcall(function() return 4 end) A(ok, x, count)", "count = 2"), [("A", True, 4, 2)])

    def test_unknown_things(self):
        self.assertEqual(self.follow("if Ask() == 3 then A() elseif Ask() ~= nil then B(arg.actor, #arg.target) end"),
                         [("Ask",), ("Ask",), ("B", "arg.actor", 1)])
        self.assertEqual(self.follow("for i = 1, Ask() do A(i) end for k in Ask() do A(k) end"),
                         [("Ask",), ("A", 1), ("Ask",), ("A", "")])
        self.assertEqual(self.follow("A(Ask() + 1, SOME_NAME, rawget(_G, 'OTHER'))"), [("Ask",), ("A", "", "SOME_NAME", "OTHER")])

    def test_never_ending(self):
        self.assertEqual(self.follow("A() while true do end B()"), [("A",)])
        self.assertEqual(self.follow("A() f() B()", "function f() return f() end"), [("A",)])
        for bad in (b"", b"local", b"x = = 1", b"return {}", b"end", b"\x1bLua", b"\x1bLuaR" + bytes(90), b"(" * 5000):
            self.assertFalse(script.follow(bad, lambda *_: None))

    def test_compiled(self):
        # m = {}; function m.main(arg) for i = 1, #arg.target do A(i, 2.5) end end; return m
        size, line = lambda n: struct.pack("<i", n), bytes(8)
        name = lambda value: bytes([4, len(value) + 1]) + value
        code = lambda *words: size(len(words)) + struct.pack("<%dI" % len(words), *words)
        abc = lambda op, a, b=0, c=0: op | a << 6 | c << 14 | b << 23
        jump = lambda op, a, by: op | a << 6 | (by + 131071) << 14
        constant = 256
        main = (b"\0" + line + bytes([1, 0, 8])
                + code(abc(1, 1), abc(7, 2, 0, constant + 1), abc(28, 2, 2), abc(1, 3), jump(40, 1, 4),
                       abc(6, 5, 0, constant + 2), abc(0, 6, 4), 1 | 7 << 6 | 3 << 14, abc(36, 5, 3, 1), jump(39, 1, -5), abc(38, 0, 1))
                + size(4) + b"\x13" + struct.pack("<q", 1) + name(b"target") + name(b"A") + b"\x03" + struct.pack("<d", 2.5)
                + size(1) + b"\0\0" + size(0) + size(0) + size(0) + size(0))
        data = (script.CodeReader.HEAD + b"\1" + b"\0" + line + bytes([0, 2, 2])
                + code(abc(11, 0), abc(44, 1), abc(10, 0, constant, 1), abc(38, 0, 2)) + size(1) + name(b"main")
                + size(1) + b"\1\0" + size(1) + main + size(0) + size(0) + size(0))
        calls = []
        self.assertTrue(script.follow(data, lambda *call: calls.append(call)))
        self.assertEqual(calls, [("A", [1, 2.5])])
        self.assertFalse(script.follow(data[:-40], lambda *_: None))

    def test_two_scenes(self):
        rows = [{"id": n, "enumName": name} for n, name in ((1, "ACT_A_1"), (2, "ACT_A_2"), (3, "ACT_B"))]
        text = (b"function main(arg) ModelReady(ACT_B) ModelAddModel(arg.actor, SLOT, 'A', 0, ACT_A_1) ModelFrameWait(arg.actor, 9) SePlay(1) "
                b"ModelAnimeEndWait(arg.actor) SePlay(2) ModelAddModel(arg.actor, SLOT, 'B', 0, 3) SePlay(3) end")
        ids = lambda row, part: [(s["frame"], s["ids"]) for s in stage.read(text, rows, row, part).sounds]
        self.assertEqual((ids(rows[0], 0), ids(rows[1], 0), ids(rows[2], 1)), ([(9, [1])], [(9, [1])], [(0, [3])]))
        self.assertIsNone(stage.read(b"nothing", rows, rows[0], 0))


class Colors(unittest.TestCase):
    def test_shift(self):
        self.assertEqual(looks.shift((200, 20, 20), (200, 20, 20), (10, 60, 200)), (10, 60, 200))
        darker = looks.shift((100, 10, 10), (200, 20, 20), (10, 60, 200))
        self.assertEqual(darker, (5, 30, 100))
        self.assertEqual(looks.shift((90, 90, 90), (180, 180, 180), (0, 200, 0)), (0, 100, 0))
        for color in ((0, 0, 0), (255, 255, 255), (1, 2, 3)):
            self.assertEqual(looks.shift(color, color, color), color)

    def test_recolor_keeps_the_picture(self):
        red, dark = 0xF800, 0x7800
        for a, b in ((red, dark), (dark, red), (red, red)):
            blob = fake.paint(red, red)
            image = texture.Texture(blob)
            image.data = struct.pack("<HHI", a, b, 0xE4E4E4E4) + image.data[8:]
            spots = [((n + .5) / 32, .5 / 32) for n in range(4)]
            for swap in ({red: 0x001F}, {red: dark, dark: red}, {red: 5, dark: 5}):
                before = [image.at(*s) for s in spots]
                new = texture.Texture(blob)
                new.data = image.recolored(bytes(64), {0: swap})
                ends = [texture.rgb565(swap.get(c, c)) for c in (a, b)]
                after = [new.at(*s) for s in spots]
                self.assertEqual(after[:2], ends)
                self.assertEqual(len(set(after)) <= len(set(before)), True)
                self.assertEqual(after[3] == (0, 0, 0), before[3] == (0, 0, 0))

    def test_bc7(self):
        # Mode 6 with both ends on one color: 7 bits per channel plus a shared low bit.
        bits, at = 1 << 6, 7
        for value in (100, 100, 50, 50, 25, 25, 127, 127):
            bits |= value << at
            at += 7
        bits |= 0b11 << at
        self.assertEqual(texture._bc7_pixels(bits.to_bytes(16, "little")), [(201, 101, 51)] * 16)
        self.assertEqual(texture._bc7_pixels(bytes(16)), [(0, 0, 0)] * 16)


class Models(unittest.TestCase):
    def test_round_trip(self):
        for data in (fake.nmb("hero", 2), fake.nmb("mage", 5, ("A",), "X", 0x33)):
            self.assertEqual(Model(data).write(), data)

    def test_damage_is_reported(self):
        data = fake.nmb("hero", 2)
        rng = random.Random(7)
        for n in range(400):
            broken = bytearray(data)
            if n % 2:
                del broken[rng.randrange(len(data)):]
            for _ in range(3):
                if broken:
                    broken[rng.randrange(len(broken))] = rng.randrange(256)
            try:
                Model(bytes(broken))
            except AssetError:
                pass  # any other exception fails the test


class Looks(Case):
    def files(self):
        return self.game.mod / "files"

    def save(self, base=10, images=None, ident=None, **changes):
        return self.game.save(self.spec(base, **changes), ident, images)

    def swatch(self, preview, part):
        return next(s["color"] for s in preview["swatches"] if s["part"] == part and not s["skin"])

    def look(self, **changes):
        return {"body": "own", "hair": "own", "face": "own", "size": 100, "colors": {},
                "hidden": {}, "added": [], "paint": [], "bare": False, **changes}

    def pictures(self):
        make = lambda kind, value: base64.b64encode(bytes([value, 2, 3, 255]) * (g.IMAGES[kind][0] * g.IMAGES[kind][1])).decode()
        return {"portrait": make("portrait", 9), "small": make("small", 8), "cutin": make("cutin", 7)}

    def test_preview(self):
        preview = self.game.preview(self.spec())
        self.assertEqual({(s["part"], s["color"]) for s in preview["swatches"]},
                         {("body", "#ff0000"), ("hair", "#0000ff"), ("face", "#ffe7c6")})
        self.assertEqual(len(base64.b64decode(preview["positions"])), 12 * 12)
        self.assertEqual(sum(d["count"] for d in preview["draws"]), 18)

    def test_recolor(self):
        look = self.look(size=150, colors={"hair": {"#0000ff": "#00ff00"}})
        entry = self.save(look=look, color=2)
        self.assertEqual(entry["spec"]["look"], look)
        row = self.row("model", 401200000)
        folder = "data/model/character/d7cc_12000/"
        self.assertEqual((row["scale"], row["modelFileName"]), (165, fake.FOLDER + "hero.nmbm"))
        self.assertEqual([(t["folderName"], t["fileName"][0]) for t in row["textureInfo"]],
                         [(folder, "hero_other_0.nltx"), (folder, "hero_base_0.nltx")])
        made = texture.Texture((self.files() / folder / "hero_other_0.nltx").read_bytes())
        self.assertEqual((made.at(.2, .5), made.at(.7, .5)), ((255, 0, 0), (0, 255, 0)))
        character = self.row("character", 12000)
        self.assertEqual((character["modelID"], character["colorID"]), (401200000, 0))
        self.assertEqual(self.row("modelinfo", 401200000)["material"], self.game.tables["modelinfo"][100]["material"])
        self.assertEqual(g.ini_rules((self.folder / g.INI).read_text("latin-1"), "PaletteMenu"), {12000: "1"})
        self.assertEqual(self.game.characters()[0]["problems"], [])

    def test_swapped_parts(self):
        self.save(look=self.look(hair=1011, face=1011))
        folder = self.files() / "data/model/character/d7cc_12000"
        made = Model(archive.unpack((folder / "RIG_d7cc_12000.nmbm").read_bytes())[1])
        base = Model(fake.nmb("hero", 2))
        self.assertEqual(made.joint_names, base.joint_names)
        self.assertEqual({made.texture_of(n) for n in range(len(made.materials))},
                         {"hero_other_0.nltx", "d7cc_hair_mage_other_0.nltx", "d7cc_face_mage_base_0.nltx"})
        self.assertEqual({p.name for p in folder.glob("*.nltx")},
                         {made.texture_of(n) for n in range(len(made.materials))})
        # The mage's head is 3 higher. Hair and face must end up on the hero's head.
        body, face = made.meshes
        heights = lambda mesh: struct.unpack("<%df" % (mesh.count * 3), mesh.streams[0])[1::3]
        self.assertEqual(heights(body), (0, 0, 1, 1, 2, 2, 3, 3))
        self.assertEqual(heights(face), (2, 2, 3, 3))
        self.assertEqual(body.streams[5][::4], bytes([0] * 4 + [1] * 4))  # unknown hair joint -> head
        # Expressions keep the hero's names. A missing one exists but moves nothing.
        self.assertEqual(made.shaped_names(), [b"BS_Close", b"Look_Up"])
        self.assertEqual([[struct.unpack("<9f", d)[1] for _, d in s] for s in face.shapes], [[0], [1]])

    def test_body(self):
        # The mage's body with the hero's head; everything but the body stays the hero's.
        self.save(look=self.look(body=1011, hair=10, face=10), color=2)
        row, character = self.row("model", 401200000), self.row("character", 12000)
        made = Model(archive.unpack((self.files() / row["modelFileName"]).read_bytes())[1])
        self.assertEqual(made.joint_names, ["Root", "Head_M", "MageHair"])
        heights = [struct.unpack("<%df" % (m.count * 3), m.streams[0])[1::3] for m in made.meshes]
        self.assertEqual(heights, [(0, 0, 1, 1, 5, 5, 6, 6), (5, 5, 6, 6)])
        self.assertEqual([t["fileName"][0] for t in row["textureInfo"]],
                         ["mage_other_0.nltx", "d7cc_hair_hero_other_0.nltx", "d7cc_face_hero_base_0.nltx"])
        self.assertEqual((character["height"], character["normalAttack"], character["baseHP"], character["act"][0]["ID"]),
                         (1.5, 7, 30, 500))
        self.assertEqual((character["modelID"], character["colorID"]), (401200000, 0))
        self.assertEqual(self.game.characters()[0]["problems"], [])
        self.assertEqual(self.game.preview(self.spec(look=self.look(body=1011)))["colors"], 4)
        # Alone, a new body needs no model file of its own.
        self.game.save(self.spec(look=self.look(body=1011)), 12000)
        self.assertEqual(self.row("model", 401200000)["modelFileName"], fake.FOLDER + "mage.nmbm")

    def heights(self, mesh):
        return struct.unpack("<%df" % (mesh.count * 3), mesh.streams[0])[1::3]

    def model(self):
        return Model(archive.unpack((self.files() / self.row("model", 401200000)["modelFileName"]).read_bytes())[1])

    def item(self, **changes):
        return {"id": 1, "from": 1011, "pieces": ["b0.0"], "joint": "", "place": [0, 0, 0], "turn": [0, 0, 0],
                "size": [100, 100, 100], **changes}

    def test_pieces(self):
        shown = self.game.preview(self.spec())
        self.assertEqual([(b["part"], b["name"], b["count"]) for b in shown["bits"]],
                         [("body", "b0.0", 2), ("hair", "h0.4", 2), ("face", "f1.0", 2)])
        self.assertEqual(struct.unpack("<6H", base64.b64decode(shown["owners"])), (0, 0, 1, 1, 2, 2))
        self.save(look=self.look(hidden={"hair": ["h0.4"], "body": ["b9.9"]}))
        self.assertEqual([self.heights(m) for m in self.model().meshes], [(0, 0, 1, 1), (2, 2, 3, 3)])
        # A mesh without anything left keeps a triangle that covers nothing.
        self.game.save(self.spec(look=self.look(hidden={"face": ["f1.0"]})), 12000)
        made = self.model()
        self.assertEqual([len(i) for i in made.indices], [12, 3])
        self.assertEqual(len(set(made.indices[1])), 1)
        self.assertEqual(self.game.characters()[0]["problems"], [])

    def test_added_pieces(self):
        # The mage's hair belongs to its head, 3 higher than the hero's.
        shown = self.game.preview(self.spec(look=self.look(added=[self.item(pieces=["h0.4"], place=[50, 0, 0])])))
        self.assertEqual((shown["partNames"], sorted(b["part"] for b in shown["bits"])),
                         (["body", "hair", "face", "add1"], ["add1", "body", "face", "hair"]))
        added = shown["added"][0]
        self.assertEqual((added["id"], added["count"], added["middle"]), (1, 4, [.5, 2.5, 0]))
        spots = struct.unpack("<%df" % (len(base64.b64decode(shown["positions"])) // 4), base64.b64decode(shown["positions"]))
        self.assertEqual(spots[added["first"] * 3:][:12], (0, 2, 0, 1, 2, 0, 0, 3, 0, 1, 3, 0))  # the page moves it
        # Twice as wide, a quarter turn, half a unit up. The middle is (.5, 2.5).
        item = self.item(pieces=["h0.4"], place=[0, 50, 0], turn=[0, 0, 90], size=[200, 100, 100], joint="Head_M")
        entry = self.save(look=self.look(added=[item], colors={"add1": {"#ff0000": "#00ff00"}}))
        self.assertEqual((self.game.characters()[0]["problems"], entry["spec"]["look"]["added"]), ([], [item]))
        made = self.model()
        texts = {made.texture_of(n) for n in range(len(made.materials))}
        self.assertIn("d7cc_add1_mage_other_0.nltx", texts)
        found = [struct.unpack_from("<3f", m.streams[0], n * 12) for m in made.meshes for n in range(m.count)]
        for want in ((1, 2, 0), (1, 4, 0), (0, 2, 0), (0, 4, 0)):
            self.assertTrue(any(max(abs(a - b) for a, b in zip(spot, want)) < 1e-6 for spot in found), want)
        folder = self.files() / "data/model/character/d7cc_12000"
        self.assertEqual(texture.Texture((folder / "d7cc_add1_mage_other_0.nltx").read_bytes()).at(.7, .5), (0, 255, 0))
        self.assertEqual(texture.Texture((folder / "hero_other_0.nltx").read_bytes()).at(.7, .5), (0, 0, 255))

    def test_bad_pieces(self):
        bad = [{"hidden": {"tail": ["b0.0"]}}, {"hidden": {"body": "b0.0"}}, {"hidden": {"body": ["../x"]}}, {"hidden": []},
               {"added": {}}, {"added": [3]}, {"added": [self.item()] * 2}, {"added": [self.item(id=0)]},
               {"added": [self.item(id=True)]}, {"added": [self.item(pieces=[])]}, {"added": [self.item(joint="Tail")]},
               {"added": [self.item(joint=[])]}, {"added": [self.item(place=[0, 0])]}, {"added": [self.item(turn="abc")]},
               {"added": [self.item(id=n) for n in range(1, 10)]}, {"paint": "x"}, {"paint": [1]},
               {"added": [self.item(**{"from": 77})]}, {"added": [self.item(**{"from": "10"})]},
               {"added": [self.item(size=[4, 100, 100])]}, {"added": [self.item(place=[0, 1.5, 0])]},
               {"added": [self.item(turn=[0, 0, 181])]}, {"colors": {"add1": {"#0000ff": "#00ff00"}}}]
        for changes in bad:
            with self.subTest(changes), self.assertRaises(g.CreatorError):
                self.save(look=self.look(**changes))
        self.assertEqual(self.game.characters(), [])

    def test_painted_textures(self):
        name, spec = "hero_other_0.nltx", self.spec(look=self.look(colors={"hair": {"#0000ff": "#00ff00"}}))
        start = self.game.texture(spec, name)
        self.assertEqual((start["width"], start["height"], start["mips"]), (32, 32, 6))
        with self.assertRaisesRegex(g.CreatorError, "does not have that texture"):
            self.game.texture(spec, "../" + name)
        green = struct.pack("<HHI", 0x07E0, 0x07E0, 0)
        data = green * (len(base64.b64decode(start["data"])) // 8)
        spec["look"]["paint"] = [name]
        with self.assertRaisesRegex(g.CreatorError, "missing"):
            self.game.save(spec)
        for wrong in ("AAAA", "not text!", 5, {}):
            with self.assertRaisesRegex(g.CreatorError, "could not be read"):
                self.game.save(spec, paints={name: wrong})
        with self.assertRaisesRegex(g.CreatorError, "does not belong"):
            self.game.save(self.spec(look=self.look(paint=["other.nltx"])), paints={"other.nltx": "AAAA"})
        self.game.save(spec, paints={name: base64.b64encode(data).decode()})
        path = self.files() / "data/model/character/d7cc_12000" / name
        self.assertEqual(texture.Texture(path.read_bytes()).at(.2, .5), (0, 255, 0))
        self.assertEqual(base64.b64decode(self.game.paints(12000)[name]["data"]), data)
        before = path.read_bytes()
        self.game.save(spec, 12000)  # nothing sent: the painted file stays
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.game.characters()[0]["problems"], [])
        path.write_bytes(b"broken")
        self.assertEqual(self.game.paints(12000), {})
        with self.assertRaisesRegex(g.CreatorError, "missing"):
            self.game.save(spec, 12000)
        spec["look"]["paint"] = []
        self.game.save(spec, 12000)
        self.assertEqual(texture.Texture(path.read_bytes()).at(.2, .5), (255, 0, 0))
        with self.assertRaisesRegex(g.CreatorError, "no longer exists"):
            self.game.paints(5)

    def test_moves(self):
        shown = self.game.preview(self.spec())
        self.assertEqual([(m["name"], m["id"], m["used"]) for m in shown["moves"]],
                         [("Stand", 0, True), ("Idle", 105, True), ("Walk", 10000, True), ("Point A", 50800, False)])
        self.assertEqual((shown["movesNote"], shown["skeleton"]["parents"]), ("", [-1, 0, 1]))
        move = self.game.move(self.spec(), 105)
        self.assertEqual((move["frames"], move["rate"], move["first"]), (3, 60, 1))
        self.assertEqual(move["tracks"], [[0, 0, 1], [0, 2, 3], [1, 1, 1]])
        self.assertEqual(struct.unpack("<15f", base64.b64decode(move["keys"])),
                         (1, 1, 1, 0, 0, 0, 0, 1, 0, 0, 2, 0, 0, 0, 1.5))
        self.assertEqual(move["faces"], [[1, 3]])
        self.assertEqual(struct.unpack("<3f", base64.b64decode(move["strengths"])), (0, .5, 1))
        with self.assertRaisesRegex(g.CreatorError, "Stand cannot be shown"):
            self.game.move(self.spec(), 0)
        for ident in (20000, 40000, None):
            with self.assertRaisesRegex(g.CreatorError, "does not have that move"):
                self.game.move(self.spec(), ident)
        # The mage has no list of moves. Everything else still works.
        other = self.game.preview(self.spec(look=self.look(body=1011)))
        self.assertEqual(other["moves"], [])
        self.assertIn("cannot be shown", other["movesNote"])

    def test_skills(self):
        self.assertEqual(self.game.skills(self.spec(), [500, 501, 502, 500, 77, "x"]), [
            {"id": "500.0", "name": "Slash", "guessed": False}, {"id": "501.0", "name": "Fire", "guessed": True},
            {"id": "502.0", "name": "Unused", "guessed": False}])
        self.assertEqual(self.game.skills(self.spec(), None), [])
        body = self.game._base(10)
        ids = lambda skill: [row["id"] for row in self.game._scenes(body, skill)[0]]
        self.assertEqual((ids(500), ids(502)), ([901], [903]))  # the number in the script, the body type
        move = self.game.move(self.spec(), "500.0")
        self.assertEqual((move["scene"], move["frames"], move["faces"]), (True, 3, [[0, 1]]))
        self.assertEqual(move["tracks"], [[1, 1, 1], [0, 2, 3]])
        read = lambda text: struct.unpack("<%df" % (len(base64.b64decode(text)) // 4), base64.b64decode(text))
        self.assertEqual(read(move["keys"]), (1, 0, 0, 0, 0, 1, 0, 0, 2, 0, 0, 3))
        self.assertEqual({k: read(v) for k, v in move["camera"].items()},
                         {"turns": (0, .5, 0), "places": (0, 0, 5, 0, 0, 6, 0, 0, 7), "heights": (30, 40, 50)})
        # A damaged number of nodes is an error, not an endless loop.
        broken = bytearray(fake.nmba({"Root": {15: [(0, 0, 0)]}}))
        struct.pack_into("<I", broken, broken.find(b"TRSA") + 32 + 20, 0xFFFFFFFF)
        with self.assertRaises(AssetError):
            motion.read_move(bytes(broken), ["Root"], [])
        self.assertFalse(move["alone"])
        alone = self.game.move(self.spec(), "501.0")
        self.assertEqual((alone["alone"], alone["scene"], alone["tracks"]), (True, True, []))
        self.assertTrue(alone["camera"])
        for ident in ("500.1", "77.0", "x", "500", "500.0.0", ""):
            with self.assertRaisesRegex(g.CreatorError, "no scene of its own"):
                self.game.move(self.spec(), ident)
        self.assertIsNone(self.game.move(self.spec(), 10000)["camera"])

    def test_effects(self):
        read = lambda text, kind="f": struct.unpack("<%d%s" % (len(base64.b64decode(text)) // struct.calcsize(kind), kind),
                                                    base64.b64decode(text))
        scene = self.game.effects(self.spec(), "501.0")
        self.assertEqual(scene["missing"], 1)
        self.assertEqual([(d["node"], d["material"], d["start"], d["count"]) for d in scene["draws"]], [(0, 0, 0, 6), (2, 1, 6, 6)])
        self.assertEqual(scene["draws"][0]["middle"], [1, 1, 0])
        self.assertEqual(read(scene["indices"], "I"), (0, 1, 2, 2, 1, 3, 4, 5, 6, 6, 5, 7))
        self.assertEqual(base64.b64decode(scene["colors"]), b"\xff" * 16 + b"\x80" * 16)
        self.assertEqual((len(read(scene["positions"])), len(read(scene["normals"])), scene["weights"], scene["bones"]), (24, 24, "", ""))
        glow, prop, ground, lost = scene["materials"]
        self.assertEqual((glow["kind"], glow["bothSides"], glow["outline"], glow["clear"]), ("add", True, False, 1))
        self.assertEqual((glow["offset"], glow["color"], glow["glow"]), ([0, .25], [1, .5, 0], 0))
        self.assertEqual({k: read(v) for k, v in glow["changes"].items()}, {"clear": (1, .5, 0), "offset1": (.25,)})
        self.assertEqual((prop["kind"], prop["bothSides"], prop["outline"], prop["changes"]), ("opaque", False, True, {}))
        # One file, found under two spellings. Stand-ins and lost ones are left out.
        self.assertEqual([m["texture"] for m in (glow, prop, ground, lost)], [0, 0, None, None])
        self.assertEqual([(t["kind"], [level[:2] for level in t["levels"]]) for t in scene["textures"]],
                         [("bc1", [[32, 32], [16, 16], [8, 8], [4, 4], [2, 2], [1, 1]])])
        self.assertEqual((scene["move"]["shown"], base64.b64decode(scene["move"]["showing"])), ([[1, 3]], b"\1\0\1"))
        self.assertEqual(scene["move"]["tracks"], [[1, 1, 1]])
        with self.assertRaisesRegex(g.CreatorError, "effects cannot be shown"):
            self.game.effects(self.spec(), "500.0")  # its model file is not there
        for ident in ("500.9", "x", None, 501, 10000):
            with self.assertRaisesRegex(g.CreatorError, "no scene of its own"):
                self.game.effects(self.spec(), ident)

    def test_scenery(self):
        read = lambda text, kind="f": struct.unpack("<%d%s" % (len(base64.b64decode(text)) // struct.calcsize(kind), kind),
                                                    base64.b64decode(text))
        out = self.game.scenery(self.spec(1011), "503.0")
        self.assertEqual((out["known"], out["missing"]), (True, ["2 pieces of test.ced"]))  # a box and the lost model
        ground, sky = out["things"]
        self.assertEqual(ground["steps"][-3:], [[0, "shown", True, 0], [0, "place", [-7.5, -1, 0], 0], [2, "place", [0, 0, 4], 10]])
        self.assertEqual([(n, len(spots)) for n, spots in ground["pieces"]], [(0, 1), (1, 2)])
        self.assertEqual(ground["pieces"][1][1][1], {"place": [2, 0, 0], "turn": [0, 90, 0], "size": [2, 2, 2], "tint": [.25, .5, 1]})
        self.check_light(ground["light"], ground["filters"])
        self.assertEqual((sky["light"], sky["filters"]), (None, []))
        flat = out["models"][0]
        self.assertEqual((flat["missing"], flat["materials"][0]["texture"], len(flat["draws"])), (0, 0, 1))
        spots = read(flat["positions"])
        corners = [spots[k:k + 3] for k in range(0, len(spots), 3)]
        # Two tops, 3 + 3 sides of the higher and the lower cell and one toward the hole, then the wall
        self.assertEqual(corners[:4], [(0, 2, 0), (0, 2, 1), (1, 2, 1), (1, 2, 0)])
        self.assertIn([(1, 2, 1), (1, 1, 1), (1, 1, 0), (1, 2, 0)], [corners[k:k + 4] for k in range(0, len(corners), 4)])
        self.assertEqual(len(corners), 4 * (2 + 4 + 3 + 1))
        self.assertEqual([[round(v, 3) + 0 for v in c] for c in corners[-4:]], [[2, 2, 0], [2, 0, 0], [-2, 0, 0], [-2, 2, 0]])
        # Every triangle faces the way of its normals.
        normals, order = read(flat["normals"]), read(flat["indices"], "I")
        for k in range(0, len(order), 3):
            a, b, c = (corners[n] for n in order[k:k + 3])
            one, two = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)]
            cross = [one[1] * two[2] - one[2] * two[1], one[2] * two[0] - one[0] * two[2], one[0] * two[1] - one[1] * two[0]]
            self.assertGreater(sum(x * y for x, y in zip(cross, normals[order[k] * 3:])), .5)
        model, = sky["pieces"]
        self.assertEqual({m["glow"] for m in out["models"][model[0]]["materials"]}, {1})
        # The stand-in gets the second picture of the row.
        self.assertIsNotNone(out["models"][model[0]]["materials"][2]["texture"])
        self.assertEqual(self.game.effects(self.spec(1011), "503.0")["switches"], [[0, 2, False]])
        self.assertEqual(self.game.scenery(self.spec(1011), "501.0"), {"known": False, "things": [], "models": [], "missing": []})
        for bad in (b"", fake.battle_map()[:300], b"DISGAEA6MAPVER10" + b"MATERIAL" + b"\xff" * 4, fake.battle_map()[:-20]):
            files = type("Files", (), {"read": lambda self, name: bad})()
            with self.assertRaises(AssetError):
                scenery.read_map(files, "x.ced")

    def check_light(self, light, filters):
        self.assertEqual(light["ambient"], [2, 1, .5])
        sun, = light["suns"]
        self.assertEqual(([round(v, 3) + 0 for v in sun["from"]], sun["color"]), ([0, 1, 0], [2, 4, 4]))
        spot, lamp = light["lamps"]
        self.assertEqual(lamp, {"place": [1, 2, 3], "color": [100, 0, 0], "reach": 5, "aim": [0, 0, 1], "wide": -2})
        self.assertEqual((spot["color"], [round(v, 3) + 0 for v in spot["aim"]], round(spot["wide"], 3), spot["reach"]),
                         ([0, 0, 200], [0, -1, 0], .707, 0))
        self.assertEqual(filters, [
            {"kind": "fog", "height": {"start": 3, "long": 2, "color": [.25, .5, .75, .5]}, "distance": {"start": 10, "long": 20, "color": [1, 0, 0, 1]}},
            {"kind": "correct", "gamma": [1, 1.5, 1], "offset": [struct.unpack("<f", struct.pack("<f", .1))[0], 0, 0], "factor": [1, .5, 1]}])

    def test_filters_of_scripts(self):
        text = b"""local module = {}
        function module.main(arg)
          ModelAddModel(arg.actor, 1, "one")
          local old = PostEffectCreate(1, "CPostEffect_Sepia")
          Wait(3)
          PostEffectCreate(1, "CPostEffect_Negaposi")
          PostEffectCreate(1, "CPostEffect_ChromaticAberration", 1)
          BaseDelete(old)
        end
        return module"""
        rows = [{"id": 1, "enumName": "one"}]
        self.assertEqual([(b["kind"], b["start"], b["end"], b["steps"]) for b in stage.read(text, rows, rows[0], 0).blurs],
                         [("sepia", 0, 3, []), ("negative", 3, None, [])])

    def test_sounds(self):
        out = self.game.heard(self.spec(1011), "503.0")
        self.assertEqual((out["known"], out["missing"]), (True, 0))
        humming, words, shout = out["sounds"]
        self.assertEqual(humming, {"frame": 0, "kind": "se", "ids": [5], "volume": .5, "pitch": 1.25, "later": [[2, 0, 30]]})
        self.assertEqual((words["frame"], words["kind"], words["ids"], words["volume"]), (2, "voice", [8], 1.5))
        self.assertEqual((shout["frame"], shout["kind"], shout["ids"]), (2, "voice", [20]))  # 21 has no file, 22 is someone else's
        self.assertEqual(self.game.heard(self.spec(1011), "501.0"), {"known": False, "sounds": [], "missing": 0})
        self.assertEqual(self.game.sound("se", 5, "en"), struct.pack("<f", 1) + b"OggS made up")
        self.assertEqual(self.game.sound("voice", 8, "jp")[:4], struct.pack("<f", .5))
        self.assertEqual(self.game.sound("voice", 8, "en")[:4], struct.pack("<f", .5))  # Japanese only
        self.assertEqual(self.game.sound("voice", 20, "jp")[:4], struct.pack("<f", .8))
        for wrong in (("se", 6, "jp"), ("voice", 7, "jp"), ("other", 5, "jp"), ("se", 5, "../en")):
            with self.assertRaises(g.CreatorError):
                self.game.sound(*wrong)
        for bad in (b"", fake.sound()[:-1], fake.sound(b"what")):
            with self.assertRaises(AssetError):
                sound.read(bad, 1)

    def test_screen(self):
        out = self.game.screen(self.spec(1011), "504.0")
        black, clear = [0, 0, 0, 1], [0, 0, 0, 0]
        self.assertEqual(out["known"], True)
        self.assertEqual(out["fades"], [[0, "color", black, 0], [0, "color", clear, 4], [6, "color", [0, 0, 1, 128 / 255], 0],
                                        [6, "color", [1, 0, .2, 1], 1]])
        self.assertEqual(out["camera"], [[0, "place", [0, 2, 0], 4], [4, "place", [1, 2, 0], 0], [4, "angle", [-5], 2],
                                         [6, "place", [0, 0, 0], 0], [6, "angle", [0], 0]])
        self.assertEqual(out["shakes"], [[4, True, [[0, "offset", [0, 1, 0], 2], [2, "offset", [0, 0, 0], 2]]], [6, False, []]])
        self.assertEqual(self.game.screen(self.spec(1011), "501.0"), {"known": False, "fades": [], "camera": [], "shakes": [], "blurs": []})

    def test_blur(self):
        mix, soft, old = self.game.screen(self.spec(1011), "504.0")["blurs"]
        self.assertEqual((mix["kind"], mix["start"], mix["end"]), ("mix", 4, 6))
        self.assertEqual((soft["kind"], soft["start"], soft["end"], soft["steps"]), ("soft", 4, 6, []))
        self.assertEqual((old["kind"], old["start"], old["end"]), ("sepia", 4, 6))
        middle = [960, 540, 0]
        self.assertEqual(mix["steps"], [
            [0, "place", middle, 0], [0, "turn", [0, 0, 0], 0], [0, "size", [1.1, 1.1, 1], 0], [0, "color", [1, 1, 1, .2], 0],
            [0, "center", middle, 0], [2, "place", [0, 0, 0], 3], [2, "turn", [0, 0, 0], 3], [2, "size", [1, 1, 1], 3],
            [2, "color", [1, 0, 0, 1], 3], [2, "center", [0, 0, 0], 3]])

    def test_blur_goes_on(self):
        text = b"""local module = {}
        function module.main(arg)
          PostEffectCreate(1, "CPostEffect_Blur")
          ModelAddModel(arg.actor, 1, "one")
          Wait(10)
          PostEffectPushBackup(1)
          local late = PostEffectCreate(1, "CPostEffect_Blur", {scale = Vector3Make(2, 2, 2)}, 5, {}, {5})
          for i = 1, 20 do PostEffectCreate(1, "CPostEffect_GaussianBlur") end
          Wait(5)
          ModelAddModel(arg.actor, 1, "two")
          Wait(3)
          BaseDelete(late)
          PostEffectPopBackup(1)
          PostEffectCreate(1)
        end
        return module"""
        rows = [{"id": n, "enumName": name} for n, name in ((1, "one"), (2, "two"))]
        first, second = [stage.read(text, rows, row, n) for n, row in enumerate(rows)]
        self.assertEqual([(b["kind"], b["start"], b["end"]) for b in first.blurs], [("mix", 0, None), ("mix", 10, None)] + [("soft", 10, None)] * 6)
        self.assertEqual([(b["kind"], b["start"], b["end"]) for b in second.blurs], [("mix", -15, None), ("mix", -5, 3)] + [("soft", -5, 3)] * 6)
        self.assertEqual(second.blurs[1]["steps"][2], [0, "size", [2, 2, 2], 0])

    def test_enemies(self):
        out = self.game.enemies(self.spec(1011), "504.0", 1011, True)
        # Effect_Group, Target02, its place, Target01, its place, what it does
        self.assertEqual((out["skeleton"]["parents"], out["targets"]), ([-1, 0, 1, 0, 3, 4], [[4, 5], [2, -1]]))
        self.assertEqual(out["move"]["tracks"], [[4, 2, 1], [5, 2, 3]])
        self.assertEqual(out["steps"], [[[4, "offset", [0, -1, 0], 3]], [[4, "offset", [0, -2, 0], 3], [4, "shown", False, 0]]])
        self.assertEqual(out["damage"], {"element": 1, "kind": 0, "numbers": [[[6, 30, [0, 0, 0]], [6, 100, [0, 2, 0]]], []]})
        self.assertEqual(self.game.enemies(self.spec(1011), "503.0", 10, True)["damage"], {"element": -2, "kind": 0, "numbers": []})
        one = self.game.enemies(self.spec(1011), "504.0", 10, False)  # not a large one
        self.assertEqual((one["targets"], one["steps"]), ([[4, 5]], [[]]))
        self.assertEqual(self.game.enemies(self.spec(1011), "503.0", 10, True)["targets"], [])
        with self.assertRaises(g.CreatorError):
            self.game.enemies(self.spec(1011), "504.0", 5, True)
        with self.assertRaisesRegex(g.CreatorError, "enemies cannot be shown"):
            self.game.enemies(self.spec(), "500.0", 10, True)

        enemy = self.game.enemy(10)
        self.assertEqual((enemy["scale"], enemy["stand"], enemy["damage"]), (1.1, None, None))  # one is damaged, one missing
        with mock.patch.object(g, "STAND", 105):
            self.assertEqual(self.game.enemy(10)["stand"]["frames"], 3)
        self.assertEqual(len(enemy["model"]["draws"]), 2)
        kinds = lambda *more: [s["ids"] for s in self.game.heard(self.spec(1011), "504.0", *more)["sounds"]]
        self.assertEqual((kinds(), kinds(1011), kinds(1011, True), kinds(10)), ([[5]], [[5], [23]], [[5], [23]], [[5]]))

    def test_voices(self):
        voices = self.game.voice_list()
        self.assertEqual([(v["id"], v["name"]) for v in voices], [(0, "No voice"), (33, "Mage")])
        self.assertEqual(self.game.voice(1011, "own"), {"id": 33, "lines": [{"name": "Attack", "ids": [20]}, {"name": "Damage", "ids": [23]}]})
        self.assertEqual(self.game.voice(10, 33)["lines"][0]["ids"], [20])
        self.assertEqual((self.game.voice(1011, 0)["lines"], self.game.voice(1011, "x")["lines"]), ([], []))
        self.save()
        self.assertEqual(self.row("character", 12000)["voiceID"], self.game.tables["character"][10]["voiceID"])
        self.save(voice=33)
        self.assertEqual(self.row("character", 12001)["voiceID"], 33)
        self.save(voice=0)
        self.assertEqual(self.row("character", 12002)["voiceID"], 0)
        for wrong in (34, "33", None, True):
            with self.assertRaisesRegex(g.CreatorError, "voice"):
                self.save(voice=wrong)
        # The chosen voice is also the one in the preview.
        silent = self.game.heard({**self.spec(1011), "voice": 0}, "503.0")["sounds"]
        spoken = self.game.heard({**self.spec(10), "voice": 33}, "503.0")["sounds"]
        self.assertEqual(([s["ids"] for s in silent], [s["ids"] for s in spoken]), ([[5], [8]], [[5], [8], [20]]))

    def test_characters_from_before_voices(self):
        self.save()
        path = self.game.mod / "characters.json"
        path = path if path.exists() else next(p for p in self.game.mod.rglob("*.json") if '"characters"' in p.read_text("utf-8"))
        data = json.loads(path.read_text("utf-8"))
        del data["characters"][0]["spec"]["voice"]
        path.write_text(json.dumps(data), "utf-8")
        self.assertEqual(self.game.manifest()[12000]["spec"]["voice"], "own")

    def test_large_effect_textures(self):
        kind, levels = texture.raw_levels(fake.paint(fake.RED, fake.BLUE), 8)
        self.assertEqual((kind, [level[:2] for level in levels]), ("bc1", [(8, 8), (4, 4), (2, 2), (1, 1)]))
        with self.assertRaises(AssetError):
            texture.raw_levels(b"nothing", 8)

    def test_pictures(self):
        entry = self.save(images=self.pictures(), portrait=True, cutin=True)
        character = self.row("character", 12000)
        self.assertEqual((character["windowFaceID"], character["cutInID"], character["modelID"]), (4000, 23002, 100))
        ini = (self.folder / g.INI).read_text("latin-1")
        self.assertEqual(g.ini_rules(ini, "PortraitAtlas"), {4000: "1010,23000,23001,4"})
        self.assertEqual(g.ini_rules(ini, "PaletteMenu"), {12000: "4"})
        for number, name in ((23000, "portrait"), (23001, "small"), (23002, "cutin"), (23005, "cutin")):
            self.assertEqual(self.row("texture", number)["fileName"]["en"], "data/texture/d7cc_12000_" + name)
        self.assertEqual(self.game.image(12000, "portrait")[:4], bytes([9, 2, 3, 255]))
        atlas = archive.unpack((self.files() / "data/texture/d7cc_12000_portrait.nltx").read_bytes())[1]
        spot = lambda x, y: atlas[(y * 2048 + x) * 4:][:4]
        self.assertEqual([spot(0, 1), spot(1, 1), spot(338, 338), spot(339, 338), spot(1701, 1)],
                         [bytes(4), b"\3\2\t\xff", b"\3\2\t\xff", bytes(4), b"\3\2\t\xff"])
        # Editing without new pictures keeps the old ones.
        self.game.save({**entry["spec"], "name": "Vega"}, 12000)
        self.assertEqual(self.game.image(12000, "cutin")[:4], bytes([7, 2, 3, 255]))
        self.assertEqual(self.game.characters()[0]["problems"], [])
        self.game.save({**entry["spec"], "portrait": False, "cutin": False}, 12000)
        self.assertEqual(list(self.files().rglob("*.nltx")), [])
        self.assertNotIn("4000=", (self.folder / g.INI).read_text("latin-1"))

    def test_remove(self):
        before = (self.folder / g.INI).read_bytes().decode("latin-1")
        self.save(images=self.pictures(), portrait=True, cutin=True, look=self.look(hair=1011))
        self.game.remove(12000)
        after = (self.folder / g.INI).read_bytes().decode("latin-1")
        self.assertEqual(after.replace("\r\n[PortraitAtlas]\r\n", "").replace("\r\n[PaletteMenu]\r\n", ""), before)
        self.assertEqual([p.name for p in self.game.mod.rglob("*") if p.is_file()], ["d7cc.json"])

    def test_bad_requests_change_nothing(self):
        before = self.snapshot()
        short = {**self.pictures(), "small": "AAAA"}
        for words, changes, images in (
                ("Choose a picture for the portrait", {"portrait": True}, None),
                ("could not be read", {"portrait": True}, short),
                ("could not be read", {"cutin": True}, {"cutin": 5}),
                ("no longer has the color", {"look": self.look(colors={"hair": {"#123456": "#000000"}})}, None),
                ("colors could not be read", {"look": self.look(colors={"hair": {"red": "#000000"}})}, None),
                ("colors could not be read", {"look": self.look(colors={"tail": {"#0000ff": "#000000"}})}, None),
                ("chosen for the hair", {"look": self.look(hair=77)}, None),
                ("chosen for the body", {"look": self.look(body=12000)}, None),
                ("Color must", {"look": self.look(body=1011), "color": 4}, None),
                ("Size", {"look": self.look(size=5)}, None)):
            with self.assertRaisesRegex(g.CreatorError, words):
                self.save(images=images, **changes)
        self.assertEqual(self.snapshot(), before)

    def test_missing_model(self):
        (self.folder / "data.dat").unlink()
        game = g.Game(self.folder)
        with self.assertRaisesRegex(g.CreatorError, "model of Hero cannot be used: hero.nmbm was not found"):
            game.preview(self.spec())
        game.save(self.spec())  # everything else still works

    def test_ids_of_other_mods_are_skipped(self):
        for table, name in (("model", "401200000_X.json"), ("texture", "23004_X.json")):
            path = self.folder / "mods/other/databases" / table / name
            path.parent.mkdir(parents=True)
            path.write_text("{}")
        ini = self.folder / g.INI
        ini.write_bytes(ini.read_bytes() + b"[PortraitAtlas]\r\n4013=1010,1,2,1\r\n")
        entry = self.save()
        self.assertEqual((entry["id"], entry["wish"]), (12001, 1912))

    def test_older_characters_still_open(self):
        self.save()
        path = self.game.mod / g.MANIFEST
        data = json.loads(path.read_text("utf-8"))
        for key in ("portrait", "cutin"):
            del data["characters"][0]["spec"][key]
        data["characters"][0]["spec"]["look"] = {"size": 100}
        del data["characters"][0]["files"]
        path.write_text(json.dumps(data), "utf-8")
        entry = self.game.characters()[0]
        self.assertEqual((entry["problems"], entry["spec"]["look"]), ([], self.look()))


del Case
