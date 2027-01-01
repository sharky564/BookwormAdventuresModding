"""Setting up and switching between the two games, on tiny stand-in paks."""

import json
import os
import struct
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bwakit import popcap_pak as P  # noqa: E402
from modkit import core  # noqa: E402

BOOK = {"ba1": "Book1", "ba2": "Book0"}


def _game(folder, game, extra=b""):
    """A folder with a main.pak that looks like `game`'s."""
    files = {"data\\compressed.txt": b"x" + extra, "scripts\\books\\%s.luc" % BOOK[game]: b"y"}
    head = struct.pack("<II", P.MAGIC, 0)
    for name, data in files.items():
        head += b"\0" + bytes([len(name)]) + name.encode() + struct.pack("<IQ", len(data), 0)
    folder.mkdir(parents=True)
    (folder / "main.pak").write_bytes(P.dexor(head + b"\x80" + b"".join(files.values())))
    (folder / "Game.exe").write_bytes(b"MZ")
    return str(folder)


@pytest.fixture
def games(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "USER_CFG", str(tmp_path / "cfg.json"))
    return {g: _game(tmp_path / g, g) for g in BOOK}


def test_both_games_are_remembered(games):
    for g in games:
        core.init_install(games[g], expect=g)
    assert set(core.installs()) == {"ba1", "ba2"} and core.current_title() == "ba2"
    core.select_game("ba1")
    assert core.current_title() == "ba1" and core.load_state()["game_dir"] == games["ba1"]
    core.restore("ba2")  # names its game, whichever was used last
    assert core.load_state("ba2")["game_dir"] == games["ba2"]


def test_a_setup_from_before_the_switcher_is_kept(games):
    st = core.init_install(games["ba1"])
    with open(core.USER_CFG, "w") as f:
        json.dump({"modded_dir": st["modded_dir"]}, f)
    assert set(core.installs()) == {"ba1"} and core.current_title() == "ba1"
    core.init_install(games["ba2"])
    assert set(core.installs()) == {"ba1", "ba2"}


def test_the_wrong_games_folder_is_refused(games):
    with pytest.raises(RuntimeError, match="holds Bookworm Adventures, not Volume 2"):
        core.init_install(games["ba1"], expect="ba2")
    st = core.init_install(games["ba1"])
    with pytest.raises(RuntimeError, match="is a modded copy"):
        core.init_install(st["modded_dir"])


def test_an_earlier_modded_copy_is_used_again(games, tmp_path):
    st = core.init_install(games["ba1"])
    st["installed"] = ["enable_xp"]
    core.save_state(st)
    os.remove(core.USER_CFG)
    assert core.init_install(games["ba1"])["installed"] == ["enable_xp"]
    # both folders moved together
    moved = tmp_path / "elsewhere"
    moved.mkdir()
    for d in (games["ba1"], st["modded_dir"]):
        os.rename(d, str(moved / os.path.basename(d)))
    assert not core.is_configured("ba1")
    st = core.init_install(str(moved / "ba1"))
    assert all(st[k].startswith(str(moved)) for k in ("modded_dir", "template", "originals"))
    # a copy of another version of the game isn't
    (tmp_path / "new").mkdir()
    other = _game(tmp_path / "new" / "ba1", "ba1", extra=b"patched")
    with pytest.raises(RuntimeError, match="already exists"):
        core.init_install(other, st["modded_dir"])


def test_choices_are_kept_for_each_game(games):
    st = core.init_install(games["ba1"])
    st.update(installed=["randomizer"], installed_params={"randomizer": {"seed": "42"}})
    core.save_state(st)
    # at first, what the copy was built with
    assert core.choices("ba1") == {"selected": ["randomizer"], "overrides": {"randomizer": {"seed": "42"}}}
    core.save_choices("ba1", ["enable_xp"], {})
    core.save_choices("ba2", [], {"randomizer": {"seed": "7"}})
    core.restore("ba1")
    assert core.choices("ba1")["selected"] == ["enable_xp"]
    assert core.choices("ba2")["overrides"]["randomizer"]["seed"] == "7"


def test_saving_while_the_settings_are_being_read(games):
    core.init_install(games["ba1"])
    done = threading.Event()

    def read():
        while not done.is_set():
            assert core.installs()

    readers = [threading.Thread(target=read) for _ in range(4)]
    for t in readers:
        t.start()
    try:
        for i in range(100):
            core.save_choices("ba1", [str(i)], {})
    finally:
        done.set()
        for t in readers:
            t.join()
    assert core.choices("ba1")["selected"] == ["99"]


@pytest.mark.parametrize("text", ["", "[]", "{\"games\": 3}", "{\"modded_dir\": \"gone\"}"])
def test_a_damaged_settings_file_means_not_set_up(games, text):
    with open(core.USER_CFG, "w") as f:
        f.write(text)
    assert core.current_title() is None and not core.is_configured()
    core.init_install(games["ba1"])
    assert core.is_configured("ba1")
