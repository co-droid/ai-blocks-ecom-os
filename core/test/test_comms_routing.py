"""Comms routing: each open item to the right person, at the right time, with the right information, on the right
channel (core/alwayson/routing.py). Synthetic data only; nothing is sent."""

from __future__ import annotations

import json

import yaml

from core.alwayson import routing

ITEMS = routing.EXAMPLE_ITEMS


def team(*rows, root=None):
    t, problems = routing.team_from(list(rows), root)
    return t, problems


def box(r, name):
    return next(b for b in r.inboxes if b.person.name == name)


def ids(rows):
    return [x["id"] for x in rows]


# ------------------------------------------------------------------ no team: same as before
def test_no_team_file_owner_gets_everything_with_money(tmp_path):
    t, problems = routing.load_team(tmp_path)
    assert t == [] and problems == []
    r = routing.route(ITEMS, t)
    assert [b.person.name for b in r.inboxes] == ["Owner"]
    owner = r.inboxes[0]
    assert ids(owner.brief) == [i["id"] for i in ITEMS] and owner.now == []
    assert owner.brief[0]["facts"]["profit_at_stake"] == 2100 and r.unassigned == []


# ------------------------------------------------------------------ right person
def test_area_from_desk_then_words():
    assert routing.area_of({"agent": "Media buyer", "title": "anything"}) == "ads"
    assert routing.area_of({"agent": "Performance analyst", "title": "x"}) == "ads"
    assert routing.area_of({"agent": "AEO board", "title": "x"}) == "seo"
    assert routing.area_of({"agent": "Always-on watch", "title": "Meta data is 4 days old"}) == "data"
    assert routing.area_of({"agent": "Always-on watch", "title": "Spend jumped on campaign Sale"}) == "ads"
    assert routing.area_of({"agent": "System", "title": "Hello"}) == routing.GENERAL
    assert routing.area_of({"agent": "Media buyer", "area": "creative", "title": "x"}) == "creative"   # a desk's own area wins


def test_each_person_gets_only_their_area_and_owner_gets_all():
    t, _ = routing.team_from(routing.EXAMPLE_TEAM)
    r = routing.route(ITEMS, t)
    assert ids(box(r, "Owner").brief) == [i["id"] for i in ITEMS]
    assert ids(box(r, "Riya").now + box(r, "Riya").brief) == ["ex-1", "ex-5"]        # ads and data
    assert ids(box(r, "Kabir").brief) == ["ex-2"]
    assert ids(box(r, "Meera").now + box(r, "Meera").brief) == ["ex-3"]
    assert r.unassigned == []


def test_item_nobody_gets_is_listed_never_dropped():
    t, _ = team({"name": "Kabir", "gets": ["creative"], "channel": "slack"})
    r = routing.route(ITEMS, t)
    assert ids(box(r, "Kabir").brief) == ["ex-2"]
    assert ids(r.unassigned) == ["ex-1", "ex-3", "ex-5", "ex-4"]


def test_skip_items_are_ignored():
    r = routing.route([{"id": "notice-1", "kind": "skip", "digest_id": 1}], [])
    assert r.inboxes[0].brief == [] and r.unassigned == []


# ------------------------------------------------------------------ right time
def test_p0_goes_now_only_for_people_who_asked_for_it():
    t, _ = routing.team_from(routing.EXAMPLE_TEAM)
    r = routing.route(ITEMS, t)
    assert ids(box(r, "Riya").now) == ["ex-1"] and ids(box(r, "Riya").brief) == ["ex-5"]
    assert ids(box(r, "Meera").now) == ["ex-3"]
    assert box(r, "Owner").now == []                                                 # the owner did not ask for urgent


def test_order_follows_comms_priority():
    t, _ = team({"name": "A", "gets": ["all"], "channel": "email"})
    r = routing.route(ITEMS, t)
    assert ids(r.inboxes[0].brief) == [i["id"] for i in ITEMS]


# ------------------------------------------------------------------ right information
def test_money_hidden_by_the_console_rule_ad_numbers_stay():
    t, _ = routing.team_from(routing.EXAMPLE_TEAM)
    r = routing.route(ITEMS, t)
    riya = box(r, "Riya").now[0]
    assert "profit_at_stake" not in riya["facts"] and riya["facts"]["spend_3d"] == 4200   # spend stays, as in the console
    assert "money" not in riya["card"] and riya["card"]["why"] == "No purchase since Monday"
    assert "rubric" not in riya
    meera = box(r, "Meera").now[0]
    assert "gross_margin_pct" not in meera["facts"] and meera["facts"]["units_left"] == 12
    owner = box(r, "Owner").brief[0]
    assert owner["facts"]["profit_at_stake"] == 2100 and owner["card"]["money"]
    assert ITEMS[0]["facts"]["profit_at_stake"] == 2100                              # the original is never changed


def test_see_money_true_only_when_set():
    t, _ = team({"name": "A", "gets": ["ads"], "channel": "slack", "see_money": True},
                {"name": "B", "gets": ["ads"], "channel": "slack", "see_money": "yes"},
                {"name": "C", "gets": ["ads"], "channel": "slack"})
    assert [p.sees_money for p in t] == [True, False, False]


def test_console_people_yaml_decides_money(tmp_path):
    (tmp_path / "people.yaml").write_text(yaml.safe_dump({"money_visible_to": "viewer", "people": [
        {"email": "riya@agency.test", "role": "editor"},
        {"email": "kabir@agency.test", "role": "editor", "see_money": False}]}), encoding="utf-8")
    t, _ = team({"name": "Riya", "gets": ["ads"], "channel": "whatsapp", "email": "Riya@Agency.test", "see_money": False},
                {"name": "Kabir", "gets": ["creative"], "channel": "slack", "email": "kabir@agency.test", "see_money": True},
                root=tmp_path)
    assert [p.sees_money for p in t] == [True, False]                                # people.yaml wins over team.yaml


# ------------------------------------------------------------------ right channel, and a bad file
def test_bad_entries_are_left_out_and_named():
    t, problems = team({"role": "nobody"},
                       {"name": "A", "gets": ["ads", "tiktok"], "channel": "Slack"},
                       {"name": "B", "gets": ["ads"], "channel": "pigeon"},
                       {"name": "C", "gets": [], "channel": "email"},
                       {"name": "D", "gets": "stock", "channel": "email", "urgent": "asap"})
    assert [(p.name, p.gets, p.channel, p.urgent_now) for p in t] == [("A", ("ads",), "slack", False),
                                                                     ("D", ("stock",), "email", False)]
    text = " ".join(problems)
    for bit in ("entry 1 has no name", "unknown area tiktok", "pigeon", "C: gets nothing", "urgent 'asap'"):
        assert bit in text


def test_load_team_reads_the_brand_file(tmp_path):
    (tmp_path / "team.yaml").write_text(yaml.safe_dump({"team": routing.EXAMPLE_TEAM}), encoding="utf-8")
    t, problems = routing.load_team(tmp_path)
    assert [p.name for p in t] == ["Owner", "Riya", "Kabir", "Meera"] and problems == []
    (tmp_path / "team.yaml").write_text("team: [unclosed", encoding="utf-8")
    assert routing.load_team(tmp_path) == ([], ["team.yaml could not be read, so the owner gets everything"])


def test_example_brand_team_file_is_valid():
    from pathlib import Path
    t, problems = routing.load_team(Path("clients/example-brand"))
    assert len(t) >= 2 and problems == []


# ------------------------------------------------------------------ preview
def test_preview_sends_nothing_and_says_so(tmp_path, capsys):
    assert routing.main([str(tmp_path), "--example"]) == 0
    out = capsys.readouterr().out
    assert "Riya (media buyer) on whatsapp" in out and "Right now:" in out
    assert "Costs, profit and margins hidden." in out and "nothing was sent" in out
    assert not (tmp_path / "outputs").exists() and not (tmp_path / "alwayson.db").exists()
    assert routing.main([str(tmp_path), "--example", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [p["name"] for p in data["people"]] == ["Owner", "Riya", "Kabir", "Meera"] and data["unassigned"] == []
