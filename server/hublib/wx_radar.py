"""The Bureau's rain radar: the last hour's pictures of one radar, and the map layers they lie on.

Each picture is 512 × 512 with the radar in the middle, the sides 64, 128 or 256 km away; a layer has
the same size, so they go on top of each other. Nothing is read until a page asks, and pictures no
one has asked for in an hour are let go."""
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .wx_sources import BOM_LAYERS, BOM_RADAR, MAX_PICTURE, RADAR_KM, RADAR_LAYERS, Bom, Unreached

FRESH_S = 240  # a new picture comes every five minutes
LAYER_FRESH_S = 7 * 86400
RETRY_S = 60
UNUSED_S = 3600
SIDE_BY_SIDE = 3
FRAMES = 13  # an hour, with both its ends
PICTURE = re.compile(r"(IDR\d\d)([234])\.(?:T\.(\d{12})|(" + "|".join(RADAR_LAYERS) + r"))\.png")
PNG = b"\x89PNG\r\n\x1a\n"


class Radar:
    def __init__(self, bom=Bom, clock=time.time):
        self.bom = bom
        self.clock = clock
        self.lists = {}  # product -> (read at, [names]); read at 0 after a failure, with RETRY_S in `tried`
        self.tried = {}
        self.pictures = {}  # name -> bytes
        self.used = {}  # product -> when it was last asked for
        self.layers = {}  # name -> (read at, bytes)
        self.lock = threading.Lock()
        self.reading = threading.Lock()

    def frames(self, site, size):
        """The names of [site]'s pictures at [size] (a key of RADAR_KM), oldest first, every one ready to give.
        Raises Unreached when there are none to show."""
        product = site + size
        now = self.clock()
        with self.lock:
            self.used[product] = now
        with self.reading:
            kept = self.lists.get(product)
            if (kept is None or now - kept[0] >= FRESH_S) and now - self.tried.get(product, 0) >= RETRY_S:
                try:
                    self.read(product, now)
                except Unreached:
                    self.tried[product] = now
            self.let_go(now)
            kept = self.lists.get(product)
        if not kept or now - kept[0] > UNUSED_S:
            raise Unreached("no radar")
        return kept[1]

    def read(self, product, now):
        with self.bom() as bom:
            names = [n for n in bom.names(BOM_RADAR, f"{product}.T.*.png") if PICTURE.fullmatch(n)][-FRAMES:]
            if not names:
                raise Unreached("no pictures")
            wanted = [f"{BOM_RADAR}/{n}" for n in names if n not in self.pictures]
            wanted += [f"{BOM_LAYERS}/{n}" for n in (f"{product}.{layer}.png" for layer in RADAR_LAYERS)
                       if n not in self.layers or now - self.layers[n][0] > LAYER_FRESH_S]
            # The first look at a radar is eighteen files, which one after another took twelve seconds.
            shares = [wanted[i::SIDE_BY_SIDE] for i in range(SIDE_BY_SIDE)]
            with ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
                others = [pool.submit(self.read_share, share) for share in shares[1:] if share]
                got = self.pictures_in(bom, shares[0])
                for other in others:
                    got.update(other.result())
        for path, data in got.items():
            folder, name = path.rsplit("/", 1)
            if folder == BOM_LAYERS:
                self.layers[name] = (now, data)
            else:
                self.pictures[name] = data
        ready = [n for n in names if n in self.pictures]
        if not ready:
            raise Unreached("no pictures")
        self.lists[product] = (now, ready)

    def read_share(self, paths):
        try:
            with self.bom() as bom:
                return self.pictures_in(bom, paths)
        except Unreached:
            return {}

    @staticmethod
    def pictures_in(bom, paths):
        """The pictures at [paths] by their path; one that can't be read is left out, as not every radar has
        every layer."""
        got = {}
        for path in paths:
            try:
                data = bom.read(path, MAX_PICTURE)
            except Unreached:
                continue
            if data.startswith(PNG):
                got[path] = data
        return got

    def let_go(self, now):
        with self.lock:
            idle = {p for p, at in self.used.items() if now - at > UNUSED_S}
            for product in idle:
                self.used.pop(product)
                self.lists.pop(product, None)
        wanted = {n for _, names in self.lists.values() for n in names}
        self.pictures = {n: d for n, d in self.pictures.items() if n in wanted}

    def layer_names(self, product):
        return [n for n in (f"{product}.{layer}.png" for layer in RADAR_LAYERS) if n in self.layers]

    def picture(self, name):
        """A picture's or a layer's bytes, or None for one that isn't held: only names frames() gave."""
        if not PICTURE.fullmatch(name):
            return None
        data = self.pictures.get(name)
        return data if data is not None else self.layers.get(name, (0, None))[1]

    def doc(self, radar, size):
        """The answer of /api/v1/radar for [radar] (wx_sources.Map.radar), but for its towns."""
        names = self.frames(radar["id"], size)
        return {**radar, "km": RADAR_KM[size], "layers": self.layer_names(radar["id"] + size),
                "frames": [{"at": taken(n), "picture": n} for n in names]}


def taken(name):
    at = datetime.strptime(PICTURE.fullmatch(name)[3], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
    return at.isoformat(timespec="seconds")


RADAR = Radar()
