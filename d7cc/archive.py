"""Reads game files: loose files from mods first, then the game's own archives.

Archive (FAFULLFS): u64 file count at 8, then the offset of the name table, its
length and the offset of the index. An index entry is six u64: name hash, name
offset, unpacked size, stored size, data offset, 0. Names are full paths.

Packed data (YKCMP_V1): after the magic come u32 mode, u32 size (counting these 20
header bytes) and u32 unpacked size. Mode 4 is Nippon Ichi's own scheme, 8 and 9
are LZ4 blocks.
"""
import struct
from pathlib import Path

MAGIC = b"YKCMP_V1"
LIMIT = 256 << 20


class AssetError(Exception):
    """A game file that is missing, damaged or of an unknown kind."""


# What reading a damaged file can raise in unexpected places.
DAMAGE = (struct.error, LookupError, ValueError, ArithmeticError, StopIteration, TypeError)


def _copy(out, distance, length):
    start = len(out) - distance
    if distance <= 0 or start < 0:
        raise AssetError("damaged packed data")
    if distance >= length:
        out += out[start:start + length]
    else:
        out += (out[start:] * (length // distance + 1))[:length]


def _unpack_mode4(data, size):
    out, pos = bytearray(), 0
    while pos < len(data) and len(out) < size:
        mark = data[pos]
        if mark < 0x80:
            out += data[pos + 1:pos + 1 + mark]
            pos += 1 + mark
        elif mark < 0xC0:
            _copy(out, (mark & 15) + 1, ((mark - 0x80) >> 4) + 1)
            pos += 1
        elif mark < 0xE0:
            _copy(out, data[pos + 1] + 1, mark - 0xC0 + 2)
            pos += 2
        else:
            second = data[pos + 1]
            _copy(out, ((second & 15) << 8) + data[pos + 2] + 1, ((mark - 0xE0) << 4) + (second >> 4) + 3)
            pos += 3
    return out


def _unpack_lz4(data, size):
    out, pos, end = bytearray(), 0, len(data)
    while pos < end and len(out) < size:
        token = data[pos]
        pos += 1
        length = token >> 4
        if length == 15:
            more = 255
            while more == 255:
                more = data[pos]
                pos += 1
                length += more
        out += data[pos:pos + length]
        pos += length
        if pos >= end:
            break
        distance = data[pos] | data[pos + 1] << 8
        pos += 2
        length = token & 15
        if length == 15:
            more = 255
            while more == 255:
                more = data[pos]
                pos += 1
                length += more
        _copy(out, distance, length + 4)
    return out


def unpack(blob):
    """Return (bytes before the packed data, unpacked data)."""
    start = blob.find(MAGIC, 0, 0x220)
    if start < 0:
        raise AssetError("not a packed file")
    try:
        mode, stored, size = struct.unpack_from("<3I", blob, start + 8)
        if size > LIMIT:
            raise AssetError("packed data is too large")
        data = blob[start + 20:start + stored]
        if mode == 4:
            out = _unpack_mode4(data, size)
        elif mode in (8, 9):
            out = _unpack_lz4(data, size)
        else:
            raise AssetError("unknown packing mode %d" % mode)
    except (IndexError, struct.error):
        raise AssetError("damaged packed data") from None
    if len(out) != size:
        raise AssetError("damaged packed data")
    return bytes(blob[:start]), bytes(out)


def pack(data, mode):
    """Wrap data as an LZ4 block holding one literal run. Large but simple and always valid."""
    size = len(data)
    if size < 15:
        head = bytes([size << 4])
    else:
        head = b"\xf0" + b"\xff" * ((size - 15) // 255) + bytes([(size - 15) % 255])
    return MAGIC + struct.pack("<3I", mode, 20 + len(head) + size, size) + head + data


class Archive:
    def __init__(self, path):
        self.path = path
        self.files = {}
        with open(path, "rb") as handle:
            head = handle.read(40)
            if len(head) < 40 or head[:8] != b"FAFULLFS":
                raise AssetError("not an archive")
            count, names, length, index = struct.unpack_from("<4Q", head, 8)
            if count > 1 << 22 or length > LIMIT:
                raise AssetError("not an archive")
            handle.seek(names)
            table = handle.read(length)
            handle.seek(index)
            entries = handle.read(count * 48)
        if len(table) != length or len(entries) != count * 48:
            raise AssetError("archive is cut off")
        for _, name, _, stored, offset, _ in struct.iter_unpack("<6Q", entries):
            end = table.find(b"\0", name)
            self.files[table[name:end].decode("utf-8", "replace").replace("\\", "/").lower()] = (offset, stored)

    def read(self, name):
        offset, stored = self.files[name]
        if stored > LIMIT:
            raise AssetError("file is too large")
        with open(self.path, "rb") as handle:
            handle.seek(offset)
            return handle.read(stored)


class Assets:
    """Finds a game path such as data/model/... in the enabled mods or the archives."""

    def __init__(self, folder, mods, skip=()):
        self.folder = Path(folder)
        self.loose = {}
        self.archives = None
        for mod in mods:
            root = self.folder / "mods" / mod / "files"
            if mod in skip or not root.is_dir():
                continue
            for path in root.rglob("*"):
                if path.suffix.lower() in (".nltx", ".nmbm", ".nmbs", ".nmba", ".lua", ".lub", ".ced", ".nlsd"):
                    self.loose[path.relative_to(root).as_posix().lower()] = path

    def _open_archives(self):
        self.archives = []
        for path in sorted(self.folder.glob("*.dat")) + sorted(self.folder.glob("*/*.dat")):
            if path.parent.name.lower() in ("mods", "d7cc_backups"):
                continue
            try:
                self.archives.append(Archive(path))
            except (AssetError, OSError, struct.error):
                pass

    def has(self, name):
        name = name.replace("\\", "/").lower()
        if name in self.loose:
            return True
        if self.archives is None:
            self._open_archives()
        return any(name in archive.files for archive in self.archives)

    def read(self, name):
        name = name.replace("\\", "/").lower()
        if name in self.loose:
            return self.loose[name].read_bytes()
        if self.archives is None:
            self._open_archives()
        for archive in reversed(self.archives):
            if name in archive.files:
                return archive.read(name)
        raise AssetError("%s was not found in the game files" % name.rsplit("/", 1)[-1])
