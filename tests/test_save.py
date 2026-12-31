"""The save-file tool, on a save built here. No game files needed."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bwakit.game import save as S  # noqa: E402

# Items = {[0] = {mClassName = "HealthItem"}}, then an empty table, as the game writes them
RAW = (
    b"\x05\x00Items\x04\0\0\0" + b"\x00\x00\0\0\0\0\x04\0\0\0"
    b"\x00\x01\x0a\x00mClassName\x03\0\0\0\x0a\x00HealthItem"
    b"\x05\x00Empty\x04\0\0\0" + b"\x00\x00\x01\0\0\0\x05\0\0\0"
    b"\x03\x00Pct\x01\0\0\0\x08\x000.250000" + b"\x02\x00On\x02\0\0\0\x01" + b"\x02\x00XP\x00\0\0\0\xff\xff\xff\xff"
)


def make():
    s = {"Health": 12, "Pct": S.Float("0.250000"), "On": True, "Name": "Lex", "Last": {1: None}}
    S.set_rack(s, "ABCDEFGHIJKLMNOP", ["ruby"] + ["none"] * 15)
    s["Items"] = {0: {"mClassName": "HealthItem", "mLore": "x"}, 1: {"mClassName": "AttackItem"}}
    s["Treasures"] = {0: {"mScript": "Bow", "mEnabled": True, "mTimer": 3}, 1: {"mScript": "Fleece", "mEnabled": False}}
    return s


def test_known_bytes_parse_and_come_back():
    s = S.parse(RAW)
    assert s == {"Items": {0: {"mClassName": "HealthItem"}}, "Empty": {1: None}, "Pct": "0.250000", "On": True, "XP": -1}
    assert isinstance(s["Pct"], S.Float) and s["On"] is True
    assert S.dump(s) == RAW
    with pytest.raises(ValueError):
        S.parse(RAW[:-1])


def test_summary_file_changes_only_what_was_edited():
    s = make()
    before, text = S.dump(s), S.to_toml(s)
    S.from_toml(s, text)
    assert S.dump(s) == before
    for a, b in (("Health = 12", "Health = 40"), ("health = 1", "health = 3"), ("powerup = 1", "powerup = 0"),
                 ('Fleece = false', 'Boots = true'), ("0.250000", "1.5"), ("ABCD", "zzzz")):
        assert text.count(a) == 1, a
        text = text.replace(a, b)
    S.from_toml(s, text)
    s = S.parse(S.dump(s))
    assert (s["Health"], s["Pct"], s["Name"]) == (40, "1.500000", "Lex")
    assert S.potions(s) == {"health": 3, "purify": 0, "powerup": 0} and list(s["Items"]) == [0, 1, 2]
    assert S.treasures(s) == {"Bow": True, "Boots": True} and s["Treasures"][0]["mTimer"] == 3
    letters, gems = S.rack(s)
    assert "".join(letters) == "ZZZZEFGHIJKLMNOP" and gems[0] == "ruby"


def test_bad_edits_are_refused():
    s = make()
    for text in ("[fields]\nNope = 1", "[fields]\nHealth = 'a'", "[fields]\nOn = 7", "[potions]\npurify = 1",
                 "[rack]\nletters = 'ABC'", "[nope]", "[fields]\nHealth = 99999999999"):
        with pytest.raises(ValueError):
            S.from_toml(s, text)
    S.set_potions(s, "health", 0)
    S.set_potions(s, "powerup", 0)
    assert s["Items"] == {1: None}


def test_command_line_keeps_the_original(tmp_path):
    f = tmp_path / "Lex.bwa"
    f.write_bytes(S.dump(make()))
    old = f.read_bytes()
    assert S.main(["set", str(f), "Health=7", "Treasures.1.mEnabled=true"]) == 0
    s = S.load(f)
    assert s["Health"] == 7 and S.treasures(s)["Fleece"] is True
    assert (tmp_path / "Lex.bwa.bak").read_bytes() == old
    with pytest.raises(SystemExit):
        S.main(["set", str(f), "Treasures.9.mEnabled=true"])
