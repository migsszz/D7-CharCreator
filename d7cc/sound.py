"""Sound files of the game (.nlsd), for the preview only.

A header of 24 bytes (kind, size, rate, samples, start and end of a loop) comes before a
whole Ogg Vorbis file (kind 7) or a WAV file with ADPCM (kind 5). The page plays both.
"""
import struct

from .archive import MAGIC, AssetError, unpack

VOICES = ("jp", "en")


def read(data, volume):
    """One f32 with the volume, then the file for the page."""
    if MAGIC in data[:0x220]:
        data = unpack(data)[1]
    if len(data) < 24:
        raise AssetError("damaged sound")
    size = struct.unpack_from("<I", data, 4)[0]
    body = data[24:24 + size]
    if len(body) != size:
        raise AssetError("damaged sound")
    if body[:4] not in (b"OggS", b"RIFF"):
        raise AssetError("unknown kind of sound")
    return struct.pack("<f", volume) + body
