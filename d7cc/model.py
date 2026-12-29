"""NMB character models: reading, taking apart and writing.

After a 32 byte header the file is a list of chunks: 4 byte name, u32, u64 size
(all of the chunk), 16 more bytes, then data. Offsets are relative to the data.
  MATE  materials with shader values and the texture name
  CLUS  draws: number, node, material, index count, first index
  MESH  meshes, face shapes (moved vertices), vertex streams, 16 or 32 bit indices
  NODE  the skeleton
Only MATE, CLUS and MESH are ever rewritten. The skeleton stays the original, so
the animations of the base character keep working.
"""
import struct
from array import array

from .archive import DAMAGE, AssetError

# Vertex streams in file order: position, color, normal, uv, 4 weights, 4 bones
STREAMS = (12, 4, 12, 4, 8, 4)
KINDS = {0x3B: STREAMS, 0x33: (12, 0, 12, 4, 8, 4)}  # 0x33 has no colors
# Skill scenes leave out more. A bit per stream says what is there; weights and bones share one.
SCENE_KINDS = {kind: tuple(size if kind & bit else 0 for size, bit in zip(STREAMS, (1, 8, 2, 16, 32, 32)))
               for kind in range(1, 64, 2) if not kind & 4}
SHAPE = struct.Struct("<I9f")
VALUES = {5: 1, 6: 2, 7: 3, 8: 4}  # shader value type -> number of floats
HEAD = "Head_M"
PARTS = ("body", "hair", "face")


def _text(data, at):
    end = data.find(b"\0", at)
    if at < 0 or end < 0:
        raise AssetError("damaged model")
    return data[at:end]


class Strings:
    def __init__(self):
        self.data = bytearray()

    def add(self, text):
        at = len(self.data)
        self.data += text + b"\0"
        return at


class Mesh:
    """One mesh. streams: bytes per vertex stream. shapes: per shape, [(vertex, 36 bytes)]."""

    def __init__(self, streams, shapes, info, kind):
        self.streams, self.shapes, self.info, self.kind = streams, shapes, info, kind

    @property
    def count(self):
        return len(self.streams[0]) // 12


class Model:
    def __init__(self, data, scene=False):
        self.data = data
        self.kinds = SCENE_KINDS if scene else KINDS
        try:
            self._read(data)
        except DAMAGE:
            raise AssetError("this model has a layout the tool does not know") from None

    def _read(self, data):
        if data[:4] != b"NMB\0":
            raise AssetError("not a model")
        self.chunks, at = [], 0x20
        while at + 32 <= len(data):
            size = struct.unpack_from("<Q", data, at + 8)[0]
            if size < 32 or at + size > len(data):
                raise AssetError("damaged model")
            self.chunks.append((data[at:at + 4], data[at:at + size]))
            at += size
        self.tail = data[at:]
        names = [name for name, _ in self.chunks]
        for name in (b"MATE", b"CLUS", b"MESH", b"NODE"):
            if names.count(name) != 1:
                raise AssetError("this model has a layout the tool does not know")
        parts = {name: chunk[32:] for name, chunk in self.chunks}
        self._read_materials(parts[b"MATE"])
        self._read_draws(parts[b"CLUS"])
        self._read_meshes(parts[b"MESH"])
        self._read_nodes(parts[b"NODE"])
        if any(draw[2] >= len(self.materials) for draw in self.draws):
            raise AssetError("damaged model")

    # ---- materials

    def _read_materials(self, d):
        count = struct.unpack_from("<I", d, 20)[0]
        self.materials = []
        for n in range(count):
            r = struct.unpack_from("<12I", d, 36 + 48 * n)
            at = r[6]
            _, _, technique, values = struct.unpack_from("<4I", d, at)
            at += 16
            params = []
            for _ in range(values):
                kind, slot, name = struct.unpack_from("<2HI", d, at)
                if kind == 10 and slot == n:
                    texture = struct.unpack_from("<I", d, at + 8)[0]
                    params.append((kind, _text(d, name), _text(d, texture)))
                    at += 12
                elif kind in VALUES and not slot:
                    size = 4 * VALUES[kind]
                    params.append((kind, _text(d, name), d[at + 8:at + 8 + size]))
                    at += 8 + size
                else:
                    raise AssetError("this model has a material the tool does not know")
            self.materials.append({"name": _text(d, r[2]), "flags": r[3], "kind": r[4],
                                   "technique": _text(d, technique), "params": params})

    def texture_of(self, material):
        for param in self.materials[material]["params"]:
            if param[0] == 10:
                return param[2].decode("utf-8", "replace")
        return ""

    def _write_materials(self):
        strings, names, count = Strings(), {}, len(self.materials)
        blocks = []
        sizes = [16 + sum(12 if p[0] == 10 else 8 + len(p[2]) for p in m["params"]) for m in self.materials]
        start = 36 + 48 * count
        text = start + sum(sizes)
        for material in self.materials:  # value names come first and are shared
            for param in material["params"]:
                if param[1] not in names:
                    names[param[1]] = text + strings.add(param[1])
        records, at = b"", start
        for n, (m, size) in enumerate(zip(self.materials, sizes)):
            name = text + strings.add(m["name"])
            technique = text + strings.add(m["technique"])
            block, texture = struct.pack("<4I", 0, n, technique, len(m["params"])), 0
            for kind, label, value in m["params"]:
                block += struct.pack("<2HI", kind, n if kind == 10 else 0, names[label])
                if kind == 10:
                    texture = strings.add(value)
                    block += struct.pack("<I", text + texture)
                else:
                    block += value
            blocks.append(block)
            records += struct.pack("<iiIIIIIIIIII", n, -1, name, m["flags"], m["kind"], 0, at, size, texture, 1, 0, 0)
            at += size
        head = struct.pack("<9I", 0, 36, 4, 0, 48, count, count, 36, 48)
        return head + records + b"".join(blocks) + bytes(strings.data)

    # ---- draws

    def _read_draws(self, d):
        h = struct.unpack_from("<12I", d, 0)
        if h[:7] != (0, 48, 1, 0, 48, 20, 20) or h[8] != 48 + 20 * h[7]:
            raise AssetError("this model has a layout the tool does not know")
        self.draws = [struct.unpack_from("<5I", d, 48 + 20 * n) for n in range(h[7])]

    def _write_draws(self):
        count = len(self.draws)
        return struct.pack("<12I", 0, 48, 1, 0, 48, 20, 20, count, 48 + 20 * count, 4, 4, 0) \
            + b"".join(struct.pack("<5I", *d) for d in self.draws) + bytes(4)

    # ---- meshes

    def _read_meshes(self, d):
        h = struct.unpack_from("<16I", d, 0)
        _, _, _, _, _, count, _, _, named, shaped, isize, vsize, _, _, names_at, _ = h
        at = 64
        records = []
        for _ in range(count):
            records.append((struct.unpack_from("<8I", d, at), d[at + 32:at + 76], struct.unpack_from("<I", d, at + 76)[0]))
            at += 80
        self.shape_names, shapes = [], []
        for _ in range(named):  # parent, weight, name
            self.shape_names.append((d[at:at + 8], _text(d, names_at + struct.unpack_from("<I", d, at + 8)[0])))
            at += 12
        for _ in range(shaped):  # number, first moved vertex, count
            shapes.append(struct.unpack_from("<3I", d, at))
            at += 12
        moved = at
        total = sum(s[2] for s in shapes)
        vertices = names_at - isize - vsize
        if moved + total * SHAPE.size != vertices:
            raise AssetError("this model has face shapes the tool does not know")
        owners, first = [], 0
        self.meshes, self.indices = [], []
        for (number, zero, draw, draws, vstart, vcount, istart, icount), info, kind in records:
            if kind not in self.kinds:
                raise AssetError("this model has a vertex layout the tool does not know")
            at, streams = vertices + vstart, []
            for size in self.kinds[kind]:
                streams.append(d[at:at + size * vcount])
                at += size * vcount
            self.meshes.append(Mesh(streams, [[] for _ in shapes], info, kind))
            width = struct.unpack_from("<I", info)[0]
            if width not in (2, 4):
                raise AssetError("damaged model")
            at = vertices + vsize + istart
            indices = array("H" if width == 2 else "I", d[at:at + icount * width])
            if len(indices) != icount or (icount and max(indices) >= vcount):
                raise AssetError("damaged model")
            self.indices.append(indices)
            owners.append((first, first + vcount, len(self.meshes) - 1))
            first += vcount
        self.shape_ids = [s[0] for s in shapes]  # places in shape_names
        if any(ident >= named for ident in self.shape_ids):
            raise AssetError("damaged model")
        for n, (_, begin, amount) in enumerate(shapes):
            for k in range(begin, begin + amount):
                at = moved + k * SHAPE.size
                vertex = struct.unpack_from("<I", d, at)[0]
                low, _, mesh = next(o for o in owners if o[0] <= vertex < o[1])
                self.meshes[mesh].shapes[n].append((vertex - low, d[at + 4:at + SHAPE.size]))
        self.mesh_draws = [(r[0][2], r[0][3]) for r in records]
        if any(start + amount > len(self.draws) for start, amount in self.mesh_draws):
            raise AssetError("damaged model")

    def shaped_names(self):
        """The name of every face shape. A name may exist without a shape."""
        return [self.shape_names[ident][1] for ident in self.shape_ids]

    def _write_meshes(self):
        named, shaped, count = len(self.shape_names), len(self.shape_ids), len(self.meshes)
        records, vstart, istart = b"", 0, 0
        for n, (mesh, indices) in enumerate(zip(self.meshes, self.indices)):
            records += struct.pack("<8I", n, 0, *self.mesh_draws[n], vstart, mesh.count, istart, len(indices))
            records += struct.pack("<I", indices.itemsize) + mesh.info[4:] + struct.pack("<I", mesh.kind)
            vstart += sum(map(len, mesh.streams))
            istart += len(indices) * indices.itemsize
            istart += -istart % 4
        strings, table, moved, total = Strings(), b"", [], 0
        for head, name in self.shape_names:
            table += head + struct.pack("<I", strings.add(name))
        for n, ident in enumerate(self.shape_ids):
            first, amount = 0, 0
            for mesh in self.meshes:
                for vertex, change in mesh.shapes[n]:
                    moved.append(struct.pack("<I", first + vertex) + change)
                    amount += 1
                first += mesh.count
            table += struct.pack("<3I", ident, total, amount)
            total += amount
        body = records + table + b"".join(moved)
        body += b"".join(s for mesh in self.meshes for s in mesh.streams)
        body += b"".join(i.tobytes() + bytes(-len(i) * i.itemsize % 4) for i in self.indices)
        names_at = 64 + len(body)
        head = struct.pack("<16I", 0, 64, 1, 0, 80, count, count, len(self.materials), named, shaped,
                           istart, vstart, 64, 80, names_at, 0)
        return head + body + bytes(strings.data)

    # ---- skeleton

    def _read_nodes(self, d):
        h = struct.unpack_from("<5I2H2I", d, 0)
        # name -> (joint number, node number, inverse bind matrix); numbers -> parent name
        self.joints, at, parents, nodes = {}, 32, {}, {}
        self.joint_names, self.binds = [], []
        # Per node: name, parent, joint number or -1, and 14 numbers: size, turn, place, direction
        self.nodes = []
        total = h[5]
        for number in range(total):
            index, flags, name = struct.unpack_from("<HHi", d, at)
            joint, parent = struct.unpack_from("<2i", d, at + 8)
            if index != number:
                raise AssetError("this model has a skeleton the tool does not know")
            parents[number] = parent
            if parent >= number:
                raise AssetError("this model has a skeleton the tool does not know")
            self.nodes.append((_text(d, at + name).decode("utf-8", "replace"), parent,
                               joint if flags & 0x800 else -1, struct.unpack_from("<14f", d, at + 32)))
            if flags & 0x800:
                if joint != len(self.joint_names):
                    raise AssetError("this model has a skeleton the tool does not know")
                label = _text(d, at + name).decode("utf-8", "replace")
                self.joint_names.append(label)
                nodes[number] = label
                self.binds.append(struct.unpack_from("<16f", d, at + 160))
                self.joints[label] = (joint, number, self.binds[-1])
                at += 64
            at += 160
        self.joint_parents = {}
        for label, (_, number, _) in self.joints.items():
            above, seen = parents[number], 0
            while above >= 0 and above not in nodes and seen < total:
                above, seen = parents.get(above, -1), seen + 1
            self.joint_parents[label] = nodes.get(above)
        self.head = None  # numbers of the head joint and every joint below it
        if HEAD in self.joints and len(self.joint_names) <= 256:
            top = self.joints[HEAD][1]
            self.head = set()
            for label, (joint, number, _) in self.joints.items():
                seen = 0
                while number not in (top, -1) and seen < total:
                    number, seen = parents[number], seen + 1
                if number == top:
                    self.head.add(joint)

    # ---- file

    def write(self):
        new = {b"MATE": self._write_materials, b"CLUS": self._write_draws, b"MESH": self._write_meshes}
        out = b""
        for name, chunk in self.chunks:
            if name in new:
                body = new[name]()
                used = 32 + len(body)
                inner = len(body) - (4 if name == b"CLUS" else 0)
                size = used + -used % 16
                # Bytes 20-23 hold the data size without padding.
                chunk = chunk[:8] + struct.pack("<Q", size) + chunk[16:20] + struct.pack("<I", inner) \
                    + chunk[24:32] + body + bytes(size - used)
            out += chunk
        size = len(out)
        return self.data[:8] + struct.pack("<Q", size) + self.data[16:20] + struct.pack("<I", size - 32) \
            + self.data[24:32] + out + self.tail
