import unittest

from d7cc import tables as t
from tests import fake


class Tables(unittest.TestCase):
    def test_reads_every_table(self):
        data = {name: t.parse(name, raw) for name, raw in fake.tables().items()}
        hero = data["character"][10]
        self.assertEqual(hero["name"]["en"], "Hero")
        self.assertEqual(hero["width"], 0.8)
        self.assertEqual(hero["attributeRate"], [0, 25, -50, 0])
        self.assertEqual(sum(map(bool, data["model"][100]["textureInfo"][0]["fileName"])), 4)
        self.assertEqual(data["act"][500]["name"]["en"], "Slash")
        self.assertEqual(data["wish"][1200]["name"]["en"], "Recruit")

    def test_evility_text_is_filled_in(self):
        row = t.parse("evility", fake.tables()["evility"])[2]
        self.assertEqual(t.describe_evility(row), "Gain 25%, up to 3 (2).")
        for text, shown in (("SP cost <effect 1 1>%", "SP cost -10%"),
                            ("Good. Decrease stats by <effect 1 1>%", "Good. Decrease stats by 10%")):
            rows = t.parse("evility", fake.table([fake.evility(1, "E", text, value=-10)]))
            self.assertEqual(t.describe_evility(rows[1]), shown)

    def test_changed_layout_is_an_error(self):
        for name in ("character", "characlass", "charahelp", "model", "evility"):
            for change in (lambda row: row + b"\0\0\0\0", lambda row: row[:-4]):
                rows = t.split_rows(fake.tables()[name])
                rows[0] = change(rows[0])
                with self.subTest(name), self.assertRaises(t.TableError):
                    t.parse(name, fake.table(rows))

    def test_damaged_file_is_an_error(self):
        raw = fake.tables()["wish"]
        for bad in (b"", raw[:-1], raw + b"\0", b"\xff" * 8):
            with self.assertRaises(t.TableError):
                t.parse("wish", bad)


if __name__ == "__main__":
    unittest.main()
