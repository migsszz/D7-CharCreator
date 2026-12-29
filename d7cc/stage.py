"""What a skill script does besides moving the character: sounds and the background, by frame."""
import re

from . import script
from .script import Name, Table, Unknown

FOREVER = 1 << 30
MAX_EVENTS = 5000
SCENE = re.compile(r"_[1-9]$")


class Vector(Unknown):
    def __init__(self, values):
        super().__init__()
        self.values = values
        self.parts = dict(zip("xyz", values))


class Fade(Unknown):
    def __init__(self, frames):
        super().__init__()
        self.frames = frames


class Sound(Unknown):
    pass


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

    def __init__(self, scene, things):
        self.scene, self.sounds, self.nodes = scene, [], []
        self.things = {thing: thing.start() for thing in things}


def _number(value, default=0.0, low=-1e5, high=1e5):
    return min(max(value, low), high) if type(value) in (int, float) and value == value else default


class Stage:
    def __init__(self, scenes):
        """scenes: {model id or name: model id} of the skill's scenes."""
        self.scenes, self.frame, self.events = scenes, 0, 0
        self.parts = [Part(None, ())]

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
        if self.now.scene is None:
            self.now.scene = scene
        else:
            self.parts.append(Part(scene, self.now.things))
        self.frame = 0

    # time
    def do_ModelFrameWait(self, given):
        if type(given[1]) in (int, float) and 0 <= given[1] < 1e6:
            self.frame = max(self.frame, int(given[1]))
        return Unknown()

    def do_ModelAnimeEndWait(self, given):
        self.frame = FOREVER
        return Unknown()

    # values
    def do_Vector3Make(self, given):
        return Vector(given[:3])

    def do_FadeMake(self, given):
        return Fade(int(_number(given[0], 0, 0)))

    do_FadeAccelMake = do_FadeMake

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
        return self.change(given[0], "shown", given[1]) if type(given[1]) is bool else Unknown()

    def do_ObjectDelete(self, given):
        return self.change(given[0], "shown", False)

    do_BaseDelete = do_MapDelete = do_ModelDelete = do_ObjectDelete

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
        ids = [i for i in ids if type(i) is int and 0 <= i < 1 << 31][:40] if kind != "type" else ids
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
        """(who, kind of line, volume). Only the character itself is in the preview."""
        own = isinstance(given[0], Unknown) and given[0].label in ("arg.actor", "arg.baseActor")
        return self.play("type", [given[1].label] if own and isinstance(given[1], Name) else [], given[2])

    def fade(self, given, volume, fade):
        event = getattr(given[0], "event", None) if isinstance(given[0], Sound) else None
        if event and any(event is known for known in self.now.sounds):
            self.add(event["later"], [self.frame, _number(volume, 1, 0, 10), fade.frames if isinstance(fade, Fade) else 0])
        return Unknown()

    def do_SeSetVolume(self, given):
        return self.fade(given, given[1], given[2])

    def do_SeStop(self, given):
        return self.fade(given, 0, given[1])


def read(data, scenes, wanted, position):
    """The part of a script that belongs to one scene, or None.

    scenes: the model rows of all scenes, wanted: the row of the one to show,
    position: which of the skill's scenes that is.
    """
    known = {}
    for row in scenes:
        known[row["enumName"]] = known[row["id"]] = row["enumName"]
    stage = Stage(known)
    if not script.follow(data, stage.host):
        return None
    same = [part for part in stage.parts if part.scene == wanted["enumName"]]
    if not same:  # the variant for another type of body
        plain = SCENE.sub("", wanted["enumName"])
        same = [part for part in stage.parts if part.scene and SCENE.sub("", part.scene) == plain]
    if not same and len(stage.parts) > position:
        same = [stage.parts[position]]
    return same[0] if same else None
