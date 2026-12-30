"""What a skill script does besides moving the character, by frame: sounds, the background,
the enemies, fades, blur and color filters of the screen, and changes of the camera."""
import re

from . import script
from .script import Name, Table, Unknown

FOREVER = 1 << 30
MAX_EVENTS = 5000
MAX_ENEMIES = 32
MAX_BLURS = 8
FILTERS = (("sepia", "sepia"), ("negaposi", "negative"))
SCENE = re.compile(r"_[1-9]$")
ENEMY = re.compile(r"arg\.(?:target|baseTarget)\.(\d+)$")
# Red, green, blue and how solid it is
COLORS = {"BLACK": (0, 0, 0, 1), "WHITE": (1, 1, 1, 1), "GRAY": (.5, .5, .5, 1), "RED": (1, 0, 0, 1), "GREEN": (0, 1, 0, 1),
          "BLUE": (0, 0, 1, 1), "YELLOW": (1, 1, 0, 1), "CYAN": (0, 1, 1, 1), "MAGENTA": (1, 0, 1, 1),
          "CLEAR": (1, 1, 1, 0), "CLEAR_WHITE": (1, 1, 1, 0), "CLEAR_BLACK": (0, 0, 0, 0)}


class Vector(Unknown):
    def __init__(self, values):
        super().__init__()
        self.values = values
        self.parts = dict(zip("xyz", values))

    def put(self, key, value):
        if key in ("x", "y", "z") and type(value) in (int, float):
            self.values["xyz".index(key)] = self.parts[key] = value


class Fade(Unknown):
    def __init__(self, frames):
        super().__init__()
        self.frames = frames


class Sound(Unknown):
    pass


class Color(Unknown):
    def __init__(self, values):
        super().__init__()
        self.values = values


class Blur(Unknown):
    """An effect over the whole picture. "mix" lays the last picture over the new one, "soft" is an even blur,
    "sepia" and "negative" are color filters."""

    def __init__(self, kind, start, steps):
        super().__init__()
        self.event = {"kind": kind, "start": start, "end": None, "steps": steps}


class Slide:
    """A value that can take some frames to change."""

    def __init__(self, value):
        self.old = self.new = value
        self.start = self.frames = 0

    def at(self, frame):
        part = min(1, (frame - self.start) / self.frames) if self.frames > 0 else 1
        return [a + (b - a) * part for a, b in zip(self.old, self.new)]

    def change(self, frame, value, frames):
        self.old, self.new, self.start, self.frames = self.at(frame), value, frame, frames


class Thing(Unknown):
    """A map or a model that the script puts into the scene. state: how it is now."""

    def __init__(self, kind, source):
        super().__init__()
        self.kind, self.source, self.texture = kind, source, 0
        self.state = {"place": [0, 0, 0], "turn": [0, 0, 0], "size": [1, 1, 1], "shown": True}

    def start(self):
        return [[0, name, value, 0] for name, value in self.state.items()]


class Part:
    """The time from one scene model to the next. A skill can have several scenes."""

    def __init__(self, scene, stage=None):
        self.scene, self.sounds, self.nodes, self.shakes = scene, [], [], []
        self.things = {thing: thing.start() for thing in stage.now.things} if stage else {}
        # What was changed before stays that way.
        self.enemies = {n: [[0, name, value, 0] for name, value in state.items()] for n, state in stage.enemies.items()} if stage else {}
        self.camera = [[0, name, slide.new, 0] for name, slide in stage.camera.items() if any(slide.new)] if stage else []
        self.fades = [[0, "color", stage.color, 0]] if stage else []
        self.blurs, self.numbers = [], {}  # numbers: {enemy: [[frame, percent of the damage, place]]}


def _number(value, default=0.0, low=-1e5, high=1e5):
    return min(max(value, low), high) if type(value) in (int, float) and value == value else default


def _color(value):
    """Red, green, blue and how solid it is, or None."""
    if isinstance(value, Name) and value.label.startswith("COLOR_"):
        value = COLORS.get(value.label[6:])
        return list(value) if value else None
    if type(value) is int:  # alpha, blue, green, red
        return [(value >> n & 255) / 255 for n in (0, 8, 16, 24)]
    return list(value.values) if isinstance(value, Color) else None


def _transform(value):
    """Place, turn, size, color and center of a picture, from TransformMake or a table with these names."""
    out = {"place": [0, 0, 0], "turn": [0, 0, 0], "size": [1, 1, 1], "color": [1, 1, 1, 1], "center": [0, 0, 0]}
    parts = value.values if isinstance(value, Table) else {}
    for key, name in (("pos", "place"), ("rot", "turn"), ("scale", "size"), ("center", "center")):
        if isinstance(parts.get(key), Vector):
            out[name] = [_number(v, d) for v, d in zip(parts[key].values, out[name])]
    out["color"] = _color(parts.get("color")) or out["color"]
    return out


def _vector(value):
    return [_number(v) for v in value.values] if isinstance(value, Vector) else [0, 0, 0]


class Stage:
    def __init__(self, scenes, enemy=None):
        """scenes: {model id or name: model id} of the skill's scenes, enemy: the name of the enemy's class."""
        self.scenes, self.frame, self.events, self.enemy = scenes, 0, 0, enemy
        self.enemies, self.color, self.faded = {}, [0, 0, 0, 0], 0
        self.blurs, self.saved = [], []  # the ones that are on now, and those of the last backup
        self.camera = {"place": Slide([0, 0, 0]), "turn": Slide([0, 0, 0]), "angle": Slide([0]), "zoom": Slide([0])}
        self.parts = [Part(None)]

    @property
    def now(self):
        return self.parts[-1]

    def add(self, where, event):
        self.events += 1
        if self.events > MAX_EVENTS:
            raise script.Stop
        if self.frame < FOREVER:
            where.append(event)

    def host(self, name, given):
        """The game's functions, as far as the preview needs them."""
        for value in () if name.startswith("ModelRe") else given:  # ModelReady, ModelRelease, ModelRemove...
            key = value.label if isinstance(value, Name) else value
            # A plain number can be anything, unless it is where a model belongs.
            if (type(key) is str or type(key) is int and name == "ModelAddModel") and key in self.scenes:
                self.begin(self.scenes[key])
                return Unknown()
        work = getattr(self, "do_" + name, None)
        if not work:
            return Unknown()
        given = given + [None] * 6
        return work(given)

    def begin(self, scene):
        fresh = Part(scene, self)
        if self.now.scene is None:  # also has what the script did before the first scene
            fresh.things, fresh.sounds, fresh.nodes = self.now.things, self.now.sounds, self.now.nodes
            self.parts.pop()
        else:  # what is on goes on, and began that long ago
            self.blurs = [Blur(b.event["kind"], b.event["start"] - self.frame, b.event["steps"]) for b in self.blurs]
        fresh.blurs = [blur.event for blur in self.blurs]
        self.parts.append(fresh)
        self.frame = self.faded = 0
        for slide in self.camera.values():
            slide.change(0, slide.new, 0)

    # time
    def do_ModelFrameWait(self, given):
        if type(given[1]) in (int, float) and 0 <= given[1] < 1e6:
            self.frame = max(self.frame, int(given[1]))
        return Unknown()

    def do_Wait(self, given):
        self.frame += int(_number(given[0], 0, 0))
        return Unknown()

    def do_ModelAnimeEndWait(self, given):
        self.frame = FOREVER
        return Unknown()

    # values
    def do_Vector3Make(self, given):
        return Vector(given[:3])

    def do_FadeMake(self, given):
        return Fade(int(_number(given[0], 0, 0)))

    do_FadeAccelMake = do_FadeEasingMake = do_FadeEasingAccelMake = do_FadeMake

    def do_ColorMake(self, given):
        """(red, green, blue, how solid), each up to 255"""
        return Color([_number(v, 255, 0, 255) / 255 for v in given[:4]])

    def do_UnitGetVoiceID(self, given):
        """Scripts ask this to make room for large enemies."""
        return Name(self.enemy) if self.enemy and self.foe(given[0]) else Unknown()

    # the screen
    def do_ScreenFade(self, given):
        """(layer, color, fade)"""
        color, frames = _color(given[1]), given[2].frames if isinstance(given[2], Fade) else 0
        if color:
            self.color, self.faded = color, self.frame + frames
            self.add(self.now.fades, [self.frame, "color", self.color, frames])
        return Unknown()

    def do_ScreenFadeWait(self, given):
        self.frame = max(self.frame, self.faded)
        return Unknown()

    def do_TransformMake(self, given):
        made = Table()
        made.values.update(zip(("pos", "rot", "scale", "color", "center"), given))
        return made

    def do_PostEffectCreate(self, given):
        """(layer, name of the effect, transform at the start, {transform, frame, fade}...)"""
        name = given[1].label if isinstance(given[1], Name) else given[1]
        name = name.lower() if type(name) is str else ""
        kind = next((kind for part, kind in FILTERS if part in name), None)
        if not kind and "blur" not in name or len(self.blurs) >= MAX_BLURS or self.frame >= FOREVER:
            return Unknown()
        steps = []
        if not kind and "gaussian" not in name:
            steps = [[0, key, value, 0] for key, value in _transform(given[2]).items()]
            for table in given[3:]:
                values = table.list() if isinstance(table, Table) else []
                if values:
                    frame, fade = values[1] if len(values) > 1 else 0, values[2] if len(values) > 2 else None
                    for key, value in _transform(values[0]).items():
                        self.add(steps, [int(_number(frame, 0, 0)), key, value, fade.frames if isinstance(fade, Fade) else 0])
            steps.sort(key=lambda step: step[0])
        blur = Blur(kind or ("mix" if steps else "soft"), self.frame, steps)
        self.blurs.append(blur)
        self.add(self.now.blurs, blur.event)
        return blur

    def end(self, blurs):
        for blur in blurs:
            blur.event["end"] = min(self.frame, FOREVER)
        self.blurs = [blur for blur in self.blurs if blur not in blurs]

    def do_PostEffectPushBackup(self, given):
        self.saved = [blur.event["steps"] for blur in self.blurs]
        return Unknown()

    def do_PostEffectPopBackup(self, given):
        self.end([blur for blur in self.blurs if not any(blur.event["steps"] is steps for steps in self.saved)])
        return Unknown()

    # the camera of the scene
    def slide(self, name, value, fade, more=True):
        slide, frames = self.camera[name], fade.frames if isinstance(fade, Fade) else 0
        if self.frame < FOREVER:
            slide.change(self.frame, [a + b for a, b in zip(slide.at(self.frame), value)] if more else value, frames)
            self.add(self.now.camera, [self.frame, name, slide.new, frames])
        return Unknown()

    def do_CameraAddLocalPos(self, given):
        return self.slide("place", _vector(given[1]), given[2])

    def do_CameraAddLocalRot(self, given):
        return self.slide("turn", _vector(given[1]), given[2])

    def do_CameraAddLocalViewAngle(self, given):
        return self.slide("angle", [_number(given[1])], given[2])

    def do_CameraAddLocalZoom(self, given):
        return self.slide("zoom", [_number(given[1])], given[2])

    def do_CameraResetLocalParam(self, given):
        for name, slide in self.camera.items():
            if any(slide.at(self.frame)):
                self.slide(name, [0] * len(slide.new), given[1], False)
        return Unknown()

    def do_CameraSetVib(self, given):
        """(camera, again and again, {offset, first frame, fade}...)"""
        keys = []
        for row in given[2:]:
            offset, start, fade = (row.list() + [None] * 3)[:3] if isinstance(row, Table) else (None,) * 3
            if isinstance(offset, Vector) and len(keys) < 500:
                keys.append([int(_number(start, 0, 0)), "offset", _vector(offset), fade.frames if isinstance(fade, Fade) else 0])
        self.add(self.now.shakes, [self.frame, given[1] is True, keys])
        return Unknown()

    def do_CameraClearVib(self, given):
        self.add(self.now.shakes, [self.frame, False, []])
        return Unknown()

    # the enemies
    def foe(self, thing):
        """The number of the enemy that a value stands for, or None."""
        found = ENEMY.match(thing.label) if isinstance(thing, Unknown) else None
        return int(found.group(1)) if found else None

    def hit(self, number, name, value, fade=None):
        if number <= MAX_ENEMIES:
            self.enemies.setdefault(number, {"offset": [0, 0, 0], "shown": True})[name] = value
            frames = fade.frames if isinstance(fade, Fade) else 0
            self.add(self.now.enemies.setdefault(number, []), [self.frame, name, value, frames])
        return Unknown()

    def do_ObjectSetTraceOffset(self, given):
        number = self.foe(given[0])
        return self.hit(number, "offset", _vector(given[1]), given[2]) if number and isinstance(given[1], Vector) else Unknown()

    def do_BattlePopupDamage(self, given):
        """(battle, fight, who, where, percent of the damage)"""
        number = self.foe(given[2])
        if number and number <= MAX_ENEMIES:
            # Where the enemy is counts as 0, so what is left is how far away from it the number is.
            self.add(self.now.numbers.setdefault(number, []), [self.frame, _number(given[4], 100, 0, 100), _vector(given[3])])
        return Unknown()

    # the background
    def make(self, kind, source):
        if len(self.now.things) >= 50:
            raise script.Stop
        thing = Thing(kind, source)
        if source is not None:
            self.now.things[thing] = thing.start()
        return thing

    def do_MapCreate(self, given):
        path = next((v for v in given if type(v) is str and v.lower().endswith(".ced")), None)
        return self.make("map", path)

    def do_ModelCreate(self, given):
        value = given[2].label if isinstance(given[2], Name) else given[2]
        return self.make("model", value if type(value) in (int, str) else None)

    def change(self, thing, name, value, fade=None):
        if isinstance(thing, Thing) and thing in self.now.things:
            thing.state[name] = value
            frames = fade.frames if isinstance(fade, Fade) and type(value) is list else 0
            self.add(self.now.things[thing], [self.frame, name, value, frames])
        return Unknown()

    def move(self, given, name):
        if not isinstance(given[0], Thing) or not isinstance(given[1], Vector):
            return Unknown()
        old = given[0].state[name]
        return self.change(given[0], name, [_number(v, o) for v, o in zip(given[1].values, old)], given[2])

    def do_ObjectSetPos(self, given):
        return self.move(given, "place")

    def do_ObjectSetRotate(self, given):
        return self.move(given, "turn")

    def do_ObjectSetScale(self, given):
        return self.move(given, "size")

    def do_ObjectSetVisible(self, given):
        if type(given[1]) is not bool:
            return Unknown()
        number = self.foe(given[0])
        return self.hit(number, "shown", given[1]) if number else self.change(given[0], "shown", given[1])

    def do_ObjectDelete(self, given):
        return self.change(given[0], "shown", False)

    def do_BaseDelete(self, given):
        if isinstance(given[0], Blur):
            # A scene that began since then has its own copy.
            self.end([blur for blur in self.blurs if blur is given[0] or blur.event["steps"] is given[0].event["steps"]])
            return Unknown()
        return self.do_ObjectDelete(given)

    do_MapDelete = do_ModelDelete = do_ObjectDelete

    # The character stands at the start of the scene, not turned.
    def read(self, given, name):
        return Vector(list(given[0].state[name]) if isinstance(given[0], Thing) else [int(name == "size")] * 3)

    def do_ObjectGetPos(self, given):
        return self.read(given, "place")

    def do_ObjectGetRotate(self, given):
        return self.read(given, "turn")

    def do_ObjectGetScale(self, given):
        return self.read(given, "size")

    def do_ModelSetTextureIndex(self, given):
        if isinstance(given[0], Thing) and type(given[2]) is int and 0 <= given[2] < 24:
            given[0].texture = given[2]
        return Unknown()

    def do_ModelSetNodeVisible(self, given):
        """(model, slot, name, shown, full path)"""
        if type(given[3]) is bool and type(given[2]) is str and not isinstance(given[0], Thing):
            path = given[4] if type(given[4]) is str else given[2]
            self.add(self.now.nodes, [self.frame, path, given[3]])
        return Unknown()

    # sound
    def play(self, kind, ids, volume, pitch=1):
        sound = Sound()
        if kind in ("se", "voice"):
            ids = [i for i in ids if type(i) is int and 0 <= i < 1 << 31][:40]
        if ids:
            sound.event = {"frame": self.frame, "kind": kind, "ids": ids, "volume": _number(volume, 1, 0, 10),
                           "pitch": _number(pitch, 1, .1, 8), "later": []}
            self.add(self.now.sounds, sound.event)
        return sound

    def do_SePlay(self, given):
        return self.play("se", given[:1], given[1], given[2])

    def do_VoicePlay(self, given):
        return self.play("voice", given[:1], given[1])

    def do_VoicePlayRandomList(self, given):
        return self.play("voice", given[0].list() if isinstance(given[0], Table) else [], given[1])

    def do_VoicePlayRandom(self, given):
        """(who, kind of line, volume)"""
        kind = "type" if isinstance(given[0], Unknown) and given[0].label in ("arg.actor", "arg.baseActor") else \
            "enemy" if self.foe(given[0]) else None
        return self.play(kind, [given[1].label] if kind and isinstance(given[1], Name) else [], given[2])

    def fade(self, given, volume, fade):
        event = getattr(given[0], "event", None) if isinstance(given[0], Sound) else None
        if event and any(event is known for known in self.now.sounds):
            self.add(event["later"], [self.frame, _number(volume, 1, 0, 10), fade.frames if isinstance(fade, Fade) else 0])
        return Unknown()

    def do_SeSetVolume(self, given):
        return self.fade(given, given[1], given[2])

    def do_SeStop(self, given):
        return self.fade(given, 0, given[1])


def read(data, scenes, wanted, position, targets=1, enemy=None):
    """The part of a script that belongs to one scene, or None.

    scenes: the model rows of all scenes, wanted: the row of the one to show,
    position: which of the skill's scenes that is, targets: how many enemies there are,
    enemy: the name of their class.
    """
    known = {}
    for row in scenes:
        known[row["enumName"]] = known[row["id"]] = row["enumName"]
    stage = Stage(known, enemy)
    if not script.follow(data, stage.host, targets):
        return None
    same = [part for part in stage.parts if part.scene == wanted["enumName"]]
    if not same:  # the variant for another type of body
        plain = SCENE.sub("", wanted["enumName"])
        same = [part for part in stage.parts if part.scene and SCENE.sub("", part.scene) == plain]
    if not same and len(stage.parts) > position:
        same = [stage.parts[position]]
    return same[0] if same else None
