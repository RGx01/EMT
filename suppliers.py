"""
suppliers.py — the supplier registry, in one place.

The engine's supplier gate decides whether an API-backed mode is permitted at all; the import gate
(v4import/gate.py) decides whether a backup's supplier is one this build understands. The setup
wizard's list (WIZ_SUPPLIERS, meter_config.html) is built from wizard_list() here, so the two cannot
drift. Adding a Kraken-platform supplier = an entry in SUPPLIERS.

Its own module so the import gate can read it without importing the engine.

Each Kraken supplier runs Octopus's platform on a host of its own, and signs in one of two ways
(EDF support design, 3 Dec 2026, docs/design/EMT-v5_edf_support_design.md):
  "key"   — an API key: REST as the Basic username, GraphQL's token from {APIKey}. Octopus.
  "login" — email and password: GraphQL's token from {email, password}, sent as `JWT <token>` on
            REST too. EDF regenerates its API key and it cannot be read back, so a stored key would
            stop working without warning; the login does not.
"""

import re

OCTOPUS_HOST = "https://api.oegb-kraken.energy"   # kraken_api_client.DEFAULT_BASE_URL
EDF_HOST = "https://api.edfgb-kraken.energy"

# What a supplier is asked beyond the meter (the account credits design §7a, 10 Dec 2026):
#   account_credits — the account's credits (Kraken's own `account.transactions`), on the bill;
#   octoplus_events — the events joined and the Octopoints held (Octopus's app backend).
# EDF has neither until an EDF account's answer has been seen: its credits are very likely Kraken's
# too, but what its re-bill entries look like is not known, and a wrong guess puts money on the bill.
SUPPLIERS = {
    "octopus": {"label": "Octopus Energy", "host": OCTOPUS_HOST, "auth": "key",
                "account_credits": True, "octoplus_events": True},
    "edf":     {"label": "EDF",            "host": EDF_HOST,     "auth": "login",
                "account_credits": False, "octoplus_events": False},
}

API_CAPABLE = frozenset(SUPPLIERS)

# The deliberate local-metering-only answer ("My supplier isn't listed").
LOCAL_ONLY = "not-listed"

# Free text naming EDF: "edf" as a word of its own, so a name with those letters inside another
# word ("needful power") is not read as EDF.
_EDF_WORD = re.compile(r"(?<![a-z])edf(?![a-z])")


def normalize(supplier) -> str:
    """A stored or submitted supplier (possibly legacy free text like 'Octopus Energy', or empty for
    a v2 user) as a registry key. Empty → ''. Free text naming no listed supplier → 'not-listed'."""
    v = (supplier or "").strip().lower()
    if not v:
        return ""
    if "octopus" in v:
        return "octopus"
    if v in SUPPLIERS or v == LOCAL_ONLY:
        return v
    if _EDF_WORD.search(v):
        return "edf"
    return LOCAL_ONLY


def host(supplier):
    """The supplier's API host, or None for one with no API."""
    s = SUPPLIERS.get(normalize(supplier))
    return s["host"] if s else None


def auth(supplier):
    """'key' or 'login', or None for a supplier with no API."""
    s = SUPPLIERS.get(normalize(supplier))
    return s["auth"] if s else None


def label(supplier):
    """The supplier's name for the page; 'your supplier' when there is none."""
    s = SUPPLIERS.get(normalize(supplier))
    return s["label"] if s else "your supplier"


def offers(supplier, capability: str) -> bool:
    """Whether `supplier` is asked for `capability` ('account_credits', 'octoplus_events')."""
    s = SUPPLIERS.get(normalize(supplier))
    return bool(s and s.get(capability))


def supplier_for_host(base_url):
    """The registry key whose host this is, or None. Credentials store the host they were saved
    with; this names the supplier from it."""
    b = (base_url or "").strip().rstrip("/").lower()
    if not b:
        return None
    for key, s in SUPPLIERS.items():
        if s["host"].lower() == b:
            return key
    return None


def wizard_list():
    """The setup wizard's supplier list, in its order: every API supplier, then local only."""
    out = [{"key": k, "label": s["label"], "api": True, "login": s["auth"] == "login"}
           for k, s in SUPPLIERS.items()]
    out.append({"key": LOCAL_ONLY, "label": "My supplier isn't listed / local metering only",
                "api": False, "login": False})
    return out
