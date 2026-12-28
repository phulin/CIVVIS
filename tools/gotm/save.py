"""Read the map and the two GAME_SUMMARY sections of stock Gathering Storm saves."""

import json
import re
import struct
import zlib

MIB = 1024 * 1024
SUMMARY = b"\x0c\0\0\0GAME_SUMMARY"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def game_core(path):
    """Find Context v5 among the preview images. The last chunk is sync-flushed."""
    require(path.is_file() and path.stat().st_size <= 64 * MIB, "save too large")
    data = path.read_bytes()
    require(
        data.startswith(b"CIV6\1\0\0\0"),
        "expected a Civ VI save (check attachment access)",
    )
    for match in re.finditer(b"\x00\x00\x01\x00\x78\x9c", data):
        start = match.start()
        try:
            prefix = zlib.decompressobj().decompress(data[start + 4 : start + 256], 12)
        except zlib.error:
            continue
        if not prefix.startswith(struct.pack("<II", 5, 3)):
            continue
        inflater = zlib.decompressobj()
        core = bytearray()
        cursor = start
        while True:
            (size,) = struct.unpack_from("<I", data, cursor)
            cursor += 4
            require(0 < size <= 65536 and cursor + size <= len(data), "bad chunk")
            chunk = data[cursor : cursor + size]
            cursor += size
            core.extend(inflater.decompress(chunk, 128 * MIB + 1 - len(core)))
            require(
                len(core) <= 128 * MIB and not inflater.unused_data,
                "bad inflate boundary",
            )
            if size < 65536:
                require(chunk.endswith(b"\0\0\xff\xff"), "missing sync flush")
                break
        header = data[:start]
        seat = {}
        for field, token in (
            ("civ", "CIVILIZATION"),
            ("leader", "LEADER"),
            ("difficulty", "DIFFICULTY"),
            ("speed", "GAMESPEED"),
            ("size", "MAPSIZE"),
            ("ruleset", "RULESET"),
        ):
            found = re.search(rb"\x00(" + token.encode() + rb"_[A-Z0-9_]+)", header)
            require(found, f"missing {field}")
            seat[field] = found[1].decode()
        require(seat["ruleset"] == "RULESET_EXPANSION_2", "expected Gathering Storm")
        return core, seat
    raise ValueError("no supported GameCore stream")


class Reader:
    def __init__(self, data, offset):
        self.data, self.offset = data, offset

    def read(self, fmt):
        result = struct.unpack_from("<" + fmt, self.data, self.offset)
        self.offset += struct.calcsize("<" + fmt)
        return result

    def count(self, limit=100000):
        (n,) = self.read("I")
        require(n <= limit, f"oversized count at {self.offset - 4}")
        return n

    def string(self):
        return self.read(f"{self.count(4096)}s")[0].decode()


def history(core):
    """The graphs store Q8 observations. The second section uses object IDs."""
    offset = core.index(SUMMARY)
    reader = Reader(core, offset + len(SUMMARY))
    require(reader.read("I") == (3,), "unsupported graph version")
    graphs = {}
    for _ in range(reader.count(256)):
        key = reader.string().removeprefix("REPLAYDATASET_")
        reader.string()
        reader.read("iBi")
        points = []
        for _ in range(reader.count()):
            pid, turn, value = reader.read("iii")
            if pid == 0:
                points.append((turn, value / 256))
        graphs[key] = points
    require(
        reader.read("8s")[0] == bytes(8) and reader.read("32s")[0] == SUMMARY * 2,
        "graph boundary mismatch",
    )
    version, objects = reader.read("II")
    require(version == 0 and objects < 4096, "unsupported summary version")
    for _ in range(reader.count(4096)):
        reader.string()
        reader.string()
        reader.string()
        reader.read("I")
    require(reader.count() == objects, "entity count mismatch")
    cities = {}
    players = {}
    for _ in range(objects):
        uid, parent = reader.read("ii")
        kind, _name = reader.string(), reader.string()
        pid, _, slot, generation, plot, _, _ = reader.read("hhhhiii")
        if kind == "Player":
            players[pid] = uid
        # City parent is a seat index, while stats use the object UID.
        elif kind == "City" and parent == 0:
            cities[uid] = {"plot": plot, "id": (generation << 16) | (slot & 65535)}
    totals = {}
    for _ in range(reader.count()):
        key = reader.string()
        uid, _, _, count, _ = reader.read("iiBii")
        item = reader.string()
        if uid == players[0] or uid in cities:
            totals.setdefault(uid, {}).setdefault(key, {})[item] = count
    series = {}
    for _ in range(reader.count()):
        key = reader.string()
        uid, _ = reader.read("ii")
        count = reader.count(10000)
        values = dict(reader.read("ii") for _ in range(count))
        require(len(values) == count, f"duplicate turn in {key}")
        series.setdefault(uid, {})[key] = values
    require(reader.read("16s")[0] == SUMMARY, "summary boundary mismatch")
    stats = series[players[0]]
    require(dict(graphs["SCOREPERTURN"]) == stats["Score"], "score series disagree")
    for uid, city in cities.items():
        city["population"] = series[uid]["Population"]
        city["built"] = totals.get(uid, {})
        city["founded"] = city["built"].get("TurnFounded", {}).get("")
    return {
        "players": len(players),
        "cities": list(cities.values()),
        "stats": stats,
        "graphs": graphs,
        "totals": totals.get(players[0], {}),
    }


def type_id(name):
    return zlib.crc32(name.encode()) ^ 0xFFFFFFFF


def vocabulary(root):
    vocab = json.loads((root / "tools/civ6_control/vocab.json").read_text())
    names = json.loads((root / "data/civ6_type_names.json").read_text())
    return {
        type_id(n): n for n in names + [n for table in vocab.values() for n in table]
    }


def board(core, types):
    """Map v4 and plot vector v6. Reject a layout change before using any coordinates."""
    geometry = re.search(
        rb"\x04\0\0\0(.\0\0\0)(.\0\0\0)\x5a\0\0\0\xa6\xff\xff\xff", core, re.DOTALL
    )
    require(geometry, "map header missing")
    width, height, wrap, vertical = struct.unpack_from(
        "<iiBB", core, geometry.start() + 4
    )
    require(8 <= width <= 200 and 8 <= height <= 150 and not vertical, "bad geometry")
    size = width * height
    cursor = core.index(struct.pack("<II", 6, size), geometry.end()) + 8
    plots = []
    links = {}
    for index in range(size):
        require(cursor + 55 <= len(core), "truncated plot")
        plot = {"x": index % width, "y": index // width}
        for field, offset, prefix in (
            ("t", 12, "TERRAIN"),
            ("f", 16, "FEATURE"),
            ("r", 27, "RESOURCE"),
            ("im", 33, "IMPROVEMENT"),
        ):
            (code,) = struct.unpack_from("<I", core, cursor + offset)
            if code != 0xFFFFFFFF or field == "t":
                name = types.get(code, "")
                require(
                    name.startswith(prefix + "_"),
                    f"unknown {field} {code:x} at {index}",
                )
                plot[field] = name
        plot["rv"] = sum(1 << j for j in range(3) if core[cursor + 42 + j] != 255)
        plot["ri"] = bool(core[cursor + 46])
        # Keep the host reading out of the mirror (its override key is ap).
        (plot["saved_appeal"],) = struct.unpack_from("<h", core, cursor + 40)
        flags, count = struct.unpack_from("<HxI", core, cursor + 48)
        plot["p"] = bool(flags & 1)
        cursor += 55
        if count:
            require(
                count <= 64 and struct.unpack_from("<I", core, cursor)[0] == count,
                f"unknown plot properties at {index}",
            )
            cursor += 20 * count
            (extra,) = struct.unpack_from("<I", core, cursor)
            require(extra <= 64, "unexpected extra plot properties")
            cursor += 4 + extra * 20
        if flags & 0x4000:
            _, owner, district, pid, wonder = struct.unpack_from("<iiibi", core, cursor)
            cursor += 17
            plot["saved_owner"] = pid
            if pid == 0:
                plot.update(o=pid, oc=owner)
            plot["placed"] = district != -1
            if pid == 0 and district != -1:
                links[district] = (index, owner)
                if wonder != -1:
                    plot["wonder_type"] = types[wonder & 0xFFFFFFFF]
        plots.append(plot)
    require(
        struct.unpack_from("<III", core, cursor) == (1, width, height),
        "plot boundary mismatch",
    )
    # A district reference alone includes unfinished foundations. Join v15
    # district records by both generated ID and offset coordinates.
    sites = []
    for m in re.compile(b"\x0f\0\0\0").finditer(core, cursor):
        start = m.end()
        if start + 41 > len(core):
            break
        uid, x, y, owner, code = struct.unpack_from("<iiiiI", core, start)
        if uid not in links or not types.get(code, "").startswith("DISTRICT_"):
            continue
        index, city = links[uid]
        if (x, y, owner) != (index % width, index // width, city):
            continue
        sites.append(
            {
                "plot": index,
                "city": city,
                "type": types[code],
                "complete": bool(core[start + 40]),
            }
        )
    require(
        len(links) == len(sites) == len({s["plot"] for s in sites}),
        "district join mismatch",
    )
    return {
        "width": width,
        "height": height,
        "wrap": bool(wrap),
        "plots": plots,
        "sites": sites,
    }
