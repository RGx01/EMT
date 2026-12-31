"""
Favourite charts (favourite charts design, 29 Dec 2026): Usage Stats views kept under a name, listed under Charts in the
menu. For display alone.

Kept in the store's meta as one JSON list, in the menu's order, one list for everyone using this EMT, as the bar colours
are. `clean` is the one rule for what is kept, from the page or from a file. A favourite is
{id, name, when, state}: `state`, the settings its view reads, as the page saves them (web/templates/charts.html,
barFavKeys); `when`, the date it opens on, "fixed" or one that moves.

The folders (31 Dec 2026) are a record of their own, the menu's outline: ids in order, a folder as {id, name, ids}. An EMT
from before them reads the favourites as it always did.
"""
import json
import re
import uuid

META_KEY = "favourite_charts"
FOLDERS_KEY = "favourite_folders"
FILE_KEY = "emt_favourites"
MAX = 40
MAX_FOLDERS = 20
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


def folder_name(v) -> str:
    name = " ".join(str(v or "").split())[:60]
    if not name:
        raise FavouriteError("a folder needs a name")
    return name


def arrange(favs: list, kept) -> list:
    """The menu: each favourite, or a folder {id, name, favourites}. `kept` names what goes where; a favourite it does
    not name goes at the end, and a name with no favourite is dropped, so the two records cannot disagree."""
    left, out = {f["id"]: f for f in favs}, []
    for x in kept if isinstance(kept, list) else []:
        if isinstance(x, str) and x in left:
            out.append(left.pop(x))
        elif isinstance(x, dict) and _ID.fullmatch(str(x.get("id") or "")) and x.get("name"):
            ids = [i for i in x.get("ids") or [] if isinstance(i, str)]
            out.append({"id": x["id"], "name": str(x["name"]), "favourites": [left.pop(i) for i in ids if i in left]})
    return out + list(left.values())


def menu(store) -> list:
    favs = load(store)
    try:
        return arrange(favs, store.get_meta(FOLDERS_KEY))
    except Exception:
        return favs


def flat(items: list) -> list:
    """The favourites alone, in the menu's order."""
    return [f for x in items for f in (x["favourites"] if "favourites" in x else [x])]


def outline(items: list) -> list:
    """The menu as kept, and as the page reads it: ids, and folders as {id, name, ids}."""
    return [{"id": x["id"], "name": x["name"], "ids": [f["id"] for f in x["favourites"]]} if "favourites" in x else x["id"]
            for x in items]


def _folders(items: list) -> list:
    return [x for x in items if "favourites" in x]


def _folder_named(items: list, name) -> dict:
    """The folder of that name, made at the end when there is none: two never share a name, so that a file can use it."""
    name = folder_name(name)
    for x in _folders(items):
        if x["name"].casefold() == name.casefold():
            return x
    if len(_folders(items)) >= MAX_FOLDERS:
        raise FavouriteError("at most %d folders" % MAX_FOLDERS)
    items.append({"id": uuid.uuid4().hex[:12], "name": name, "favourites": []})
    return items[-1]


def _take(items: list, iid):
    """(what has that id, the list it was taken out of); (None, None) when it has gone."""
    for held in [items] + [x["favourites"] for x in _folders(items)]:
        for i, x in enumerate(held):
            if x["id"] == iid:
                return held.pop(i), held
    return None, None


def change(store, body: dict) -> dict:
    """One change to the list, on the engine thread, where the list as it stands is read: two browsers with the page open
    cannot undo each other. `op`:
    "save" (`favourite`, in its place or at the end; `folder`, if sent: an id, {name} for one by name, or null for none),
    "delete" (`id`), "move" (`id`, a favourite or a folder, to before `before`, or to the end, of `folder` or of the menu
    itself; what has gone since is left out of it), "folder" (`name`; `id` to rename one), "unfolder" (`id`: the folder
    goes, its favourites take its place), "import" (`file`)."""
    items, op, out = menu(store), body.get("op"), {}
    folders = {x["id"]: x for x in _folders(items)}
    if op == "save":
        f = clean_one(body.get("favourite"))
        out["id"] = f["id"]
        held = next((h for h in [items] + [x["favourites"] for x in folders.values()] if any(g["id"] == f["id"] for g in h)), None)
        if held is None:
            items.append(f)
            held = items
        else:
            held[[g["id"] for g in held].index(f["id"])] = f
        if "folder" in body:
            to = body["folder"]
            if isinstance(to, dict):
                to = _folder_named(items, to.get("name"))["favourites"]
            elif to is None:
                to = items
            elif isinstance(to, str) and to in folders:
                to = folders[to]["favourites"]
            else:
                raise FavouriteError("that folder is no longer there")
            if to is not held:
                held.remove(f)
                to.append(f)
    elif op == "delete":
        if body.get("id") not in folders:
            _take(items, body.get("id"))
    elif op == "move":
        to = body.get("folder")
        if to is None or (to in folders and body.get("id") not in folders):
            x, _ = _take(items, body.get("id"))
            if x is not None:
                dest = items if to is None else folders[to]["favourites"]
                dest.insert(next((i for i, y in enumerate(dest) if y["id"] == body.get("before")), len(dest)), x)
    elif op == "folder":
        name, same = folder_name(body.get("name")), folders.get(body.get("id"))
        if body.get("id") is not None and same is None:
            raise FavouriteError("that folder is no longer there")
        if any(x is not same and x["name"].casefold() == name.casefold() for x in folders.values()):
            raise FavouriteError("there is a folder with that name already")
        if same is None:
            same = _folder_named(items, name)
        same["name"], out["id"] = name, same["id"]
    elif op == "unfolder":
        if body.get("id") in folders:
            at = items.index(folders[body["id"]])
            items[at:at + 1] = folders[body["id"]]["favourites"]
    elif op == "import":
        out["added"] = add_file(items, body.get("file"))
    else:
        raise FavouriteError("unknown change")
    favs = clean(flat(items))
    store.set_meta(META_KEY, favs)
    store.set_meta(FOLDERS_KEY, outline(items))
    return dict(out, favourites=favs, menu=outline(items))


def to_file(items: list) -> dict:
    """The menu as a file. A folder is its name on each of its favourites, which an EMT without folders leaves out."""
    out = []
    for x in items:
        for f in x["favourites"] if "favourites" in x else [x]:
            out.append(dict({k: f[k] for k in ("name", "when", "state")}, **({"folder": x["name"]} if "favourites" in x else {})))
    return {FILE_KEY: 1, "favourites": out}


def add_file(items: list, data) -> int:
    """A file's favourites added to the menu, each to its folder there or a new one; how many. One held already, the same
    view on the same date, is not added again."""
    if not isinstance(data, dict) or data.get(FILE_KEY) != 1:
        raise FavouriteError("That is not a favourites file from EMT")
    held, n = [(f["when"], f["state"]) for f in flat(items)], 0
    file = [dict(f, id=None) if isinstance(f, dict) else f for f in data.get("favourites") or []]
    for f, c in zip(file, clean(file)):
        if (c["when"], c["state"]) not in held:
            (_folder_named(items, f["folder"])["favourites"] if f.get("folder") else items).append(c)
            n += 1
    return n
