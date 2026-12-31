# Favourite charts

*29 Dec 2026. Built.*

The user: a favourite "allows user to return to the chart with all its settings to be quickly accessed from the charts
menu (as a sub item)"; and later, "wouldn't it be simpler for it to work in the same way as bar colours work? i.e. store
the favourites and their configuration in the db, potentially exportable/importable via JSON, potentially order-able in
a UI".

## 1. What it is

- **Usage Stats alone.** Billing and Heatmaps have few settings, so they are fixed lines in the menu, with Usage Stats,
  above the favourites.
- **One list for everyone on this EMT**, in the store's meta (`favourite_charts`), so it is in the backups. A list each
  was considered; the user: "I don't think it needs to be customisable by user on the same HA instance".
- **One change at a time.** The page sends a save, a removal or a move, not the list: with one list and two browsers
  open, a whole list sent back would undo the other's change.
- **Its own file.** The eras and colours file replaces what is there; a favourites file adds to it.

## 2. What a favourite holds

- **The settings its view reads** (`barFavState`), and no others. Opening a favourite does not change what another view
  was set to, and changing something the view does not show is not a change to it.
- **Not the EV Split switch**, which is for every chart, nor the chart's height.
- **Not the date on screen.** It has `when`: today, yesterday, tomorrow, this billing period or month, or always the one
  shown. Moving to another day is not a change.
- **All years** means those there are when it is opened, so a new year joins. The latest year alone follows on too.
- **Tomorrow** is there only with a plan. The page asks for the plan first, and says so if it opens on today instead.

## 3. The star

- **☆** adds: a name made from the settings, to edit, and what it opens on. **★** edits or removes, in the same box: one
  click does not remove what others use.
- **Update** and **Save as new** once a favourite's settings differ from what is kept. The user's first idea was + and −;
  a + to save a change reads as adding another.
- **Undo** after an Update, until the reader goes to another chart (31 Dec 2026, the user). It saves the favourite as it was and
  leaves the settings on screen, so Update and Save as new are back. It goes if anything else changes the favourite.
- **Each day its own.** The same chart can be kept for today, tomorrow and yesterday, so on HH the star is an empty one on
  any of those days that has no favourite. On other days the favourite stays on screen: it has only been moved. The box
  also has **Save as new**, for a fixed date. (b16 took the chart as a favourite whatever the day; the user: "It won't let
  me add a favourite HH cost chart for today and another for tomorrow".)
- Going to another view leaves the favourite.
- **Something it names has gone** (a device, a tariff, an era): it opens as near as it can and says what is missing.
  Nothing is removed for it.

## 4. Folders and the padlock

31 Dec 2026, the user: "could the users favourites be organised into folders? could we put a padlock like on the overview
card so users can drag favourites into different order or into a new folder?". Offered: folders arranged in the ⚙︎ panel
alone; the padlock in the menu as well (chosen); headings that do not fold.

- **One level.** A folder goes in no folder. Folders and loose favourites share one order.
- **A record of its own** (`favourite_folders`): the menu's outline, ids in order, a folder as `{id, name, ids}`. The list of
  favourites is as it was, in the same order, so an EMT from before folders still reads it. `favourites.arrange` puts the two
  together: a favourite the outline does not name goes at the end, a name with no favourite is dropped.
- **A move, not an order.** The page sends what moved, to which folder and before what, as each change is one change (§1).
- **The padlock is on Charts alone**, where the page can redraw the menu. While it is open a line is not a link, so a drag
  that misses does not change the chart. Every folder is open then, to be dropped into.
- **A drag moves nothing until it ends.** A line shows the place: the list does not shift under the pointer, and the grip keeps
  the pointer on a phone. Escape stops it. The arrow keys go through the same places (`favSlots`).
- **Removing a folder** leaves its favourites in its place. Two folders never share a name, so a file can name the folder.
- **Which are closed** is each browser's own; one closed takes the accent colour when the favourite on screen is in it.

## 5. The menu

Open on Charts, folded elsewhere with an arrow to open it. Each line is a link, `/charts?fav=<id>`, that works from
anywhere, such as a Home Assistant dashboard. With Charts already open it changes in place. The address loses its `fav`
once used, so a reload keeps what has been changed since.
