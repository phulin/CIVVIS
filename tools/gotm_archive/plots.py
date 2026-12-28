"""Locate a whole save map by its terrain records and both vector boundaries."""

import itertools
import re
import struct


def check(condition, message):
    if not condition:
        raise ValueError(message)


def u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def read_map(core, names):
    header = re.search(
        rb"\x04\0\0\0(.\0\0\0)(.\0\0\0)\x5a\0\0\0\xa6\xff\xff\xff", core, re.DOTALL
    )
    check(header, "missing map geometry")
    width, height, wrap, vertical = struct.unpack_from(
        "<ii8xBB", core, header.start() + 4
    )
    check(
        8 <= width <= 200 and 8 <= height <= 150 and wrap in (0, 1) and not vertical,
        "unsupported geometry",
    )
    size = width * height
    terrain = re.compile(
        b"|".join(
            re.escape(struct.pack("<I", code))
            for code, name in names.items()
            if name.startswith("TERRAIN_")
        )
    )
    # Several earlier arrays can have exactly the same number of elements.
    # Require every terrain hash, a plausible variable stride and the trailer.
    candidates = re.compile(re.escape(struct.pack("<II", 6, size)))
    for marker in candidates.finditer(core, header.end()):
        start = marker.end()
        if not terrain.match(core, start + 12):
            continue
        end = core.find(struct.pack("<III", 1, width, height), start)
        if end < 0:
            continue
        offsets = [m.start() - 12 for m in terrain.finditer(core, start, end)]
        if len(offsets) == size and offsets[0] == start:
            break
    else:
        raise ValueError("no complete v6 plot vector")
    offsets.append(end)
    plots = []
    links = {}
    for i, (a, b) in enumerate(itertools.pairwise(offsets)):
        flags, count = struct.unpack_from("<HxI", core, a + 48)
        owned = bool(flags & 0x4000)
        extra = b - a - 55 - 17 * owned
        # A property vector may have nested rows. Its last payload can be
        # nonzero and must never be used as the size of the next record.
        check(
            (not count and extra == 0)
            or (
                0 < count <= 64
                and count == u32(core, a + 55)
                and 20 * count + 4 <= extra <= 20 * 512 + 4
                and extra % 20 == 4
            ),
            f"plot size at {i}",
        )
        p = {
            "x": i % width,
            "y": i // width,
            "p": bool(flags & 1),
            "ri": bool(core[a + 46]),
            "rv": sum(1 << j for j in range(3) if core[a + 42 + j] != 255),
            "saved_appeal": struct.unpack_from("<h", core, a + 40)[0],
        }
        for field, off, prefix in (
            ("t", 12, "TERRAIN"),
            ("f", 16, "FEATURE"),
            ("r", 27, "RESOURCE"),
            ("im", 33, "IMPROVEMENT"),
        ):
            code = u32(core, a + off)
            if code == 0xFFFFFFFF:
                continue
            value = names.get(code, "")
            if not value.startswith(prefix + "_"):
                check(field != "t", "unmapped terrain")
                p.setdefault("unknown", {})[field] = f"{code:08x}"
            else:
                p[field] = value
        p["w"] = p["t"] in ("TERRAIN_COAST", "TERRAIN_OCEAN")
        if owned:
            _, city, district, pid, wonder = struct.unpack_from("<iiibi", core, b - 17)
            p.update(saved_owner=pid, placed=district != -1)
            if pid == 0:
                p.update(o=pid, oc=city)
                if district != -1:
                    check(district not in links, "duplicate district ID")
                    links[district] = (i, city)
                    if wonder != -1:
                        p["wonder_type"] = names.get(wonder & 0xFFFFFFFF, "")
        plots.append(p)
    sites = []
    for marker in re.compile(b"\x0f\0\0\0").finditer(core, end):
        a = marker.end()
        if a + 41 > len(core):
            break
        uid, x, y, city, code = struct.unpack_from("<iiiiI", core, a)
        if uid not in links or not names.get(code, "").startswith("DISTRICT_"):
            continue
        i, owner = links[uid]
        if (x, y, city) != (i % width, i // width, owner):
            continue
        sites.append(
            {
                "plot": i,
                "city": city,
                "type": names[code],
                "complete": bool(core[a + 40]),
            }
        )
    check(
        len(sites) == len(links) == len({s["plot"] for s in sites}),
        f"district join {len(sites)}/{len(links)}",
    )
    return {
        "width": width,
        "height": height,
        "wrap": bool(wrap),
        "plots": plots,
        "sites": sites,
    }


def identify_lakes(board, neighbors):
    """Infer lake status by water area. A save's terrain label alone says coast."""
    tiles = board["plots"]
    seen = set()
    for i, tile in enumerate(tiles):
        if not tile["w"] or i in seen:
            continue
        component = [i]
        seen.add(i)
        for current in component:
            for j in neighbors(board, current):
                if j not in seen and tiles[j]["w"]:
                    seen.add(j)
                    component.append(j)
        for j in component:
            tiles[j]["lk"] = len(component) <= 9


def edge_across(board, i, bit):
    """Tile across the three edge bits held here, in odd-row offsets."""
    y, x = divmod(i, board["width"])
    dx, dy = {1: (1, 0), 2: (y % 2, -1), 4: (y % 2 - 1, -1)}[bit]
    x += dx
    if board["wrap"]:
        x %= board["width"]
    if not (0 <= x < board["width"] and 0 <= y + dy < board["height"]):
        return None
    return (y + dy) * board["width"] + x
