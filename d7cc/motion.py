"""Animations: which moves a model has (NMBS files) and their keys (NMBA files).

Both start with a 32 byte header like models do.
NMBS: rows of move number, first frame, file name.
NMBA: chunks like in models.
  TIME  the frames: 5 floats (the last is the frames per second), then their number
  TRSA  per node of the skeleton a list of tracks: 14 scale, 15 rotation, 16 place
  BLSA  per face shape one track with its strength
A track has one key, or one per frame. Rotations are angles around x, then y, then z,
on top of the direction the joint has in the skeleton.
"""
import base64
import posixpath
import re
import struct

from .archive import DAMAGE, AssetError, unpack

CHANNELS = {14: 0, 15: 1, 16: 2}
MAX_FRAMES = 20000
UNKNOWN = "this animation has a layout the tool does not know"
# Hand poses that the game lays over other moves. Alone they show nothing.
HOLDS = range(40000, 50000)
NAMES = {0: "Stand", 10000: "Walk", 10100: "Dash", 10200: "Jump", 10300: "Walk while lifting",
         20000: "Attack: fist", 20100: "Attack: sword", 20200: "Attack: spear", 20201: "Attack: spear 2",
         20202: "Attack: spear 3", 20300: "Attack: bow", 20400: "Attack: gun", 20401: "Attack: gun 2",
         20500: "Attack: axe", 20600: "Magic", 20700: "Attack: giant", 30000: "Damage", 30100: "Level up",
         30200: "Lift", 30400: "Damage while lifting"}


def _text(data, at):
    end = data.find(b"\0", at)
    if at < 0 or end < 0:
        raise AssetError(UNKNOWN)
    return data[at:end].decode("utf-8", "replace")


def read_list(data):
    """[(move number, first frame, file name)] of an NMBS file."""
    try:
        if data[:4] != b"NMBS":
            raise AssetError("not a list of moves")
        count, names = struct.unpack_from("<I", data, 32)[0], struct.unpack_from("<I", data, 44)[0] + 24
        out = []
        for n in range(count):
            number, first, name = struct.unpack_from("<3I", data, 52 + 24 * n)
            out.append((number, first, _text(data, names + name)))
        return out
    except DAMAGE:
        raise AssetError("the list of moves has a layout the tool does not know") from None


def _label(number, name):
    if number in NAMES:
        return NAMES[number]
    stem = re.sub(r"^anm_[^_]*_\d*_?", "", name.rsplit("/", 1)[-1].rsplit(".", 1)[0], flags=re.I)
    stem = re.sub(r"_D\d+$", "", stem)  # a reference to where it came from
    stem = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem).replace("_", " ").strip()
    return stem[:1].upper() + stem[1:] or "Move %d" % number


def moves(assets, row, sequence):
    """The moves of a model that can be played, those it uses in the game first."""
    path = row["animeFileName"].replace("\\", "/")
    listed = read_list(unpack(assets.read(path))[1])
    used = set(sequence["sequenceId"]) if sequence else set()
    out, seen = [], set()
    for number, first, name in sorted(listed, key=lambda m: (m[0] not in used, m[0])):
        file = posixpath.normpath(posixpath.join(posixpath.dirname(path), name.replace("\\", "/")))
        if number in HOLDS or (file.lower(), first) in seen or not assets.has(file):
            continue
        seen.add((file.lower(), first))
        label = "Idle" if number in used and 0 < number < 10000 else _label(number, name)
        out.append({"id": number, "name": label, "used": number in used, "first": first, "file": file})
    return out


def read_move(data, nodes, shapes):
    """The keys for the page. nodes and shapes: names in the order of the model."""
    try:
        return _read_move(data, nodes, shapes)
    except DAMAGE:
        raise AssetError(UNKNOWN) from None


def _read_move(data, nodes, shapes):
    if data[:4] != b"NMA\0":
        raise AssetError("not an animation")
    chunks, at = {}, 32
    while at + 32 <= len(data):
        size = struct.unpack_from("<Q", data, at + 8)[0]
        if size < 32 or at + size > len(data):
            raise AssetError("damaged animation")
        name = data[at:at + 4]
        if name == b"EOFC":  # only padding follows
            break
        chunks[name] = data[at + 32:at + size]
        at += size
    time, d = chunks.get(b"TIME", b""), chunks.get(b"TRSA", b"")
    rate, frames = struct.unpack_from("<fI", time, 16)
    head = struct.unpack_from("<7I", d)
    if not 0 < rate <= 1000 or not 0 < frames <= MAX_FRAMES or head[1] != 28 or head[3:5] != (3, 32):
        raise AssetError(UNKNOWN)
    places = {name: n for n, name in reversed(list(enumerate(nodes)))}
    tracks, keys, at, total = [], [], 28, 0
    for _ in range(head[5]):
        name, size = struct.unpack_from("<I", d, at + 16)[0], struct.unpack_from("<I", d, at + 28)[0]
        node, spot, end = places.get(_text(d, at + name)), at + 32, at + size if size else len(d)
        if end < spot or end > len(d):
            raise AssetError(UNKNOWN)
        while True:
            step, channel, count = struct.unpack_from("<I2H", d, spot)
            length = 12 + 20 * count
            if count not in (1, frames) or spot + length > end or (step and step < length):
                raise AssetError(UNKNOWN)
            if node is not None and channel in CHANNELS:
                tracks.append([node, CHANNELS[channel], count])
                keys.extend(d[k + 4:k + 16] for k in range(spot + 12, spot + length, 20))
                total += count
                if total > 4000000:
                    raise AssetError(UNKNOWN)
            if not step:
                break
            spot += step
        at = end
    faces, strengths = [], []
    d = chunks.get(b"BLSA", b"")
    if d:
        names, count, at = 28 + struct.unpack_from("<I", d, 16)[0], struct.unpack_from("<I", d, 24)[0], 28
        for _ in range(count):
            amount, name = struct.unpack_from("<H", d, at + 6)[0], struct.unpack_from("<I", d, at + 12)[0]
            length = 16 + 8 * amount
            if amount not in (1, frames) or at + length > names:
                raise AssetError(UNKNOWN)
            label = _text(d, names + name)
            if label in shapes:
                faces.append([shapes.index(label), amount])
                strengths.extend(d[k + 4:k + 8] for k in range(at + 16, at + length, 8))
            at += length
    pack = lambda parts: base64.b64encode(b"".join(parts)).decode("ascii")
    return {"frames": frames, "rate": rate, "tracks": tracks, "keys": pack(keys),
            "faces": faces, "strengths": pack(strengths)}
