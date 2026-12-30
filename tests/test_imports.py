import base64
import io
import json
import random
import struct
import zipfile

from d7cc import game as g, importer, imports, texture
from d7cc.archive import AssetError, unpack
from d7cc.model import Model
from tests import fake
from tests.test_game import Case

PNG = b"\x89PNG made up"

# A flat figure on its back in a file with z up: a root and a head, a square on each.
DAE = """<?xml version="1.0"?><COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">
<asset><up_axis>Z_UP</up_axis></asset>
<library_images><image id="im"><init_from>file:///C:/some/where/My%20Skin.png</init_from></image></library_images>
<library_effects><effect id="fx"><profile_COMMON>
 <newparam sid="su"><surface type="2D"><init_from>im</init_from></surface></newparam>
 <newparam sid="sa"><sampler2D><source>su</source><wrap_s>MIRROR</wrap_s><wrap_t>CLAMP</wrap_t></sampler2D></newparam>
 <technique sid="common"><lambert><diffuse><texture texture="sa" texcoord="t"/></diffuse></lambert></technique></profile_COMMON></effect>
 <effect id="fy"><profile_COMMON><technique sid="common"><lambert><diffuse><color>0 0.5 1 1</color></diffuse></lambert></technique>
 <extra><technique profile="G"><double_sided>1</double_sided></technique></extra></profile_COMMON></effect></library_effects>
<library_materials><material id="ma" name="Skin"><instance_effect url="#fx"/></material>
 <material id="mb" name="Plain"><instance_effect url="#fy"/></material></library_materials>
<library_geometries><geometry id="ge"><mesh>
 <source id="po"><float_array id="pf" count="24">0 0 0 1 0 0 1 0 1 0 0 1 0 0 2 1 0 2 1 0 3 0 0 3</float_array>
  <technique_common><accessor source="#pf" count="8" stride="3"/></technique_common></source>
 <source id="uv"><float_array id="uf" count="8">0 0 1.5 0 1.5 1 0 1.25</float_array>
  <technique_common><accessor source="#uf" count="4" stride="2"/></technique_common></source>
 <vertices id="ve"><input semantic="POSITION" source="#po"/></vertices>
 <polylist material="A" count="1"><input semantic="VERTEX" source="#ve" offset="0"/><input semantic="TEXCOORD" source="#uv" offset="1" set="0"/>
  <vcount>4</vcount><p>0 0 1 1 2 2 3 3</p></polylist>
 <triangles material="B" count="2"><input semantic="VERTEX" source="#ve" offset="0"/><p>4 5 6 4 6 7</p></triangles>
</mesh></geometry></library_geometries>
<library_controllers><controller id="co"><skin source="#ge"><bind_shape_matrix>1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1</bind_shape_matrix>
 <source id="jo"><Name_array id="ja" count="2">base top</Name_array></source>
 <source id="ib"><float_array id="ia" count="32">1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 1 0 0 0 0 1 0 0 0 0 1 -2 0 0 0 1</float_array>
  <technique_common><accessor source="#ia" count="2" stride="16"/></technique_common></source>
 <source id="we"><float_array id="wa" count="1">1</float_array><technique_common><accessor source="#wa" count="1" stride="1"/></technique_common></source>
 <joints><input semantic="JOINT" source="#jo"/><input semantic="INV_BIND_MATRIX" source="#ib"/></joints>
 <vertex_weights count="8"><input semantic="JOINT" source="#jo" offset="0"/><input semantic="WEIGHT" source="#we" offset="1"/>
 <vcount>1 1 1 1 1 1 1 1</vcount><v>0 0 0 0 0 0 0 0 1 0 1 0 1 0 1 0</v></vertex_weights></skin></controller></library_controllers>
<library_visual_scenes><visual_scene id="sc"><node id="n0" sid="base" name="Hips" type="JOINT">
 <node id="n1" sid="top" name="Head" type="JOINT"><translate>0 0 2</translate></node></node>
 <node id="n2"><instance_controller url="#co"><skeleton>#n0</skeleton><bind_material><technique_common>
 <instance_material symbol="A" target="#ma"/><instance_material symbol="B" target="#mb"/></technique_common></bind_material></instance_controller></node>
</visual_scene></library_visual_scenes><scene><instance_visual_scene url="#sc"/></scene></COLLADA>"""


def glb(change=lambda d: None, tail=b""):
    """A person of joints with a triangle on each, the left side at -x as if it looked back."""
    joints = [("Hips", -1, (0, 1, 0)), ("Spine", 0, (0, 1.2, 0)), ("Neck", 1, (0, 1.5, 0)), ("Head", 2, (0, 1.6, 0))]
    for side, x in (("Left", -1), ("Right", 1)):
        n = len(joints)
        joints += [(side + "Arm", 1, (.2 * x, 1.4, 0)), (side + "ForeArm", n, (.5 * x, 1.4, 0)), (side + "Hand", n + 1, (.8 * x, 1.4, 0)),
                   (side + "UpLeg", 0, (.1 * x, .9, 0)), (side + "Leg", n + 3, (.1 * x, .5, 0)), (side + "Foot", n + 4, (.1 * x, .1, 0))]
    spots, back = b"", b""
    for _, _, (x, y, z) in joints:
        spots += struct.pack("<9f", x, y, z, x + .05, y, z, x, y + .05, z)
        back += struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -x, -y, -z, 1)
    count = len(joints)
    own = b"".join(bytes([n, 0, 0, 0]) * 3 for n in range(count))
    weights = struct.pack("<4f", 1, 0, 0, 0) * 3 * count
    parts = [spots, back, own, weights, PNG.ljust(16, b"\0")]
    views, at = [], 0
    for part in parts:
        views.append({"buffer": 0, "byteOffset": at, "byteLength": len(part)})
        at += len(part)
    nodes = [{"name": name, "translation": [a - b for a, b in zip(spot, joints[above][2] if above >= 0 else (0, 0, 0))],
              "children": [k for k, j in enumerate(joints) if j[1] == n]} for n, (name, above, spot) in enumerate(joints)]
    d = {"asset": {"version": "2.0"}, "nodes": nodes + [{"mesh": 0, "skin": 0}], "scenes": [{"nodes": [0, count]}], "scene": 0,
         "skins": [{"joints": list(range(count)), "inverseBindMatrices": 1}],
         "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "JOINTS_0": 2, "WEIGHTS_0": 3}, "material": 0}]}],
         "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}], "textures": [{"source": 0}],
         "images": [{"bufferView": 4, "mimeType": "image/png", "name": "../skin"}], "buffers": [{"byteLength": at}], "bufferViews": views,
         "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3 * count, "type": "VEC3"},
                       {"bufferView": 1, "componentType": 5126, "count": count, "type": "MAT4"},
                       {"bufferView": 2, "componentType": 5121, "count": 3 * count, "type": "VEC4"},
                       {"bufferView": 3, "componentType": 5126, "count": 3 * count, "type": "VEC4"}]}
    change(d)
    text, data = json.dumps(d).encode(), b"".join(parts)
    text += b" " * (-len(text) % 4)
    data += tail + bytes(-len(data + tail) % 4)
    return struct.pack("<4s2I", b"glTF", 2, 28 + len(text) + len(data)) + struct.pack("<2I", len(text), 0x4E4F534A) + text \
        + struct.pack("<2I", len(data), 0x004E4942) + data


def packed(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as box:
        for name, data in files.items():
            box.writestr(name, data)
    return out.getvalue()


class Imports(Case):
    def read(self, name, data, model=None):
        return self.game.import_read([{"name": name, "data": base64.b64encode(data).decode()}], model)

    def textures(self, found, clear=()):
        data = base64.b64encode(struct.pack("<HHI", 0xF800, 0xF800, 0) * 7).decode()  # 8 x 8, 4 x 4, 2 x 2, 1 x 1
        return [{"width": 8, "height": 8, "mips": 4, "data": data, "clear": n in clear} for n in range(len(found["slots"]))]

    def bring(self, data=None, sets=1):
        found = self.read("person.glb", data or glb())
        return self.game.import_save(found["key"], " My  person ", [{"name": "Set %d" % n, "textures": self.textures(found)}
                                                                    for n in range(sets)])["id"]

    def item(self, ident, **changes):
        made = next(i for i in self.game.imports()["imports"] if i["id"] == ident)
        return {"id": 1, "from": made["ref"], "pieces": sorted(made["pieces"]), "joint": "", "place": [0, 0, 0], "turn": [0, 0, 0],
                "size": [100, 100, 100], "set": 0, **changes}

    def look(self, *items, **changes):
        return {"body": "own", "hair": "own", "face": "own", "size": 100, "colors": {}, "hidden": {}, "added": list(items),
                "paint": [], "bare": True, **changes}

    def test_collada(self):
        files = importer.unpack_files([("a.zip", packed({
            "x/model.dae": DAE, "x/tex/my skin.png": PNG, "x/Red/My Skin.png": b"red", "x/readme.txt": b"no"}))])
        self.assertEqual(importer.model_names(files), ["x/model.dae"])
        made = importer.read(files, "x/model.dae")
        self.assertEqual([(j["name"], j["parent"], j["place"]) for j in made["joints"]], [("Hips", -1, [0, 0, 0]), ("Head", 0, [0, 2, 0])])
        skin, plain = made["materials"]
        self.assertEqual((skin["mirror"], plain["picture"], plain["color"]), ([True, False], None, [0, .5, 1]))
        self.assertEqual(made["pictures"][skin["picture"]], b"red")  # its folder is nearer in the alphabet, both are as deep
        self.assertEqual([s["name"] for s in made["sets"]], ["tex"])
        # z up became y up, the picture starts at the top, places outside are mirrored or held
        corners = made["triangles"][0]
        self.assertEqual([made["spots"][v * 3:v * 3 + 3] for v in corners[:3]], [[0, 0, 0], [1, 0, 0], [1, 1, 0]])
        self.assertEqual([made["uvs"][v * 2:v * 2 + 2] for v in corners[3:]], [[0, 1], [.75, 0], [0, 0]])
        self.assertEqual([made["normals"][v * 3:v * 3 + 3] for v in corners[:1]], [[0, 0, 1]])
        self.assertEqual(len(made["triangles"][1]), 12)  # open and seen from both sides
        self.assertEqual({made["bones"][v * 4] for v in made["triangles"][1]}, {1})
        for bad in (b"<!DOCTYPE x [<!ENTITY a 'b'>]>" + DAE.encode(), b"<x/>", b"", DAE.replace("#ge", "#no").encode(),
                    DAE.replace("0 0 1 1 2 2 3 3", "0 0 1 1 2 2 99 3").encode(), DAE.replace("1.5 0 1.5 1", "nan 0 1.5 1").encode()):
            with self.assertRaises(AssetError):
                importer.read({"m.dae": bad}, "m.dae")

    def test_gltf(self):
        made = importer.read({"m.glb": glb()}, "m.glb")
        self.assertEqual((len(made["joints"]), made["materials"][0]["picture"]), (16, ".._skin_0.png"))
        self.assertEqual([round(v, 5) for v in made["spots"][:9]], [0, 1, 0, .05, 1, 0, 0, 1.05, 0])
        found, facing = imports.match(made["joints"], set(range(16)))
        self.assertEqual(facing, 180)
        self.assertEqual({k: made["joints"][n]["name"] for k, n in found.items() if k.endswith(("_L", "_M"))}, {
            "Root_M": "Hips", "Chest_M": "Spine", "Neck_M": "Neck", "Head_M": "Head", "Shoulder_L": "LeftArm", "Elbow_L": "LeftForeArm",
            "Wrist_L": "LeftHand", "Hip_L": "LeftUpLeg", "Knee_L": "LeftLeg", "Ankle_L": "LeftFoot"})

        def rename(d):
            for n, node in enumerate(d["nodes"]):
                node["name"] = "b%d" % n
        shaped, facing = imports.match(importer.read({"m.glb": glb(rename)}, "m.glb")["joints"], set(range(16)))
        self.assertEqual(facing, 0)  # names are the only sign of left and right
        self.assertEqual({k: n for k, n in shaped.items() if k[-1] == "M"}, {k: n for k, n in found.items() if k[-1] == "M"})
        self.assertEqual({k[:-1] for k in shaped}, {k[:-1] for k in found})
        for name, change in (("Draco", lambda d: d.update(extensionsRequired=["KHR_draco_mesh_compression"])),
                             ("sparse", lambda d: d["accessors"][0].update(sparse={})),
                             ("other.bin", lambda d: d["buffers"][0].update(uri="other.bin")),
                             ("no 3D shape", lambda d: d["nodes"][-1].pop("mesh")),
                             ("could not be read", lambda d: d["nodes"][0].update(children=[0]))):
            with self.assertRaisesRegex(AssetError, name):
                importer.read({"m.glb": glb(change)}, "m.glb")

    def test_damage_is_reported(self):
        rng = random.Random(5)
        for name, data in (("m.glb", glb()), ("m.dae", DAE.encode()), ("m.zip", packed({"m.glb": glb()}))):
            for n in range(250):
                broken = bytearray(data)
                if n % 5 == 0:
                    del broken[rng.randrange(len(data)):]
                for _ in range(rng.randrange(1, 4)):
                    if broken:
                        broken[rng.randrange(len(broken))] = rng.randrange(256)
                try:
                    files = importer.unpack_files([(name, bytes(broken))])
                    for model in importer.model_names(files):
                        importer.read(files, model)
                except AssetError:
                    pass  # any other exception fails the test

    def test_whole_character(self):
        ident = self.bring(sets=2)
        known = self.game.imports()["imports"][0]
        self.assertEqual((known["name"], known["sets"], known["facing"], known["points"]), ("My person", ["Set 0", "Set 1"], 180, 48))
        item = self.item(ident, set=1)
        entry = self.game.save(self.spec(look=self.look(item)))
        self.assertEqual((entry["spec"]["look"]["added"], self.game.characters()[0]["problems"]), ([item], []))
        folder = self.game.mod / "files/data/model/character/d7cc_12000"
        made = Model(unpack((folder / "RIG_d7cc_12000.nmbm").read_bytes())[1])
        self.assertEqual({made.texture_of(n) for n in range(len(made.materials))}, {p.name for p in folder.glob("*.nltx")})
        self.assertIn("d7cc_add1_import1_0.nltx", {p.name for p in folder.glob("*.nltx")})
        body = made.meshes[0]
        self.assertEqual((body.count, len(made.indices[1])), (48, 3))  # nothing is left of the hero
        self.assertEqual({body.streams[5][n * 4] for n in range(48)}, {0, 1})  # the made-up hero has a root and a head
        shown = self.game.preview(self.spec(look=self.look(item)))
        self.assertEqual({s["part"] for s in shown["swatches"]}, {"add1"})
        with self.assertRaisesRegex(g.CreatorError, "still used by"):
            self.game.import_remove(ident)
        self.game.remove(12000)
        self.game.import_remove(ident)
        self.assertEqual((self.game.imports()["imports"], (self.game.folder / g.IMPORTS).exists()), ([], False))
        with self.assertRaisesRegex(g.CreatorError, "was removed"):
            self.game.save(self.spec(look=self.look(item)))

    def test_fit(self):
        """On a skeleton with arms and legs, every joint lands on the one of the game."""
        found = importer.read({"m.glb": glb()}, "m.glb")
        joints, facing = imports.match(found["joints"], set(range(16)))
        goal = {"Root_M": (0, .57, 0), "Chest_M": (0, .76, .03), "Neck_M": (0, .89, 0), "Head_M": (0, .96, 0)}
        for side, x in (("R", -1), ("L", 1)):
            goal.update({"Shoulder_" + side: (.07 * x, .86, 0), "Elbow_" + side: (.17 * x, .73, 0), "Wrist_" + side: (.26 * x, .6, 0),
                         "Hip_" + side: (.08 * x, .56, 0), "Knee_" + side: (.08 * x, .3, 0), "Ankle_" + side: (.08 * x, .07, 0)})
        target = type("Target", (), {})()
        target.joint_names = list(goal)
        target.joints = {name: (n, n, [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -x, -y, -z, 1]) for n, (name, (x, y, z)) in enumerate(goal.items())}
        model = imports.ImportedModel(dict(found, map=joints, facing=facing), ["a"])
        streams = [bytearray(s) for s in model.streams]
        streams[4], streams[5] = bytearray(), bytearray()
        model.place_on(target, list(range(48)), streams, 0)
        spots = struct.unpack("<144f", streams[0])
        for name, n in joints.items():
            if name != "Root_M":  # the hips decide about that one
                self.assertLess(max(abs(a - b) for a, b in zip(spots[n * 9:n * 9 + 3], goal[name])), 1e-5, name)
            self.assertEqual(streams[5][n * 12], target.joints[name][0])
        self.assertEqual(struct.unpack("<4e", streams[4][:8]), (1, 0, 0, 0))

    def test_accessory(self):
        def stiff(d):
            d["nodes"] = [{"mesh": 0}]
            d["scenes"], d["skins"] = [{"nodes": [0]}], []
            d["meshes"][0]["primitives"][0]["attributes"] = {"POSITION": 0}
        ident = self.bring(glb(stiff))
        self.assertEqual(self.game.imports()["imports"][0]["joints"], [])
        self.game.save(self.spec(look=self.look(self.item(ident, joint="Head_M"), bare=False)))
        made = Model(unpack((self.game.mod / "files/data/model/character/d7cc_12000/RIG_d7cc_12000.nmbm").read_bytes())[1])
        body = made.meshes[0]
        self.assertEqual((body.count, set(body.streams[5][32::4])), (56, {1}))
        spots = struct.unpack("<%df" % (48 * 3), body.streams[0][96:])
        self.assertAlmostEqual(max(max(spots[k::3]) - min(spots[k::3]) for k in range(3)), imports.HEIGHT, 5)

    def test_changes_and_mistakes(self):
        ident = self.bring()
        self.game.import_change(ident, "New", {"Head_M": 3, "Root_M": 0}, 0)
        known = self.game.imports()["imports"][0]
        self.assertEqual((known["name"], known["map"], known["facing"]), ("New", {"Head_M": 3, "Root_M": 0}, 0))
        self.game.preview(self.spec(look=self.look(self.item(ident))))
        for change in ((ident, "", {}, 0), (ident, "x", {"Head_M": 99}, 0), (ident, "x", {"Tail": 1}, 0), (ident, "x", {}, 45),
                       (ident, "x", {"Head_M": True}, 0), (ident, "x", [], 0), (77, "x", {}, 0), ("../1", "x", {}, 0), (ident, "x", {}, False)):
            with self.subTest(change), self.assertRaises((g.CreatorError, AssetError)):
                self.game.import_change(*change)
        for given in (None, [], [{}], [{"name": "a.glb", "data": "?"}], [{"name": "a.txt", "data": ""}], [{"name": 3, "data": ""}],
                      [{"name": "a.zip", "data": "AAAA"}]):
            with self.subTest(given), self.assertRaises((g.CreatorError, AssetError)):
                self.game.import_read(given)
        both = packed({"a.glb": glb(), "b.glb": glb()})
        self.assertEqual(self.read("x.zip", both), {"choose": ["a.glb", "b.glb"]})
        found = self.read("x.zip", both, "b.glb")
        good = self.textures(found)
        for sets in (None, [], [{}], [{"name": "a", "textures": []}], [{"name": "a", "textures": [{**good[0], "width": 7}]}],
                     [{"name": "a", "textures": [{**good[0], "data": "AAAA"}]}], [{"name": "a", "textures": [{**good[0], "mips": 99}]}]):
            with self.subTest(sets), self.assertRaises((g.CreatorError, AssetError)):
                self.game.import_save(found["key"], "x", sets)
        with self.assertRaisesRegex(g.CreatorError, "Choose the model again"):
            self.game.import_save("other", "x", [])
        self.assertEqual(len(self.game.imports()["imports"]), 1)
        for item in ({"from": "import9"}, {"from": "import"}, {"set": -1}, {"set": "0"}, {"pieces": ["b0.99999"]}):
            with self.subTest(item), self.assertRaises(g.CreatorError):
                self.game.save(self.spec(look=self.look({**self.item(ident), **item})))
        path = self.game.folder / g.IMPORTS / str(ident)
        (path / "model.json").write_text("{}")
        self.game._forget(ident)
        self.assertTrue(self.game.imports()["imports"][0]["damaged"])
        with self.assertRaisesRegex(g.CreatorError, "missing or damaged"):
            self.game.save(self.spec(look=self.look({"id": 1, "from": "import1", "pieces": ["b0.0"]})))

    def test_nobody_is_invisible(self):
        entry = self.game.save(self.spec(look=self.look()))
        self.assertFalse(entry["spec"]["look"]["bare"])


del Case
