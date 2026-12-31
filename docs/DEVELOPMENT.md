# Development

## Branches

| Branch | Holds | Merged via |
|---|---|---|
| `main` | Released. Every commit is a version that has run on real hardware. | PR from `dev` |
| `dev` | Integration. Complete work, testable on other machines, not yet released. | PR from a work branch |
| `fix/…` `feat/…` `chore/…` | One change in progress. Short-lived; deleted after merge. | PR to `dev` |

Branch names say what kind of change it is: `fix/rate-line-zero-on-current-day`, `feat/gas-meter`,
`chore/update-dependencies`, `docs/…` (the same as v4's).

Nothing is committed straight to `main` or `dev`, including by the repository owner. The rule holds
when there is one developer for the same reason it holds when there are five: the PR is where the
diff gets read as a whole, and a change that was obvious while writing it stops being obvious a
month later.

```bash
git switch dev
git switch -c feat/storage-readonly-connections
# ... commits ...
git push -u origin feat/storage-readonly-connections
# open PR → dev
```

## Running the tests

```bash
pip install -r requirements.txt pytest       # in a virtualenv OUTSIDE the repository
bash run_tests.sh                            # the whole suite: each test file in its own process
bash run_tests.sh -k settle                  # extra arguments go to pytest, for every file
```

Always through `run_tests.sh`: it links the modules into `tests/` and runs each file on its own,
because several install `sys.modules` stubs at import; a plain `pytest tests/` collides at collection.
Everything runs against temporary SQLite databases — no Home Assistant, no Octopus, no real data. A
few tests drive the pages' JavaScript in Node, and skip without `node` on the `PATH` (CI skips 8). CI
runs the suite on every PR (Python 3.12, the add-on's), and on `main` on 3.12 and 3.13.

A PR into `dev` or `main` merges only once its checks pass: `tests (3.12)`, both `Analyze` jobs and
`CodeQL`. The rulesets (Settings → Rules) name them, so renaming one, or moving to another Python, means
changing the rulesets too, or nothing can merge. There is no bypass: if a check is broken for a reason
outside EMT, take it off the ruleset, merge, and put it back.

## Looking at a change in the browser

```bash
python .build/demo_db.py ~/emt-demo                  # a made-up household, the same every time
python .build/serve_local.py ~/emt-demo              # http://127.0.0.1:8766
```

`serve_local.py` runs the web server against `<dir>/blocks.db`, with an event loop for the engine's
writes — no Home Assistant, no Octopus, so nothing new arrives: the pages show what the database
holds, and their writes work. Point it at a **copy** of a backup's `blocks.db` to see real history;
never the live file. It runs **no `engine_startup` and no engine tick**, so it cannot show what a new
install does: startup makes a fresh install's config period, which decides the setup wizard's save.
That path is `tests/test_fresh_install.py` — the real startup on an empty folder, the wizard's
requests through the real routes.
For EMT reading real sensors, run it standalone against a Home Assistant (the README's *Standalone
Docker*) or as a local add-on (below).

## Testing a branch on another machine

Home Assistant's add-on store reads a repository's **default branch**; there is no branch selector.
So `dev` is not installable from the store, and that is fine — the documented way to test an
unreleased branch is a **local add-on**.

On each test machine, clone into the add-ons directory and check out the branch:

```bash
cd /addons                      # or /addons/local, depending on your install
git clone https://github.com/RGx01/EMT.git emt
cd emt
git switch dev
```

Home Assistant then offers it as a *Local add-on*, separate from anything installed from a store
repository. To pick up new commits: `git pull`, then rebuild the add-on from its page.

If a released version is already installed from a repository, stop it first: both would be the
same add-on (`emt`), sharing one name in the sidebar.

**The slug is the add-on's identity.** Home Assistant names a local add-on `local_<slug>` and keeps its
data under that name, so a pull that changes `config.yaml`'s `slug:` makes it a **different add-on**,
and the old one's data does not follow. The slug became `emt` on 2 Nov 2026 (it was `emt_soak`): a
clone made before that, such as the Pi soak's `local_emt_soak`, keeps its data only if its local
`config.yaml` keeps `slug: "emt_soak"` — edit it after the pull, before rebuilding.

## Screenshots

`docs/screenshots/` is taken from a made-up household, never a real install: `python
.build/demo_db.py <dir>` writes it (seeded — the same database every time), and a local server on that
directory serves it (`EMT_INSTANCE_NAME=Demo python .build/serve_local.py <dir>`, so the footer
names no machine). Take each page at
about 1440 × 900, dark theme, the page only.

## The repositories

| Repository | Holds |
|---|---|
| `RGx01/EMT` (this one, public) | EMT from 2 Nov 2026, when its history was rewritten clean of real account details |
| `RGx01/EMT_beta` (public) | The betas from the first release on: this repository's `dev` plus two commits that make it the separate add-on "EMT (beta)" (*Betas*, below). Its betas are tagged and released there. Issues off. |
| `RGx01/EMT-archive` (private) | The same work before that: its issues and PRs. A `#NNN` in a history document, or `RGx01/EMT-archive#NNN` in a commit message, is there. |
| `RGx01/energy-meter-tracker-addon` (public) | v4 from 10 Nov 2026, when it was recreated as one commit: 4.5.25's runtime files, no tests or docs. Ended at 4.5.26 (30 Nov 2026), the farewell release pointing to EMT. Issues and wiki are off; v4's reports come here. |
| `RGx01/energy-meter-tracker-addon-archive` (private) | v4 before that: its history, issues, PRs, wiki and tests, and `docs/ROADMAP_archive.md`, which records why v4's decisions were made. A v4 `#NNN` is there. |

Never push from a clone of either archive to a public repository: the archives' history still holds
what was scrubbed. A v4 fix is tested in the v4 archive's clone, which has the tests, then carried to
the public repository's files by a PR there.

## Releasing

Versions are CalVer, `YYYY.M.PATCH`, the month the release's: `2026.12.0` (the first release, 1 December
2026), `2026.12.1`, `2027.1.0`. A beta is `-bN` on the version it leads to: `2027.1.0-b1`, `2027.1.0-b2`, then
`2027.1.0`. `_version_key` (`web/server.py`) sorts a beta before its release. The betas before the first
release were `2026.11.0b1` to `2026.11.0b33`; they never led to a `2026.11.0`.

**The dash, from `2026.12.12-b1` (14 Dec 2026).** Betas had no dash up to `2026.12.11b4`. Home Assistant's update entity compares versions with AwesomeVersion, which reads
`2026.12.11b4` as no newer than `2026.12.11b3`: the store offered only the first beta of each round, and the
rest needed `ha apps update` on the command line. With the dash (`2026.12.11-b4`) it orders them, `-b10` above
`-b9` too; so does `_version_key`. Not `2026.12.11.4`: `_version_key` reads three parts, so that would be the
release `2026.12.11` to the update notice.

**`main` takes releases only.** Home Assistant's add-on store reads `config.yaml` on a repository's default
branch and has no beta channel, so anything merged to `main` reaches every install. Until the first
release that was every beta (b1 to b33); from it, betas come from **`RGx01/EMT_beta`** (below).

1. On a branch from `dev`: `config.yaml`'s `version:`, and `CHANGELOG.md`'s `[Unreleased]` heading is
   **renamed** to that version with its date (`## [2026.12.0] — 2026-12-01`), leaving no `[Unreleased]`
   above it: the add-on store shows the top of the file, and an empty one there made b30 read as
   unreleased. The next change's entry adds the heading back. `tests/test_changelog_shape.py` checks it,
   and on a PR into `main` that no `[Unreleased]` heading is left at all. PR to `dev`, merge.
2. PR `dev` → `main`; the PR body is the release note. Merge once its **CodeQL** check is green with no new alerts (below).
3. Tag `main` and push the tag: `git tag -s v2026.12.0 -m 2026.12.0 && git push origin v2026.12.0`.
4. A GitHub release on the tag, a full release marked **Latest**.

A supervised install sees the update from `config.yaml` on `main`. A standalone install has no store: its
*update available* notice reads this repository's GitHub releases (`/api/update-check`) — the latest
release, or, on a beta, the newest of the last 20 including pre-releases. So step 4 is what tells
standalone users.

### Betas: `RGx01/EMT_beta`

A separate public repository, so a beta reaches only those who add it. Its `main` is this repository's
`dev` plus **two commits** that make it its own add-on beside EMT: the first gives it its name "EMT (beta) —
Energy Meter Tracker", slug `emt_beta`, direct port **8090**, sidebar "EMT beta", its `repository.json` and a
README banner; the second (24 Nov 2026) points the update notice at EMT_beta's releases
(`web/server.py` `_RELEASES_API`). `tests/test_beta_manifest.py` pins both. Everything else — the code's
links to this repository's issues included — is EMT's. A different slug is a different add-on (the slug
rule, above): a tester moves between EMT and EMT (beta) with a backup and a restore.

A beta is versioned, tagged and released **on EMT_beta** (24 Nov 2026), not here: this repository's
`dev` keeps its `[Unreleased]` changelog section building to the next release, and its `config.yaml` the
last release's version.

1. In a clone of EMT_beta with this repository as a second remote (`emt`): `git fetch emt && git merge
   emt/dev`. The two commits stay on top; a conflict is only ever in the lines they change. **Then read
   the top of `CHANGELOG.md`:** git merges this repository's new `[Unreleased]` entries in **without a
   conflict, under the last beta's heading** (b35's entry landed under b34's, 25 Nov 2026), so move
   them under the new beta's heading in step 2.
2. Set the beta's version in EMT_beta's `config.yaml` — `-b1`, `-b2`, … on the version it leads to — and
   rename its `[Unreleased]` heading `## [<version>] — <date>` (`tests/test_changelog_shape.py`, and the
   store shows the top of the changelog); run the suite, commit, push its `main`.
3. Tag it there (`git tag -s vX -m X`) and make a GitHub release on EMT_beta marked **Latest** (24 Nov 2026:
   everything there is a beta, so the newest is its latest; GitHub's Latest cannot be a pre-release), its
   notes this repository's `[Unreleased]` section. A beta install's update notice reads EMT_beta's whole
   release list; a stable install asks this repository's `/latest`, never EMT_beta's.

**EMT_beta always carries a beta version**, never a release's number, even when its code is exactly a
release's (8 Dec 2026). To bring it in line after a release, merge this repository's `main` and make the
next beta: after `2026.12.12`, `2026.12.13-b1`, with a changelog heading of its own above the release's.
A release number there reads as a release on the beta add-on. EMT_beta's clone also fetches this
repository's tags, so a tag of the same name already exists locally and points at this repository's
commit. Before tagging a beta, check `git tag -l` for its name.

Its issues are off: beta reports come here, saying it is a beta.

## CodeQL

CodeQL (Python and the workflows) runs from our own workflow, `.github/workflows/codeql.yml`: on pull
requests **into `dev` and `main`**, pushes to both, and weekly. Until 20 Nov 2026 it was GitHub's default
setup, which scans PRs into `main` only, so a new alert first showed at the `dev` → `main` PR (2 Nov 2026,
#28, fixed in #29; 20 Nov 2026, three in the sign-in on #176, fixed in #177). The default setup must stay
**off** (Settings → Advanced Security → CodeQL analysis): GitHub refuses the workflow's results while it is
on. The workflow uses the default setup's categories, so its alerts carried over.

A **medium** alert does not fail the check: the repository's failure threshold is High, so the check is
green and the alert is an annotation on the PR ("N new alerts in code changed by this pull request"). Read
the check's summary, not only its colour.

When there is one: read the alert (the check's annotation, or Security → Code scanning, filtered to the
PR) and fix it on the PR's own branch. CodeQL does not count a check made inside a helper function as a
guard on the caller's path — put the containment check (resolved path, `startswith` the folder) in the
function that uses the path; for a redirect, build the target on a constant (`"/" + path[1:]`). Dismiss an
alert only with a reason (Security → Code scanning → the alert → *Dismiss alert*).

## A contributor's PR

Merge it into `dev` with **Squash and merge**. `main` takes signed commits only and `dev` does not ask for
them, so an ordinary merge can put a contributor's unsigned commit into `dev` unnoticed, and it then stands
in the way of the next `dev` → `main` PR. A squash makes one new commit, which GitHub signs, and keeps the
contributor as its author. If the PR was opened against `main`, retarget it to `dev` first (*Edit* next to
its title).

If an unsigned commit is already in `dev`, only that commit reaching `main` clears it: squashing the
release instead leaves it between the two branches, in the way of every later release. On 31 Dec 2026
(#444) the commit sat directly on `main`'s tip, so a PR of it alone went into `main` as a merge commit,
with *Require signed commits* off in `main`'s ruleset for the merge and back on straight after (#450).

## Dependabot

Two kinds of PR, and they arrive on different branches:

- **Version updates** (weekly, grouped; pypdf on its own) open against `dev`, as `dependabot.yml`'s
  `target-branch` says.
- **Security updates** (as soon as an advisory lands) open against `main`: GitHub raises them on the
  default branch and they ignore `target-branch`. **Retarget one to `dev` before merging** (*Edit* next
  to the PR's title, then the base branch). Merged on `main`, it puts a commit there that `dev`
  lacks, and the next `dev` → `main` PR conflicts — 2 Nov 2026, #12 and #14; #16 merged `main` back.

If one is merged on `main` anyway, merge `main` into a branch from `dev`, keep `dev`'s side of any
conflict, and PR it to `dev` as a merge commit (not squashed — a squash loses the link to `main`).

## A pypdf bump

`bill_parser` reads a PDF bill's text through pypdf and parses it with regular expressions, so a
pypdf release can change a parsed figure without an error, and the parser's tests (placeholder
text) cannot see it. Dependabot raises pypdf on its own PR; merge it only once the bill gate passes,
run against bills kept **outside the repo** — no bill, redacted or not, and no snapshot is committed:

```bash
python3 -m venv ~/pypdf-old && ~/pypdf-old/bin/pip install pypdf==<pinned>
~/pypdf-old/bin/python .build/pypdf_gate.py snapshot ~/bills
python3 -m venv ~/pypdf-new && ~/pypdf-new/bin/pip install pypdf==<candidate>
~/pypdf-new/bin/python .build/pypdf_gate.py compare ~/bills --against <pinned>
```

The parser needs nothing but pypdf, so two throwaway environments outside the repo are enough.

`compare` exits 1 if any bill parses differently, naming each by a hash and each difference by its
field — never a value. The snapshots live in `<bills>/.pypdf-snapshots/`.

## Before opening a PR

- The full suite passes through `run_tests.sh` (above); CI runs it again on the PR.
- A change to timing, the engine's loop or the store is soaked on a Pi as well (the owner's soak,
  `.build/soak.py`): ARM and SD-card I/O are the target's real constraints, and a timing-sensitive
  test that passes on a laptop proves little.
- **A PR that removes code satisfies the deletion protocol**
  ([architecture §4a](history/design/EMT-v5_architecture.md)): AST trace, suite green, **one deletion per
  commit**, evidence in the message rather than intention. A reviewer should be able to revert a
  single sha if the removal turns out to have been load-bearing.
- Figures quoted in a commit message or doc name their source and date.
- No probe or scratch file is included — `.gitignore` anchors `/*probe*.py` at the repo root only,
  so a deliberately committed `tests/..._probe.py` is kept while a throwaway at the root is ignored.