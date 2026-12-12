"""Who hears about what: each open item to the right person, at the right time, with the right information, on the
right channel. This module only DECIDES. It sends nothing: outbox.py still delivers to the owner only, and opening
that up is a separate, reviewed change.

The items are the ones comms.collect() gathers for the morning brief. The team is clients/<brand>/team.yaml:

    team:
      - name: Riya
        role: media buyer
        gets: [ads]            # ads, creative, stock, profit, retention, seo, data, or all
        channel: whatsapp      # whatsapp, slack, teams or email (the channels outbox.py knows)
        urgent: now            # a P0 item goes out at once; anything else waits for the morning brief
        email: riya@agency.com # optional: if she also uses the console, people.yaml decides if she sees money
        see_money: false       # only read when she is not in people.yaml; off unless set

  right person   each item gets an area (ads, creative, stock...). It goes to everyone whose `gets` has that area,
                 and to everyone who gets `all` (the owner keeps the whole picture).
  right time     P0 for someone with `urgent: now` goes now; everything else goes in their morning brief.
  right info     a person who may not see money gets the item with costs, profit and margins taken out, by the same
                 rule the console uses (core/console/access.py). Ad spend, revenue and ROAS stay, as in the console.
  right channel  their `channel`.

No team.yaml: the owner gets everything, as before. An item nobody gets is listed as unassigned, never dropped.

    python -m core.alwayson.routing clients/<brand>             # preview this brand's open items
    python -m core.alwayson.routing clients/<brand> --example   # made-up items and team, to see the split
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from core.common import read_yaml_object

FILE = "team.yaml"
AREAS = ("ads", "creative", "stock", "profit", "retention", "seo", "data")
CHANNELS = ("whatsapp", "slack", "teams", "email")   # the channels outbox.py can deliver to
GENERAL = "general"

# The desk that raised an item says the most about its area (comms.collect and the owner_queue.json desks).
AGENT_AREA = {"media buyer": "ads", "performance analyst": "ads", "weekly moves": "ads", "aeo": "seo", "seo": "seo",
              "creative": "creative", "retention": "retention", "inventory": "stock", "stock": "stock",
              "founder": "profit", "finance": "profit"}
# Otherwise words in the title and the why, checked in this order (the first area that matches wins).
AREA_WORDS = (
    ("data", ("days old", "not come in", "sync", "failed", "token", "tracking", "pixel", "conversions pending")),
    ("stock", ("out of stock", "stock", "inventory", "restock", "reorder", "sku", "shipping", "courier", "rto")),
    ("creative", ("creative", "fatigue", "tired", "hook", "thumbnail", "video", "headline", "ugc")),
    ("retention", ("repeat", "retention", "win-back", "win back", "churn", "cohort", "subscriber")),
    ("profit", ("margin", "profit", "cogs", "discount", "refund", "break-even", "breakeven", "cash")),
    ("seo", ("seo", "aeo", "search", "google ranking", "organic")),
    ("ads", ("ad set", "adset", "campaign", "roas", "cpa", "budget", "spend", "meta", "audience", " ad ")),
)
# Card parts written as sentences around money (notify.card): dropped whole for a person who may not see money.
CARD_MONEY_TEXT = ("money", "explain")


@dataclass(frozen=True)
class Person:
    name: str
    role: str
    gets: tuple[str, ...]
    channel: str
    urgent_now: bool
    sees_money: bool


@dataclass
class Inbox:
    person: Person
    now: list[dict] = field(default_factory=list)
    brief: list[dict] = field(default_factory=list)


@dataclass
class Routed:
    inboxes: list[Inbox]
    unassigned: list[dict]
    problems: list[str]


OWNER_ONLY = Person(name="Owner", role="owner", gets=("all",), channel="email", urgent_now=False, sees_money=True)


# ------------------------------------------------------------------ the team
def _money_for(raw: dict, root: Path | None) -> bool:
    """Owner: yes. In people.yaml: the console's own rule. Otherwise their see_money, off unless set to true."""
    if str(raw.get("role") or "").strip().lower() == "owner":
        return True
    email = str(raw.get("email") or "").strip().lower()
    if root is not None and email:
        from core.console import access
        d = access.load(root)
        known = next((p for p in d["people"] if p["email"] == email), None)
        if known:
            return access.sees_money(root, {"role": known["role"], "email": email}, d)
    return raw.get("see_money") is True


def _person(raw: object, n: int, root: Path | None) -> tuple[Person | None, list[str]]:
    if not isinstance(raw, dict) or not str(raw.get("name") or "").strip():
        return None, [f"team entry {n} has no name, so it was left out"]
    name = str(raw["name"]).strip()
    problems: list[str] = []
    gets_raw = raw.get("gets") or []
    gets_list = [gets_raw] if isinstance(gets_raw, str) else gets_raw if isinstance(gets_raw, list) else []
    gets = tuple(dict.fromkeys(str(g).strip().lower() for g in gets_list))
    bad = [g for g in gets if g not in AREAS + ("all",)]
    if bad:
        problems.append(f"{name}: unknown area {', '.join(bad)} (use {', '.join(AREAS)} or all)")
    gets = tuple(g for g in gets if g not in bad)
    if not gets:
        problems.append(f"{name}: gets nothing, so they were left out")
        return None, problems
    channel = str(raw.get("channel") or "").strip().lower()
    if channel not in CHANNELS:
        problems.append(f"{name}: channel '{channel}' is not one of {', '.join(CHANNELS)}, so they were left out")
        return None, problems
    urgent = str(raw.get("urgent") or "").strip().lower()
    if urgent not in ("", "now", "brief"):
        problems.append(f"{name}: urgent '{urgent}' should be now or brief; using brief")
    return Person(name=name, role=str(raw.get("role") or "").strip().lower(), gets=gets, channel=channel,
                  urgent_now=urgent == "now", sees_money=_money_for(raw, root)), problems


def team_from(people: object, root: Path | None = None) -> tuple[list[Person], list[str]]:
    """Clean a team list. A bad entry is left out and named in problems, never guessed."""
    team: list[Person] = []
    problems: list[str] = []
    if not isinstance(people, list):
        return team, (["team.yaml has no team list"] if people is not None else [])
    for n, raw in enumerate(people, 1):
        p, why = _person(raw, n, root)
        problems += why
        if p:
            team.append(p)
    return team, problems


def load_team(root: Path) -> tuple[list[Person], list[str]]:
    """This brand's team and anything wrong in team.yaml. No file: an empty team (the owner gets everything)."""
    root = Path(root)
    raw = read_yaml_object(root / FILE)
    if not raw and (root / FILE).is_file():
        return [], ["team.yaml could not be read, so the owner gets everything"]
    return team_from(raw.get("team"), root)


# ------------------------------------------------------------------ the items
def area_of(item: dict) -> str:
    """The item's own area if a desk set one, then the desk's, then words in it; general when nothing fits."""
    own = str(item.get("area") or "").strip().lower()
    if own in AREAS:
        return own
    agent = str(item.get("agent") or "").lower()
    for key, area in AGENT_AREA.items():
        if key in agent:
            return area
    card = item.get("card") or {}
    text = f" {item.get('title') or ''} {card.get('why') or ''} ".lower()
    for area, words in AREA_WORDS:
        if any(w in text for w in words):
            return area
    return GENERAL


def for_reader(item: dict, sees_money: bool) -> dict:
    """The item as this person may read it. Without money: costs, profit and margins taken out (access.scrub)."""
    if sees_money:
        return dict(item)
    from core.console import access
    out = dict(item)
    out["facts"] = access.scrub(item.get("facts") or {})
    card = {k: v for k, v in (item.get("card") or {}).items() if k not in CARD_MONEY_TEXT}
    out["card"] = access.scrub(card)
    out.pop("rubric", None)   # its cost axis is a money judgement
    return out


def route(items: list[dict], team: list[Person], problems: list[str] | None = None) -> Routed:
    """Split the open items by person. Items keep comms.collect's order (P0 first)."""
    people = team or [OWNER_ONLY]
    inboxes = [Inbox(p) for p in people]
    unassigned: list[dict] = []
    for it in items:
        if it.get("kind") == "skip":
            continue
        area = area_of(it)
        hit = False
        for box in inboxes:
            p = box.person
            if area not in p.gets and "all" not in p.gets:
                continue
            hit = True
            shown = {**for_reader(it, p.sees_money), "area": area}
            (box.now if p.urgent_now and it.get("priority") == "P0" else box.brief).append(shown)
        if not hit:
            unassigned.append({**it, "area": area})
    return Routed(inboxes=inboxes, unassigned=unassigned, problems=list(problems or []))


# ------------------------------------------------------------------ preview
def text_for(box: Inbox) -> str:
    """What this person would get, in plain words. Nothing here is sent."""
    p = box.person
    lines = [f"{p.name} ({p.role or 'team'}) on {p.channel}"]
    for label, rows in (("Right now", box.now), ("In the morning brief", box.brief)):
        if rows:
            lines.append(f"  {label}:")
            lines += [f"    [{it.get('priority', 'P4')}] {it.get('title', '')} ({it['area']}"
                      f"{', needs a yes' if it.get('needs_yes') else ''})" for it in rows]
    if not box.now and not box.brief:
        lines.append("  Nothing today.")
    if not p.sees_money:
        lines.append("  Costs, profit and margins hidden.")
    return "\n".join(lines)


def as_json(r: Routed) -> dict:
    return {"people": [{"name": b.person.name, "role": b.person.role, "channel": b.person.channel,
                        "sees_money": b.person.sees_money, "now": b.now, "brief": b.brief} for b in r.inboxes],
            "unassigned": r.unassigned, "problems": r.problems}


# Made up, for --example and the tests: one item per kind of desk.
EXAMPLE_ITEMS = [
    {"id": "ex-1", "agent": "Media buyer", "kind": "change", "needs_yes": True, "priority": "P0", "score": 8.9,
     "title": "Pause ad set Broad 25-34: 3 days of spend and no sale",
     "card": {"title": "Pause ad set Broad 25-34", "why": "No purchase since Monday", "money": "Profit at stake 2,100"},
     "facts": {"spend_3d": 4200, "purchases": 0, "profit_at_stake": 2100}},
    {"id": "ex-3", "agent": "Inventory desk", "kind": "notice", "needs_yes": False, "priority": "P0", "score": 8.6,
     "title": "Red tote runs out of stock in 4 days at this pace",
     "card": {"why": "12 left, selling 3 a day"}, "facts": {"units_left": 12, "per_day": 3, "gross_margin_pct": 52}},
    {"id": "ex-2", "agent": "Creative desk", "kind": "suggestion", "needs_yes": False, "priority": "P2", "score": 5.6,
     "title": "The gift-box video is tired: clicks down 40% in a week",
     "card": {"why": "The same people have seen it 6 times"}, "facts": {"frequency": 6.1, "ctr_change_pct": -40}},
    {"id": "ex-5", "agent": "System", "kind": "notice", "needs_yes": False, "priority": "P2", "score": 5.0,
     "title": "Meta data is 3 days old: the sync failed", "card": {"why": "The token expired"}, "facts": {"days_old": 3}},
    {"id": "ex-4", "agent": "Retention desk", "kind": "suggestion", "needs_yes": True, "priority": "P3", "score": 4.1,
     "title": "Send a win-back message to 230 customers who have not bought in 90 days",
     "card": {"why": "They bought twice before"}, "facts": {"customers": 230}},
]
EXAMPLE_TEAM = [
    {"name": "Owner", "role": "owner", "gets": ["all"], "channel": "email"},
    {"name": "Riya", "role": "media buyer", "gets": ["ads", "data"], "channel": "whatsapp", "urgent": "now"},
    {"name": "Kabir", "role": "designer", "gets": ["creative"], "channel": "slack"},
    {"name": "Meera", "role": "operations", "gets": ["stock"], "channel": "email", "urgent": "now"},
]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.alwayson.routing",
                                 description="Preview who would get which item, and when. Sends nothing.")
    ap.add_argument("brand", help="the brand folder, e.g. clients/example-brand")
    ap.add_argument("--example", action="store_true", help="made-up items, and a made-up team if team.yaml is missing")
    ap.add_argument("--json", action="store_true", help="print JSON instead of text")
    a = ap.parse_args(argv)
    root = Path(a.brand)
    team, problems = load_team(root)
    if a.example:
        items = EXAMPLE_ITEMS
        if not team:
            team, problems = team_from(EXAMPLE_TEAM)
    else:
        from core.alwayson import comms, store
        items = comms.collect(root, store.connect(root))
    r = route(items, team, problems)
    if a.json:
        print(json.dumps(as_json(r), indent=2, default=str))
        return 0
    print("\n\n".join(text_for(b) for b in r.inboxes))
    if r.unassigned:
        print("\nNobody gets: " + "; ".join(str(i.get("title")) for i in r.unassigned))
    for x in r.problems:
        print(f"team.yaml: {x}")
    print("\nPreview only: nothing was sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
