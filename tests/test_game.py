import json
import tempfile
import unittest
from pathlib import Path

from d7cc import game as g
from tests import fake


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = fake.make_game(Path(temp.name) / "game").resolve()
        self.game = g.Game(self.folder)

    def spec(self, base=10, **changes):
        return {**self.game.template(base)["spec"], "name": "Nova", **changes}

    def row(self, table, ident):
        path, = (self.folder / "mods" / g.MOD / "databases" / table).glob("%d_*.json" % ident)
        return json.loads(path.read_text("utf-8"))

    def snapshot(self):
        return {p.relative_to(self.folder): p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}


class Export(Case):
    def test_new_character(self):
        stats = [40, 1, 2, 3, 4, 5]
        entry = self.game.save(self.spec(baseParam=stats, color=3, level="max"))
        self.assertEqual((entry["id"], entry["wish"]), (12000, 1910))
        row = self.row("character", 12000)
        self.assertEqual(list(row), [name for name, _ in g.tables.CHARACTER])
        self.assertEqual((row["classID"], row["helpID"], row["modelID"], row["colorID"]), (12000, 12000, 100, 3))
        self.assertEqual(row["baseParam"], stats)
        self.assertEqual(set(row["name"].values()), {"Nova"})
        self.assertEqual(self.row("characlass", 12000)["evility"], [{"ID": 2, "learnLv": 77}])
        self.assertEqual(self.row("charahelp", 12000)["description"][0]["en"], "One.")
        self.assertEqual(self.row("wish", 1910)["name"]["en"], "Recruit Nova")
        ini = (self.folder / g.INI).read_bytes().decode("latin-1")
        self.assertIn("1200=10,max\r\n; d7cc 1910 Nova\r\n1910=12000,max\r\n;1210", ini)
        self.assertIn("[Other]\r\n1910=5\r\n", ini)
        self.assertEqual((self.folder / g.ENABLED).read_bytes(), b"# list\r\noverlord_edition\r\nd7cc_characters\r\n")
        self.assertEqual(self.game.characters()[0]["problems"], [])

    def test_hell_mode(self):
        self.assertEqual(self.game.treasure_list(), [
            {"id": 1, "name": "Big Axe", "effect": "ATK +100%", "charge": "Hit things", "users": ["Mage"], "skill": "Slash"},
            {"id": 2, "name": "Treasure 2", "effect": "DEF +50%", "charge": "Hit things", "users": [], "skill": ""}])
        mod = self.folder / "mods" / g.MOD
        script = mod / "files" / g.TALK_SCRIPT
        self.game.save(self.spec())
        self.assertEqual((self.row("character", 12000)["makaiJingiID"], self.row("character", 12000)["talkID"]), (0, 0))
        self.assertFalse(script.exists())
        self.game.save(self.spec(treasure=2))
        self.game.save(self.spec(1011))  # keeps the one of the Mage
        rows = [self.row("character", n) for n in (12001, 12002)]
        self.assertEqual([(r["makaiJingiID"], r["talkID"]) for r in rows], [(2, 145000100), (1, 145000200)])
        self.assertEqual(sorted(int(p.name.split("_")[0]) for p in (mod / "databases/talk").glob("*")),
                         [145000100 + n for n in range(1, 14)] + [145000200 + n for n in range(1, 14)])
        talk = self.row("talk", 145000113)
        self.assertEqual((talk["commands"][3]["textArg"], talk["commands"][3]["numArg"]), (["d7cc_talk", "release"], [12001] + [0] * 9))
        self.assertEqual(script.read_bytes().count(b"GameReleaseMakaiJingi(arg.arg1)"), 1)
        self.assertEqual([c["problems"] for c in self.game.characters()], [[], [], []])
        self.game.save(self.spec(1011, treasure=0), 12002)
        self.assertEqual(self.row("character", 12002)["makaiJingiID"], 0)
        self.assertTrue(script.exists())
        self.game.remove(12001)
        self.assertFalse(script.exists())
        self.assertEqual(list((mod / "databases/talk").glob("*")), [])
        for wrong in (3, "1", None, True, -1):
            with self.assertRaisesRegex(g.CreatorError, "Infernal Treasure"):
                self.game.save(self.spec(treasure=wrong))

    def test_talk_ids_of_other_mods(self):
        other = self.folder / "mods/other/databases/talk"
        other.mkdir(parents=True)
        (other / "145000005_X.json").write_text("{}")
        self.assertEqual(self.game.save(self.spec())["id"], 12001)

    def test_hell_mode_without_tables(self):
        for name in ("makaijingi", "item"):
            (self.folder / g.TABLE_DIR / (name + ".dat")).unlink()
        self.assertEqual(self.game.treasure_list(), [])
        self.game.save(self.spec(1011))
        self.assertEqual(self.row("character", 12000)["makaiJingiID"], 1)

    def test_class_base_becomes_unique(self):
        self.game.save(self.spec(1011))
        row = self.row("character", 12000)
        self.assertEqual((row["feature"], row["personal"], row["charaRank"]), ([3, 88], [0], 0))
        self.assertEqual(row["evility"], [{"ID": 2, "learnLv": 1}])
        self.assertEqual(self.game.tables["character"][1011]["feature"], [3])

    def test_edit_keeps_ids_and_renames_files(self):
        self.game.save(self.spec())
        self.game.save(self.spec(name="Second"))
        entry = self.game.save(self.spec(name="Vega", level=50), 12000)
        self.assertEqual(entry["wish"], 1910)
        self.assertEqual(self.row("character", 12000)["name"]["en"], "Vega")
        self.assertEqual(g.recruit_rules((self.folder / g.INI).read_text("latin-1")),
                         {1200: (10, "max"), 1910: (12000, "50"), 1911: (12001, "1")})

    def test_remove_undoes_everything(self):
        before = (self.folder / g.INI).read_bytes()
        self.game.save(self.spec())
        self.game.remove(12000)
        self.assertEqual((self.folder / g.INI).read_bytes(), before)
        self.assertEqual([p.name for p in self.game.mod.rglob("*") if p.is_file()], ["d7cc.json"])
        self.assertEqual(self.game.characters(), [])
        with self.assertRaises(g.CreatorError):
            self.game.remove(12000)

    def test_originals_are_backed_up(self):
        before = (self.folder / g.INI).read_bytes()
        self.game.save(self.spec())
        self.game.save(self.spec(name="Two"))
        backups = sorted((self.folder / g.BACKUPS).glob("overlord_edition.ini.*"))
        self.assertEqual(len(backups), 2)
        self.assertIn(before, [b.read_bytes() for b in backups])

    def test_saving_again_repairs_a_mod_update(self):
        entry = self.game.save(self.spec())
        (self.folder / g.INI).write_bytes(fake.INI.encode("latin-1"))
        self.assertIn("Not switched on", self.game.characters()[0]["problems"][0])
        self.game.save(entry["spec"], 12000)
        self.assertEqual(self.game.characters()[0]["problems"], [])

    def test_without_enabled_list_none_is_created(self):
        (self.folder / g.ENABLED).unlink()
        self.game.save(self.spec())
        self.assertFalse((self.folder / g.ENABLED).exists())
        self.assertEqual(self.game.characters()[0]["problems"], [])


class Ids(Case):
    def other_mod(self, table, name):
        path = self.folder / "mods/other/databases" / table / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")

    def test_ids_of_other_mods_are_skipped(self):
        self.other_mod("character", "12000_X.json")
        self.other_mod("charahelp", "12001_X.json")
        self.other_mod("character", "12002_X.merge.json")
        self.other_mod("wish", "1910_X.json")
        entry = self.game.save(self.spec())
        self.assertEqual((entry["id"], entry["wish"]), (12002, 1911))

    def test_later_clash_is_reported(self):
        self.game.save(self.spec())
        self.other_mod("characlass", "12000_X.json")
        self.assertIn("other", self.game.characters()[0]["problems"][0])

    def test_own_character_is_not_a_base(self):
        extra = dict(fake.HERO, ID=12000, name="Mine")
        path = self.folder / g.TABLE_DIR / "character.dat"
        path.write_bytes(fake.tables([extra])["character"])
        game = g.Game(self.folder)
        self.assertEqual([b["id"] for b in game.bases()], [10, 1011])
        with self.assertRaises(g.CreatorError):
            game.template(12000)


class Checks(Case):
    def refuse(self, words, **changes):
        before = self.snapshot()
        with self.assertRaises(g.CreatorError) as caught:
            self.game.save(self.spec(**changes))
        self.assertIn(words, str(caught.exception))
        self.assertEqual(self.snapshot(), before)

    def test_bad_values_change_nothing(self):
        learn = lambda *ids: [{"ID": i, "learnLv": 1} for i in ids]
        self.refuse("Name is empty", name="  ")
        self.refuse("Name is longer", name="x" * 33)
        self.refuse("treats specially", title="<b>")
        self.refuse("Base HP", baseHP=0)
        self.refuse("Base HP", baseHP=1.5)
        self.refuse("Base HP", baseHP=None)
        self.refuse("Base stat ATK", baseParam=[0, 1, 1, 1, 1, 1])
        self.refuse("Base stat values", baseParam=[1])
        self.refuse("Color", color=4)
        self.refuse("Starting level", level=10001)
        self.refuse("not in the game", act=learn(999))
        self.refuse("listed twice", act=learn(500, 500))
        self.refuse("also in the evility list", uniqueEvility=2)
        self.refuse("Choose a main", uniqueEvility=None)
        self.refuse("base character", base=77)

    def test_every_base_passes_unchanged(self):
        for base in self.game.bases():
            spec = self.game.template(base["id"])["spec"]
            self.assertEqual(self.game.check(spec), spec)

    def test_overlord_is_needed(self):
        (self.folder / g.INI).unlink()
        self.refuse("overlord_edition.ini is missing")

    def test_damaged_manifest_is_never_overwritten(self):
        self.game.mod.mkdir()
        (self.game.mod / g.MANIFEST).write_text("{oops")
        self.refuse("is damaged")

    def test_lists(self):
        self.assertEqual([e["name"] for e in self.game.evilities()], ["Main", "Boost", "Magic"])
        self.assertEqual([(a["name"], a["users"], a["help"]) for a in self.game.acts()],
                         [("Slash", ["Hero"], "Hits hard"), ("Fire", ["Mage"], "Hits hard")])


class Text(unittest.TestCase):
    def test_recruit_without_section(self):
        text = g.ini_set("[A]\nx=1", "Recruit", 1910, "12000,5", "Bad]\n[name")
        self.assertEqual(text, "[A]\nx=1\n\n[Recruit]\n; d7cc 1910 Badname\n1910=12000,5\n")
        self.assertEqual(g.ini_set(text, "Recruit", 1910, "12000,5", "Bob"), text)

    def test_enabled_is_added_once(self):
        self.assertEqual(g.enabled_add("a\nd7cc_characters\n", g.MOD), "a\nd7cc_characters\n")
        self.assertEqual(g.enabled_add("# d7cc_characters", g.MOD), "# d7cc_characters\nd7cc_characters\n")


class Finding(Case):
    def test_folder_messages(self):
        self.assertEqual(g.check_folder('"%s"' % (self.folder / "Disgaea7.exe")), self.folder)
        for bad in ("", self.folder / "mods"):
            with self.assertRaises(g.CreatorError):
                g.check_folder(bad)
        (self.folder / g.TABLE_DIR / "character.dat").unlink()
        with self.assertRaisesRegex(g.CreatorError, "Start the game once"):
            g.check_folder(self.folder)

    def test_steam_libraries(self):
        root = self.folder.parent / "steam"
        library = self.folder.parent / "library"
        game = fake.make_game(library / "steamapps/common/D7")
        (root / "steamapps").mkdir(parents=True)
        (root / "steamapps/libraryfolders.vdf").write_text('"0" { "path"  "%s" }' % library)
        self.assertEqual(g.find_games([root]), [game.resolve()])


if __name__ == "__main__":
    unittest.main()
