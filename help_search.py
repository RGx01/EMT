"""The help's search index: each help page's cards, and the subheadings inside them, as plain text.

A card is a `.help-section`; its title is its `.card-title`, and each `<h3>` in it starts a part of its
own, so a long card (Eras and chapters) is found by the part that says it. A part's anchor is the id the
markup gives it, or one made from its title the way `help_base.html`'s `helpSlug` makes it on the page:
`h-` and the card's title, then `--` and the subheading's. The two must agree, or a result's link lands at
the top of the page.
"""
import re
from html.parser import HTMLParser

_SKIP = {"style", "script"}
_BLOCK = {"p", "li", "ul", "ol", "div", "h3", "h4", "br", "tr", "td", "th", "pre", "table"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


def slug(text):
    """`helpSlug` in help_base.html: lower case, each run of anything but a-z and 0-9 one dash."""
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def _squash(parts):
    return re.sub(r"\s+", " ", "".join(parts)).strip()


class _Cards(HTMLParser):

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = []          # [{"title", "id", "parts": [{"sub", "id", "text": [...]}]}]
        self._depth = 0          # open elements
        self._card_at = None     # the depth the open card's div is at
        self._grab = None        # ("title" | "sub", depth) while reading a title
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _BLOCK:
            self.handle_data(" ")        # </li><li> with nothing between must not join two words
        if tag in _VOID:
            return
        self._depth += 1
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag in _SKIP:
            self._skip += 1
        elif tag == "div" and "help-section" in classes and self._card_at is None:
            self._card_at = self._depth
            self.cards.append({"title": [], "id": a.get("id"), "parts": [{"sub": None, "id": None, "text": []}]})
        elif self._card_at is not None and self._grab is None:
            if "card-title" in classes:
                self._grab = ("title", self._depth)
            elif tag == "h3":
                self.cards[-1]["parts"].append({"sub": [], "id": a.get("id"), "text": []})
                self._grab = ("sub", self._depth)

    def handle_endtag(self, tag):
        if tag in _BLOCK:
            self.handle_data(" ")
        if tag in _VOID:
            return
        if tag in _SKIP and self._skip:
            self._skip -= 1
        if self._grab and self._grab[1] == self._depth:
            self._grab = None
        if self._card_at == self._depth:
            self._card_at = None
        self._depth -= 1

    def handle_data(self, data):
        if self._card_at is None or self._skip:
            return
        card = self.cards[-1]
        if self._grab and self._grab[0] == "title":
            card["title"].append(data)
        elif self._grab:
            card["parts"][-1]["sub"].append(data)
        else:
            card["parts"][-1]["text"].append(data)


def entries(html):
    """The help page's parts, in page order: {"title", "sub", "anchor", "text"}; `sub` is None for a
    card's own text, before its first subheading."""
    p = _Cards()
    p.feed(html)
    p.close()
    out = []
    for card in p.cards:
        title = _squash(card["title"])
        card_id = card["id"] or "h-" + slug(title)
        for part in card["parts"]:
            sub = None if part["sub"] is None else _squash(part["sub"])
            text = _squash(part["text"])
            if sub is None and not text:
                continue
            anchor = card_id if sub is None else (part["id"] or card_id + "--" + slug(sub))
            out.append({"title": title, "sub": sub, "anchor": anchor, "text": text})
    return out
