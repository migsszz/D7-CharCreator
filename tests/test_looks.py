import base64
import json
import random
import struct
import unittest

from d7cc import archive, game as g, looks, motion, texture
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
        return {"body": "own", "hair": "own", "face": "own", "size": 100, "colors": {}, **changes}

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
