"""Builds a tiny made-up game folder. No real game data is used in the tests."""
import struct
from array import array
from pathlib import Path

from d7cc import game as g
from d7cc import tables as t
from d7cc import texture as x
from d7cc.archive import pack
from d7cc.model import Mesh, Model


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


FOLDER = "data/model/character/hero/"


def model(ident, colors, name="hero"):
    files = [["%s_%s_%d.nltx" % (name, part, i) if i < colors else "" for i in range(24)] for part in ("other", "base")]
    info = b"".join(text(FOLDER) + i32(0, 0) + b"".join(map(text, f)) for f in files)
    return (i32(ident) + text("MODEL") + text("") + text(FOLDER + name + ".nmbm") + text(FOLDER + name + ".nmbs") + i32(2, 110, 0)
            + i32(0) + i32(0) + i32(2) + info + i32(*[0] * 28))


# ---- a made-up model: a body and hair square in one mesh, a face square in another

def matrix(x=0, y=0, z=0):
    return struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1)


def chunk(name, body):
    size = 32 + len(body) + -len(body) % 16
    return name + struct.pack("<IQIIII", 0, size, 32, len(body), 0, 0) + body.ljust(size - 32, b"\0")


def nodes(joints):
    """joints: (name, parent node, head height)."""
    records, strings = [], b""
    size = 32 + 224 * len(joints)
    for n, (name, parent, height) in enumerate(joints):
        at = 32 + 224 * n
        records.append(((struct.pack("<HHi2i", n, 0x800, size + len(strings) - at, n, parent)).ljust(32, b"\0")
                        + struct.pack("<14f", 1, 1, 1, 0, 0, 0, 1, 0, height if parent <= 0 else 0, 0, 0, 0, 0, 1)).ljust(160, b"\0")
                       + matrix(0, -height, 0))
        strings += name.encode() + b"\0"
    return struct.pack("<5I2H2I", 0, 32, 3, 0, 160, len(joints), len(joints), 32, 160) + b"".join(records) + strings


def square(corners, uvs, bone):
    """Four vertices and two triangles."""
    return [struct.pack("<3f", *c) for c in corners], [struct.pack("<2e", *u) for u in uvs], bone


def mesh(squares, shapes, kind=0x3B):
    spots = b"".join(c for s in squares for c in s[0])
    uvs = b"".join(u for s in squares for u in s[1])
    bones = b"".join(bytes([s[2], 0, 0, 0]) * 4 for s in squares)
    count = 4 * len(squares)
    colors = b"\xff" * 4 * count if kind == 0x3B else b""
    streams = [spots, colors, struct.pack("<3f", 0, 0, 1) * count, uvs, struct.pack("<4e", 1, 0, 0, 0) * count, bones]
    return Mesh(streams, shapes, struct.pack("<I6f3If", 2, *[0] * 10), kind)


def nmb(name, height, shape_names=("BS_Close", "Look_Up"), hair_joint="Hair1", kind=0x3B):
    out = Model.__new__(Model)
    out.data = b"NMB\0" + bytes(28)
    material = lambda part: {"name": ("M_%s_%s" % (name, part)).encode(), "flags": 549, "kind": 59,
                             "technique": b"T", "params": [(7, b"p_color", struct.pack("<3f", 1, 1, 1)),
                                                           (10, b"Sampler", ("%s_%s_0.nltx" % (name, part)).encode())]}
    out.materials = [material("other"), material("base")]
    quad = [0, 1, 2, 2, 1, 3]
    flat = lambda y, u: ([(0, y, 0), (1, y, 0), (0, y + 1, 0), (1, y + 1, 0)], [(u, 0), (u + .49, 0), (u, 1), (u + .49, 1)])
    moved = [[(0, struct.pack("<9f", 0, n + 1, *[0] * 7))] for n in range(len(shape_names))]
    out.meshes = [mesh([square(*flat(0, 0), 0), square(*flat(height, .5), 2)], [[] for _ in shape_names], kind),
                  mesh([square(*flat(height, 0), 1)], moved, kind)]
    out.indices = [array("H", quad + [i + 4 for i in quad]), array("H", quad)]
    out.draws = [(0, 3, 0, 12, 0), (1, 4, 1, 6, 0)]
    out.mesh_draws = [(0, 1), (1, 1)]
    out.shape_names = [(bytes(8), b"BlendShape")] + [(bytes(8), n.encode()) for n in shape_names]
    out.shape_ids = list(range(1, len(shape_names) + 1))
    joints = [("Root", -1, 0), ("Head_M", 0, height), (hair_joint, 1, height)]
    out.chunks = [(n, chunk(n, body)) for n, body in ((b"INFO", bytes(16)), (b"MATE", b""), (b"CLUS", b""),
                                                      (b"MESH", b""), (b"NODE", nodes(joints)), (b"EOFC", b""))]
    out.tail = b""
    return out.write()


def effect_model(more=()):
    """A skill scene: a glow that belongs to a node, a solid prop, a stand-in for the ground, and one lost texture."""
    out = Model.__new__(Model)
    out.data = b"NMB\0" + bytes(28)
    material = lambda name, technique, file, clear=0.0: {
        "name": name, "flags": 5, "kind": 19, "technique": technique,
        "params": [(5, b"p_transparency", struct.pack("<f", clear)), (6, b"p_uvOffset", struct.pack("<2f", 0, .25)),
                   (7, b"p_surfaceColor", struct.pack("<3f", 1, .5, 0)), (10, b"AlbedoSampler", file)]}
    out.materials = [material(b"M_glow", b"TECHNIQUE_ADD_DISABLE_FACE_CULLING", b"common\\Glow.nltx", 1.0),
                     material(b"M_prop", b"TECHNIQUE_OPACITY_WITH_OUTLINE", b"..\\act\\common\\glow.nltx"),
                     material(b"M_ground", b"TECHNIQUE_OPACITY", b"common\\T_000000_Default_Ground01_D.nltx"),
                     material(b"M_lost", b"TECHNIQUE_BLEND", b"common\\lost.nltx")]
    spots = struct.pack("<12f", 0, 0, 0, 2, 0, 0, 0, 2, 0, 2, 2, 0)
    uvs = struct.pack("<8e", 0, 0, 1, 0, 0, 1, 1, 1)
    info = struct.pack("<I6f4I", 2, 0, 0, 0, 2, 2, 0, 0, 0, 0, 0)
    plain = Mesh([spots, b"", b"", uvs, b"", b""], [], info, 0x11)
    full = Mesh([spots, b"\x80" * 16, struct.pack("<3f", 0, 0, 1) * 4, uvs, b"", b""], [], info, 0x1B)
    out.meshes = [plain, full, plain, plain]
    out.indices = [array("H", [0, 1, 2, 2, 1, 3])] * 4
    out.draws = [(n, n and 2, n, 6, 0) for n in range(4)]
    out.mesh_draws = [(n, 1) for n in range(4)]
    out.shape_names, out.shape_ids = [], []
    joints = [("Effect_Group", -1, 0), ("Root", 0, 0), ("Prop", 1, 0)] + list(more)
    out.chunks = [(n, chunk(n, body)) for n, body in ((b"INFO", bytes(16)), (b"MATE", b""), (b"CLUS", b""),
                                                      (b"MESH", b""), (b"NODE", nodes(joints)), (b"EOFC", b""))]
    out.tail = b""
    return out.write()


def nmbs(rows):
    """rows: (move number, first frame, file name)."""
    records, strings = b"", b"./rig.nmbm\0"
    for number, first, name in rows:
        records += struct.pack("<6I", number, first, len(strings), 1, 0, 0)
        strings += name.encode() + b"\0"
    names = 52 + len(records)
    head = struct.pack("<9I", len(rows), 0, 0, names - 24, 0, 0, 0, 0, 0)[:20]
    return b"NMBS" + bytes(28) + head + records + strings


def nmba(tracks, faces=(), frames=3, camera=None, changes=None):
    """tracks: node path -> {channel: [(x, y, z)]}. faces: (shape, [strength]). camera: [height of view].
    changes: material -> {shader value: [number]}."""
    records = b""
    for n, (node, channels) in enumerate(tracks.items()):
        body = b""
        for k, (channel, keys) in enumerate(channels.items()):
            size = 12 + 20 * len(keys)
            body += struct.pack("<I2HI", size if k < len(channels) - 1 else 0, channel, len(keys), 0)
            body += b"".join(struct.pack("<I4f", 2, *key, 1) for key in keys)
        short = 32 + len(body) + node.rfind("|") + 1
        records += struct.pack("<8I", n, 0, 0, 0, short, 32 + len(body), n,
                               32 + len(body) + len(node) + 1 if n < len(tracks) - 1 else 0) \
            + body + node.encode() + b"\0"
    out = chunk(b"TIME", struct.pack("<5f4I", 0, frames - 1, 0, frames - 1, 60, frames, 0, 0, 0)
                + struct.pack("<%df" % frames, *range(frames)))
    out += chunk(b"TRSA", struct.pack("<7I", 0, 28, 3, 3, 32, len(tracks), 12) + records)
    shapes, strings = b"", b""
    for name, keys in faces:
        shapes += struct.pack("<I2H2I", 0, 1, len(keys), 0, len(strings)) + b"".join(struct.pack("<If", 11, k) for k in keys)
        strings += name.encode() + b"\0"
    if faces:
        out += chunk(b"BLSA", struct.pack("<7I", 0, 28, 1, 1, len(shapes), 16, len(faces)) + shapes + strings)
    if camera:
        track = struct.pack("<I2HI", 0, 0, len(camera), 0) + b"".join(struct.pack("<If", 2, v) for v in camera)
        out += chunk(b"CAMA", struct.pack("<7I3I", 0, 28, 1, 1, 12, 1, 12, 0, 12 + len(track), 0) + track + b"Camera01\0")
    if changes:
        d = b""
        for n, (name, values) in enumerate(changes.items()):
            sizes = [12 + 8 * len(keys) for keys in values.values()]
            strings, body = name.encode() + b"\0", b""
            for k, (value, keys) in enumerate(values.items()):
                body += struct.pack("<2I2H", sizes[k] if k < len(sizes) - 1 else 0, 12 + sum(sizes) + len(strings), 256, len(keys))
                body += b"".join(struct.pack("<If", 2, key) for key in keys)
                strings += value.encode() + b"\0"
            size = 12 + len(body) + len(strings)
            d += struct.pack("<3I", n, 12 + len(body), size if n < len(changes) - 1 else 0) + body + strings
        out += chunk(b"SHDA", struct.pack("<7I", 0, 28, 1, 1, 12, len(changes), 12) + d)
    return b"NMA\0" + bytes(28) + out + chunk(b"EOFC", b"") + bytes(96)


def battle_map():
    """Two cells of ground with a step between them, a hole, a wall, and a prop that is there twice and one that is lost."""
    texts = b"\0artwork\\act\\common\\glow.tga\0artwork\\act\\FIRE_0301.nma\0artwork\\lost.nma\0"
    glow, prop, lost = (texts.index(part) for part in (b"artwork\\act\\common", b"artwork\\act\\FIRE", b"artwork\\lost"))
    cell = lambda z, x, high, change, top: struct.pack("<IhHHh", 1, high, 0, 0, change) \
        + bytes((z, x, 255, top, 255, 0, 0, 255, 0, 0, 255, 0, 0, 255)) + bytes(14)
    piece = lambda file, x: struct.pack("<3I6fI3f7I3f5I", 1, 0, 0, x, 0, 0, 0, 90, 0, 0, 1, .5, .25, 0, file, *[0] * 5, 2, 2, 2, *[0] * 5)
    parts = [(b"TIMELINE", 1, bytes(28)), (b"MATERIAL", 1, struct.pack("<4I", 1, 0, glow, 0) + bytes(76)), (b"POST_CC", 2, struct.pack("<5I9f", 1, 0, 0, 2, 1, 1, 1.5, 1, .1, 0, 0, 1, .5, 1) + struct.pack("<5I9f", 1, 0, 0, 9, 0, *[1] * 9)),
             (b"POSTFOG", 1, struct.pack("<5I12f", 1, 0, 0, 4, 1, 3, 1, .5, .75, .5, .25, 10, 30, 1, 0, 0, 1)),
             (b"LIGHTAMB", 1, struct.pack("<3I10f", 1, 0, 0, 0, 0, 0, 0, 0, 0, .25, .5, 1, 2)),
             (b"LIGHTDIR", 1, struct.pack("<3I10fI", 1, 0, 0, 0, 9, 0, 90, 0, 0, 1, 1, .5, 4, 1)),
             (b"LIGHTPOT", 1, struct.pack("<3I11f", 1, 0, 0, 1, 2, 3, 0, 0, 0, 0, 0, 1, 100, 5)),
             (b"LIGHTSPT", 1, struct.pack("<3I11f", 1, 0, 0, 1, 2, 3, 90, 0, 0, 1, 0, 0, 200, 90)),
             (b"SHDPARAM", 0, b"what comes next is new"), (b"NEWTHING", 1, bytes(20)),
             (b"PRIMPLAN", 1, struct.pack("<3I8fI4f3f3I", 1, 0, 0, 0, 1, 0, -90, 0, 180, 4, 2, 0, 1, .5, .5, .5, 4, 1, 2, 0, 0, 0)),
             (b"PRIMBOX", 1, bytes(99)), (b"MODEL3D", 3, piece(prop, 1) + piece(prop, 2) + piece(lost, 3)),
             (b"DIS6GND", 3, cell(0, 0, 30, -10, 0) + cell(0, 1, 10, 0, 0) + cell(0, 2, 10, 0, 255)), (b"STRBUFFS", len(texts), texts)]
    return b"DISGAEA6MAPVER10" + b"".join(name.ljust(8, b"\0") + i32(count) + body for name, count, body in parts)


def sound(body=b"OggS made up", kind=7):
    return struct.pack("<6I", kind, len(body), 48000, 0, 0, 0) + body


SCRIPT = b"""--[[ made up ]]
local MODEL_ANIME_ACT_FIRE_0301 = 904
local module = {}
local function Safe(actor, names)
  for i = 1, #names do
    local t = rawget(_G, names[i])
    if t ~= nil then VoicePlayRandom(actor, t, 1) return end
  end
end
function module.main(arg, waitArg)
  local map = MapCreate("Map", RENDER_STEP_3D, "data/act/test.ced")
  ModelReady(MODEL_ANIME_ACT_FIRE_0301)
  local sky = ModelCreate("sphere", RENDER_STEP_3D, MODEL_SPHERE_SKY)
  ModelSetTextureIndex(sky, 0, 1)
  ModelAddModel(arg.actor, MODEL_SLOT_ACT, "Fire", 0, MODEL_ANIME_ACT_FIRE_0301)
  local pos = ObjectGetPos(arg.actor)
  ObjectSetPos(map, Vector3Make(pos.x - 7.5, pos.y - 1, pos.z), FadeMake(0))
  ModelSetNodeVisible(arg.actor, MODEL_SLOT_ACT, "Prop", false, "Effect_Group|Root|Prop")
  if UnitGetVoiceID(arg.baseTarget[1]) == CHARA_CLASS_BAAL then
    SePlay(9, 1, 1)
  else
    local humming = SePlay(5, 0.5, 1.25)
    ModelFrameWait(arg.actor, 2)
    SeSetVolume(humming, 0, FadeMake(30))
  end
  VoicePlayRandomList({7, 8}, 1.5)
  for i = 1, #arg.target do VoicePlayRandom(arg.target[i], VOICE_TYPE_DAMAGE, 1) end
  Safe(arg.actor, {"VOICE_TYPE_ATTACK1", "VOICE_TYPE_ATTACK2"})
  ObjectSetPos(map, Vector3Make(0, 0, 4), FadeMake(10))
  ModelAnimeEndWait(arg.actor)
  SePlay(5, 1, 1)
end
return module
"""

# A scene with places for two enemies
STORM = b"""local module = {}
function module.main(arg, waitArg)
  ScreenFade(RENDER_STEP_PRIMAL, COLOR_BLACK, FadeMake(10))
  ScreenFadeWait()
  ModelAddModel(arg.actor, MODEL_SLOT_ACT, "Storm", 0, MODEL_ANIME_ACT_STORM_0201)
  ScreenFade(RENDER_STEP_PRIMAL, COLOR_CLEAR_BLACK, FadeMake(4))
  local camera = CameraGet("Main")
  CameraAddLocalPos(camera, Vector3Make(0, 2, 0), FadeMake(4))
  ScreenFadeWait()
  PostEffectPushBackup(POST_EFFECT_BACKUP)
  local zoom = TransformMake(Vector3Make(960, 540, 0), Vector3Make(0, 0, 0), Vector3Make(1.1, 1.1, 1), ColorMake(255, 255, 255, 51), Vector3Make(960, 540, 0))
  local blur = PostEffectCreate(RENDER_STEP_PRIMAL, "CPostEffect_Blur", zoom, {{color = 0xff0000ff}, 2, FadeMake(3)})
  PostEffectCreate(RENDER_STEP_PRIMAL, "CPostEffect_GaussianBlur")
  PostEffectCreate(RENDER_STEP_PRIMAL, "CPostEffect_Sepia")
  SePlay(5, 1, 1)
  CameraAddLocalPos(camera, Vector3Make(1, 0, 0), FadeMake(0))
  CameraAddLocalViewAngle(camera, -5, FadeMake(2))
  CameraSetVib(camera, true, {Vector3Make(0, 1, 0), 0, FadeMake(2)}, {Vector3Make(0, 0, 0), 2, FadeMake(2)})
  for i = 1, #arg.target do
    if UnitGetVoiceID(arg.baseTarget[i]) == CHARA_CLASS_BIG then
      ObjectSetTraceOffset(arg.target[i], Vector3Make(0, -i, 0), FadeMake(3))
    end
  end
  if arg.target[2] ~= nil then ObjectSetVisible(arg.target[2], false) end
  Wait(2)
  VoicePlayRandom(arg.baseTarget[1], VOICE_TYPE_DAMAGE, 1)
  BattlePopupDamage(arg.battleInfo, arg.combatInfo, arg.baseTarget[1], ObjectGetPos(arg.baseTarget[1]), 30)
  local above = ObjectGetPos(arg.baseTarget[1])
  above.y = above.y + 2
  BattlePopupDamage(arg.battleInfo, arg.combatInfo, arg.baseTarget[1], above, 100)
  CameraResetLocalParam(camera, FadeMake(0))
  CameraClearVib(camera)
  BaseDelete(blur)
  PostEffectPopBackup(POST_EFFECT_BACKUP)
  ScreenFade(RENDER_STEP_PRIMAL, 0x80ff0000, FadeMake(0))
  ScreenFade(RENDER_STEP_PRIMAL, ColorMake(255, 0, 51, 255), FadeMake(1))
  ScreenFade(RENDER_STEP_PRIMAL, Mystery(), FadeMake(1))
  ModelAnimeEndWait(arg.actor)
  ScreenFade(RENDER_STEP_PRIMAL, COLOR_BLACK, FadeMake(10))
end
return module
"""

RED, BLUE, SKIN = 0xF800, 0x001F, 0xFF38


def paint(left, right):
    """A 32x32 texture with one color on each half, as a game file."""
    data, size = b"", 32
    for _ in range(6):
        blocks = max(1, size // 4)
        for _y in range(blocks):
            for bx in range(blocks):
                color = left if bx < max(1, blocks // 2) else right
                data += struct.pack("<HHI", color, color, 0)
        size //= 2
    body = pack(data, 9)
    return x._header(x.BC1, False, 32, 32, 6, len(data), len(body)) + body


def wrapped(data):
    return b"\1\0\0\0\xff\xff\xff\xff\x0c\0\0\0" + pack(data, 9)


def assets():
    """Game files: the hero's (red coat, blue hair) and the mage's (the other way round)."""
    out = {FOLDER + "hero.nmbm": wrapped(nmb("hero", 2)),
           FOLDER + "mage.nmbm": wrapped(nmb("mage", 5, ("Look_Up", "BS_Extra"), "MageHair", 0x33))}
    walk = nmba({"Root": {14: [(1, 1, 1)], 16: [(0, 0, 0), (0, 1, 0), (0, 2, 0)]}, "Other": {15: [(0, 0, 0)]},
                 "Head_M": {15: [(0, 0, 1.5)]}}, [("Look_Up", [0, .5, 1]), ("BS_Unknown", [1])])
    out.update({FOLDER + "hero.nmbs": wrapped(nmbs([(0, 0, "./Move/ANM_01_000000_Stand.nmba"), (105, 1, "./Move/walk.nmba"),
                                                    (10000, 0, "./Move/walk.nmba"), (20000, 0, "./Move/gone.nmba"),
                                                    (40000, 0, "./Move/walk.nmba"), (50800, 0, "./Move/ANM_01_050800_PointA.nmba")])),
                FOLDER + "Move/ANM_01_000000_Stand.nmba": wrapped(walk[:-168]), FOLDER + "Move/walk.nmba": wrapped(walk),
                FOLDER + "Move/ANM_01_050800_PointA.nmba": wrapped(walk)})
    # A scene with a copy of the character. The copy must not move the character.
    turn = {15: [(0, .5, 0)], 16: [(0, 0, 5), (0, 0, 6), (0, 0, 7)]}
    act_scene = nmba({"Camera01": turn, "Effect_Group|Root|Head_M": {15: [(9, 9, 9)]}, "Root|Head_M": {15: [(1, 0, 0)]},
                      "Effect_Group|Hair1": {15: [(8, 8, 8)]}, "Root": {16: [(0, 0, 1), (0, 0, 2), (0, 0, 3)]}},
                     [("BS_Close", [1])], camera=[30, 40, 50])
    out.update({"data/act/%s.nmba" % n: wrapped(act_scene) for n in ("HERO_0101", "SWORD_0101_1", "SWORD_0101_2")})
    out["data/act/FIRE_0301.nmba"] = wrapped(nmba(
        {"Camera01": turn, "Effect_Group|Root": {15: [(1, 0, 0)], 18: [(1, 0, 0), (0, 0, 0), (1, 0, 0)]}, "Effect_Group|Root|Prop": {18: [(1, 0, 0)]}},
        camera=[30], changes={"M_glow": {"p_transparency": [1, .5, 0], "p_uvOffset-1": [.25]}, "M_unknown": {"p_transparency": [0]}}))
    out["data/act/FIRE_0301.nmbm"] = wrapped(effect_model())
    out["data/act/common/glow.nltx"] = paint(RED, BLUE)
    out["data/script/act_hero_01.lua"] = (b"-- not MODEL_ANIME_ACT_FIRE_0301\nlocal MODEL_ANIME_ACT_HERO_0101 = 901\n"
                                          b"ModelReady(MODEL_ANIME_ACT_HERO_0101)")
    out["data/script/act_sword_01.lub"] = b"\x1bLua\x51\x04\x1dMODEL_ANIME_ACT_SWORD_0101_1\0\x04\x1dMODEL_ANIME_ACT_SWORD_0101_2\0"
    out["data/script/act_glow_03.lua"] = SCRIPT
    out["data/script/act_storm_02.lua"] = STORM
    out["data/act/STORM_0201.nmbm"] = wrapped(effect_model([
        ("Target02", 0, 0), ("ActTarget", 3, 0), ("Target01", 0, 0), ("ActTarget", 5, 0), ("SeqTarget", 6, 0)]))
    out["data/act/STORM_0201.nmba"] = wrapped(nmba({
        "Camera01": turn, "Effect_Group|Target01|ActTarget": {16: [(0, 0, 5)]},
        "Effect_Group|Target01|ActTarget|SeqTarget": {16: [(0, 0, 0), (0, .01, 0), (0, .01, 0)]}}, camera=[30]))
    out["data/act/test.ced"] = battle_map()
    out["data/act/sky/two.nltx"] = paint(BLUE, BLUE)
    out["data/se/five.nlsd"] = out["data/voice/jp/00000008.nlsd"] = out["data/voice/en/00000020.nlsd"] = \
        out["data/voice/en/00000023.nlsd"] = sound()
    for name, coat, hair in (("hero", RED, BLUE), ("mage", BLUE, RED)):
        for n in range(4):
            out[FOLDER + "%s_other_%d.nltx" % (name, n)] = paint(coat, hair)
            out[FOLDER + "%s_base_%d.nltx" % (name, n)] = paint(SKIN, SKIN)
    return out


def archive(files):
    names, index, data = b"", b"", b""
    start = 40 + 48 * len(files)
    total = sum(len(n) + 1 for n in files)
    for name, content in files.items():
        index += struct.pack("<6Q", 1, len(names), len(content), len(content), start + total + len(data), 0)
        names += name.encode() + b"\0"
        data += content
    return b"FAFULLFS" + struct.pack("<4Q", len(files), start, total, 40) + index + names + data


def modelinfo(ident):
    value = text("p_depth") + i32(0) + i32(1) + struct.pack("<f", 0.1)
    return (i32(ident, -1) + text("0") + text("hero") + i32(2) + text("") + struct.pack("<f", 1.5)
            + i32(1) + i32(1) + i32(1) + text("Eyebrow") + i32(1) + value
            + struct.pack("<4f", 0, 0, 0, 24) + i32(0) + text("Weapon1_R") + i32(1, 1) + struct.pack("<f", 1)
            + i32(0, 0, 0, 0))


def evility(ident, name, help_text="", enemy=0, value=25):
    effect = i32(1, 0, 0) + i32(1) + struct.pack("<d", value) + struct.pack("<f", 3) + i32(0, 0) \
        + i32(1) + i32(1, 1) + struct.pack("<f", 2) + i32(0)
    return (i32(ident) + text("EV") + loc(name) + loc(help_text) + i32(0, 0, 2, 0, 0, 0, enemy, 0, 0)
            + i32(0, 0, 0) + i32(1) + effect + i32(0, 0, 0))


def act(ident, name, *scripts, kind=0, element=-2):
    return (i32(ident) + text("ACT") + i32(0) + loc(name) + loc("Hits <b>hard</b>") + i32(941, 1, len(scripts), 2, 0, kind, 0, element, 0)
            + b"".join(text(s) + text("main") for s in scripts) + i32(3))


def scene(ident, name):
    """A model row for a skill scene."""
    return (i32(ident) + text("MODEL_ANIME_ACT_" + name) + text("") + text("data/act/%s.nmbm" % name)
            + text("data/act/%s.nmba" % name) + i32(1, 100, 0) + i32(0) + i32(0) + i32(0) + i32(*[0] * 28))


def sky(ident):
    row = text("data/act/FIRE_0301.nmbm") + text("") + i32(1, 100, 0) + i32(0) + i32(0) + i32(1)
    return (i32(ident) + text("MODEL_SPHERE_SKY") + text("") + row + text("data/act/sky/") + i32(0, 0)
            + b"".join(map(text, ["one.nltx", "two.nltx"] + [""] * 22)) + i32(*[0] * 28))


def voice(ident, who, *types):
    return (i32(ident) + text("VOICE") + i32(0, 0, 0, who, 50, 80, 1, 0) + i32(*(int(n in types) for n in range(42)))
            + i32(0, 0) + text("Hey!"))


HERO = dict(ID=10, enumName="CHARA_HERO", name="Hero", tribalName="Brave", refID=1, classID=10,
            jobID=17, width=0.8, baseHP=30, baseSP=20, attributeRate=[0, 25, -50, 0], moveRange=5,
            jump=20, attackRange=1, modelID=100, helpID=10, uniqueEvilityID=1, feature=[88, 3],
            evility=[{"ID": 2, "learnLv": 1}], act=[{"ID": 500, "learnLv": 1}, {"ID": 500, "learnLv": 9}],
            personal=[0], version=100)
MAGE = dict(HERO, ID=1011, enumName="CHARA_MAGE", name="Mage", classID=1010, helpID=1010, feature=[3],
            evility=[{"ID": 0, "learnLv": 0}], act=[{"ID": 501, "learnLv": 1}], colorID=2, jobRank=0,
            charaRank=1, personal=[1010, 1011], uniqueEvilityID=3, modelID=101, voiceID=33, makaiJingiID=1, talkID=123000101,
            height=1.5, normalAttack=7)

INI = ("; settings\r\n[Recruit]\r\n; caf\xe9\r\n1200=10,max\r\n;1210=11,max\r\n\r\n"
       "; next section\r\n[Other]\r\n1910=5\r\n")


def tables(extra_characters=()):
    klass = lambda i, ev, tag="C": fields(t.CHARACLASS, dict(ID=i, enumName=tag, name="c", refId=-1, charaId=i,
                                                    equipId=[1, 2, 0, 0], evility=ev))
    help_row = lambda i: i32(i, i, 0) + loc("Brave") + i32(3) + loc("One.") + loc("Two.") + loc("") + i32(0, 0, 0, 0)
    return {
        "character": table([fields(t.CHARACTER, c) for c in (HERO, MAGE) + tuple(extra_characters)]),
        "characlass": table([klass(10, [{"ID": 2, "learnLv": 77}]), klass(1010, [{"ID": 2, "learnLv": 50}]),
                             klass(33, [], "CHARA_CLASS_BIG")]),
        "charahelp": table([help_row(10), help_row(1010)]),
        "model": table([model(100, 4), model(101, 4, "mage"), scene(900, "HERO_0101"), scene(901, "HERO_0101"),
                        scene(902, "SWORD_0101_1"), scene(903, "SWORD_0101_2"), scene(904, "FIRE_0301"), scene(905, "STORM_0201"), sky(910)]),
        "modelinfo": table([modelinfo(100), modelinfo(101)]),
        "modelsequence": table([i32(100, *[0] * 4, 0, 105, 10000, *[0] * 17)]),
        "evility": table([evility(1, "Main"), evility(2, "Boost", "Gain <effect 1 1>%, up to <maxValue 1> (<cond 1 1 1>)."),
                          evility(3, "Magic"), evility(4, "Boss only", enemy=1)]),
        "act": table([act(500, "Slash", "act_hero_01", "act_hero_01_omit"), act(501, "Fire", "act_fire_03"),
                      act(502, "Unused", "act_sword_01"), act(503, "Glow", "act_glow_03"),
                      act(504, "Storm", "act_storm_02", element=1)]),
        "se": table([i32(5) + text("SE_5") + i32(0, 0, 0, 0) + text("five.nlsd") + text("data/se/") + i32(100, 0, 0)]),
        "voice": table([voice(7, 1), voice(8, 1), voice(20, 33, 0, 41), voice(21, 33, 0), voice(22, 1, 0), voice(23, 33, 18)]),
        "voicetype": table([i32(0) + text("VOICE_TYPE_ATTACK1") + text("") + i32(0), i32(1) + text("VOICE_TYPE_ATTACK2") + text(""),
                            i32(18) + text("VOICE_TYPE_DAMAGE") + text("")]),
        "makaijingi": table([i32(n) + text("JINGI") + text("") + loc(effect) + loc("Hit things") + i32(6000 + n, skill, 40 + n, 1, 2000, 0, 0, 0, 0)
                             for n, effect, skill in ((1, "ATK +100%", 500), (2, "DEF +50%", 502))]),
        "item": table([i32(41) + text("ITEM") + i32(-1) + text("") + loc("Big Axe") + i32(1, 2, 3)]),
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
    # Half of the files come from the game's archive, half from a mod.
    files = assets()
    loose = {n: d for n, d in files.items() if "mage" in n}
    (folder / "data.dat").write_bytes(archive({n: d for n, d in files.items() if n not in loose}))
    for name, data in loose.items():
        path = folder / "mods/overlord_edition/files" / name.replace("mage_other", "Mage_Other")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (folder / g.INI).write_bytes(INI.encode("latin-1"))
    (folder / g.ENABLED).write_bytes(b"# list\r\noverlord_edition")
    return folder
