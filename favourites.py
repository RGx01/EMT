"""
Favourite charts (favourite charts design, 29 Dec 2026): Usage Stats views kept under a name, listed under Charts in the
menu. For display alone.

Kept in the store's meta as one JSON list, in the menu's order, one list for everyone using this EMT, as the bar colours
are. `clean` is the one rule for what is kept, from the page or from a file. A favourite is
{id, name, when, state}: `state`, the settings its view reads, as the page saves them (web/templates/charts.html,
barFavKeys); `when`, the date it opens on, "fixed" or one that moves.
"""
import json
import re
import uuid

META_KEY = "favourite_charts"
FILE_KEY = "emt_favourites"
MAX = 40
MAX_BYTES = 256 * 1024
WHEN = ("fixed", "today", "tomorrow", "yesterday", "latest")
_ID = re.compile(r"[0-9a-f]{12}")
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_:.\-]{0,79}")
_STR = re.compile(r"[^<>\"'&\\\x00-\x1f]{0,120}")       # ids, dates and choices: nothing a page could read as markup
_STATE_BYTES = 6000


class FavouriteError(ValueError):
    """A favourite that cannot be kept, with the reason the page shows."""


def _value(v, depth=0):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and abs(v) < 1e9:
        return v
    if isinstance(v, str) and _STR.fullmatch(v):
        return v
    if isinstance(v, list) and len(v) <= 100 and depth < 2:
        return [_value(x, depth + 1) for x in v]
    if isinstance(v, dict) and len(v) <= 100 and depth < 3 and all(isinstance(k, str) and _STR.fullmatch(k) for k in v):
        return {k: _value(x, depth + 1) for k, x in v.items()}
    raise FavouriteError("a setting that is not one of the charts'")


def clean_one(f) -> dict:
    if not isinstance(f, dict) or not isinstance(f.get("state"), dict):
        raise FavouriteError("a favourite needs a name and its settings")
    name = " ".join(str(f.get("name") or "").split())[:60]
    if not name:
        raise FavouriteError("a favourite needs a name")
    if not all(isinstance(k, str) and _KEY.fullmatch(k) for k in f["state"]):
        raise FavouriteError("%s: a setting that is not one of the charts'" % name)
    state = _value(f["state"])
    if len(json.dumps(state)) > _STATE_BYTES:
        raise FavouriteError("%s: too many settings" % name)
    fid = str(f.get("id") or "")
    return {"id": fid if _ID.fullmatch(fid) else uuid.uuid4().hex[:12], "name": name,
            "when": f.get("when") if f.get("when") in WHEN else "fixed", "state": state}


def clean(favs) -> list:
    """A posted list as kept, in its order; ids made unique."""
    if not isinstance(favs, list):
        raise FavouriteError("favourites must be a list")
    if len(favs) > MAX:
        raise FavouriteError("at most %d favourites" % MAX)
    out, seen = [], set()
    for f in favs:
        c = clean_one(f)
        while c["id"] in seen:
            c["id"] = uuid.uuid4().hex[:12]
        seen.add(c["id"])
        out.append(c)
    return out


def load(store) -> list:
    """The kept favourites; [] when none (or the record is not a list)."""
    try:
        v = store.get_meta(META_KEY) or []
    except Exception:
        return []
    return v if isinstance(v, list) else []


def change(store, body: dict) -> dict:
    """One change to the list, on the engine thread, where the list as it stands is read: two browsers with the page open
    cannot undo each other. `op`: "save" (a favourite, in its place or at the end), "delete" (`id`), "order" (`ids`; one
    not named keeps to the end), "import" (`file`)."""
    have, op, out = load(store), body.get("op"), {}
    if op == "save":
        f = clean_one(body.get("favourite"))
        at = next((i for i, h in enumerate(have) if h["id"] == f["id"]), None)
        favs = have + [f] if at is None else have[:at] + [f] + have[at + 1:]
        out["id"] = f["id"]
    elif op == "delete":
        favs = [h for h in have if h["id"] != body.get("id")]
    elif op == "order":
        ids = [i for i in body.get("ids") or [] if isinstance(i, str)]
        favs = sorted(have, key=lambda h: ids.index(h["id"]) if h["id"] in ids else len(ids))
    elif op == "import":
        favs, out["added"] = add_file(have, body.get("file"))
    else:
        raise FavouriteError("unknown change")
    favs = clean(favs)
    store.set_meta(META_KEY, favs)
    return dict(out, favourites=favs)


def to_file(favs) -> dict:
    return {FILE_KEY: 1, "favourites": [{k: f[k] for k in ("name", "when", "state")} for f in favs]}


def add_file(have: list, data) -> tuple:
    """(the list with a file's favourites after it, how many were added): one held already, the same view on the same
    date, is not added again."""
    if not isinstance(data, dict) or data.get(FILE_KEY) != 1:
        raise FavouriteError("That is not a favourites file from EMT")
    held = [(f["when"], f["state"]) for f in have]
    new = [f for f in clean([dict(f, id=None) if isinstance(f, dict) else f for f in data.get("favourites") or []])
           if (f["when"], f["state"]) not in held]
    return clean(have + new), len(new)
