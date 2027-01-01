"""modkit.core - the programmatic API behind both the CLI and the web UI.

Pure logic: functions return data or raise, with an optional `log` callback; nothing
prints or exits. client.py and webui.py are thin layers over this and share one state
format, so a CLI-built install opens in the GUI and vice versa.
"""

import os
import io
import sys
import json
import shutil
import contextlib
import ctypes
import importlib
import subprocess
import tempfile
import hashlib
import threading
import time

from . import build as MB
from . import debuglog

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)  # the repo root (dev tree)
USER_CFG = os.path.join(os.path.expanduser("~"), ".bwa-mod.json")
BWAMOD = ".bwamod"  # per-install data dir inside the modded copy


def base_dir():
    """Root for bundled resources: PyInstaller's extraction dir when frozen, else
    the dev tree. `mods/` and `modkit/static/` sit directly under it in both."""
    return getattr(sys, "_MEIPASS", None) or REPO


def catalog_dir():
    return os.path.join(base_dir(), "mods")


def _list_exes(d):
    return [f for f in os.listdir(d) if f.lower().endswith(".exe")]


def _is_game_exe(f):
    return "bookworm" in f.lower() or "ba1" in f.lower()


def _drm_wrapped(path):
    """A PopCap DRM loader stub (the real game rides in its overlay): it won't run modded."""
    from bwakit.popcap_drm_carve import PROTECT_MAGIC

    try:
        with open(path, "rb") as f:
            return PROTECT_MAGIC in f.read()
    except OSError:
        return False


def mod_kind(m):
    if m.get("builder"):
        return "builder"
    if any(t.get("op") == "replace_file" for g in MB.mod_games(m) for t in MB.mod_transforms(m, g)):
        return "file-replace"
    return "code-inject"


def check_parts():
    """Load every module and mod the app can need; fails if the packaged app lacks one."""
    for m in (MB.load_mod(os.path.join(catalog_dir(), c["id"])) for c in catalog()):
        if m.get("builder"):
            importlib.import_module(m["builder"])
    for name in ("bwakit.poplua.compiler", "bwakit.poplua.codegen", "bwakit.popcap_pak_repack"):
        importlib.import_module(name)


def catalog(game=None):
    out = []
    cd = catalog_dir()
    for d in sorted(os.listdir(cd)):
        mj = os.path.join(cd, d, "mod.json")
        if os.path.exists(mj):
            m = MB.load_mod(os.path.join(cd, d))
            if game is not None and game not in MB.mod_games(m):
                continue
            m["_kind"] = mod_kind(m)
            out.append(m)
    return sorted(out, key=lambda m: m["name"].lower())


def plan(ids, game=None):
    """Preview a selection without building: resolved apply order, hard issues
    (requires/conflicts), and semantic compat notes. The authoritative file-level
    conflict check happens in build()."""
    cat = {m["id"]: m for m in catalog()}
    sel = [cat[i] for i in ids if i in cat]
    sset = set(ids)
    issues = []
    for m in sel:
        for r in m.get("requires", []):
            if r not in sset:
                issues.append("%s requires %s (not selected)" % (m["id"], r))
        for c in m.get("conflicts", []):
            if c in sset:
                issues.append("%s conflicts with %s" % (m["id"], c))
    order = [
        m["id"] for m in sorted(sel, key=lambda m: (m.get("apply_order", 100), m["id"]))
    ]
    compat = [
        {"id": m["id"], "note": m["compat_note"]} for m in sel if m.get("compat_note")
    ]
    issues += _file_issues(sel, game)
    return {"order": order, "issues": issues, "compat": compat}


_FILES = {}  # originals dir -> MB.GameFiles, built once per process


def _file_issues(mods, game=None):
    """What build() would reject among the mods' declared transforms: a target that isn't
    in the game files, or a replaced file anything else touches. (Builder ops depend on
    their options, so build() checks those.)"""
    try:
        st = load_state(game)
    except Exception:  # noqa: BLE001 - not set up yet: nothing to check against
        return []
    if st["originals"] not in _FILES:
        _FILES[st["originals"]] = MB.GameFiles(st["originals"])
    files = _FILES[st["originals"]]
    game, issues, touched = st.get("title", "ba1"), [], {}
    for m in mods:
        for t in MB.mod_transforms(m, game):
            real = files.real(t["file"])
            if real is None and not t.get("add"):
                issues.append("%s targets %s, which isn't in the game files" % (m["id"], t["file"]))
            touched.setdefault((real or t["file"]).lower(), []).append(
                (m["id"], t["op"] == "replace_file")
            )
    for key, who in touched.items():
        if any(r for _, r in who) and len({mid for mid, _ in who}) > 1:
            issues.append(
                "%s: %s replaces it, so no other mod can edit it"
                % (key, ", ".join(sorted({mid for mid, r in who if r})))
            )
    return issues


GAMES = {"ba1": "Bookworm Adventures", "ba2": "Volume 2"}
_CFG_LOCK = threading.RLock()


def _read_state(modded):
    """The install's saved state, or None if `modded` isn't (or is no longer) a modded copy."""
    try:
        with open(os.path.join(modded, BWAMOD, "state.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, TypeError):
        return None


def _load_cfg():
    """{"modded_dir": the game used last, "games": {id: modded dir}, "choices": {id: ...}}.
    Before the app remembered both games, the file held only modded_dir."""
    try:
        with _CFG_LOCK, open(USER_CFG, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    for key in ("games", "choices"):
        if not isinstance(cfg.get(key), dict):
            cfg[key] = {}
    last = cfg.get("modded_dir")
    st = _read_state(last) if last else None
    if st:
        cfg["games"].setdefault(st.get("title", "ba1"), last)
    return cfg


def _save_cfg(cfg):
    with _CFG_LOCK:
        with open(USER_CFG + ".tmp", "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        for left in range(20, -1, -1):
            try:
                return os.replace(USER_CFG + ".tmp", USER_CFG)
            except PermissionError:  # Windows: another program has it open for a moment
                if not left:
                    raise
                time.sleep(0.05)


def installs():
    """{game id: state} for each game that is set up."""
    found = {g: _read_state(d) for g, d in _load_cfg()["games"].items() if g in GAMES}
    return {g: st for g, st in found.items() if st}


def current_title():
    """The game ('ba1'/'ba2') used last, or another that is set up, or None."""
    cfg, ready = _load_cfg(), installs()
    last = [g for g in ready if cfg["games"][g] == cfg.get("modded_dir")]
    return (last or sorted(ready) or [None])[0]


def is_configured(game=None):
    return (game or current_title()) in installs()


def load_state(game=None):
    """The state of `game`'s install; without a game, of the one used last."""
    st = installs().get(game or current_title())
    if st is None:
        raise RuntimeError(
            "%s isn't set up yet." % GAMES.get(game, game) if game
            else "No install configured. Run init / set up first."
        )  # fmt: skip
    return st


def select_game(game):
    """Make `game` the one that is used when none is named, and that the app opens on."""
    with _CFG_LOCK:
        load_state(game)
        cfg = _load_cfg()
        cfg["modded_dir"] = cfg["games"][game]
        _save_cfg(cfg)


def save_state(st):
    path = os.path.join(st["modded_dir"], BWAMOD, "state.json")
    with _CFG_LOCK:
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(st, indent=2))
        cfg = _load_cfg()
        cfg["games"][st.get("title", "ba1")] = st["modded_dir"]
        cfg["modded_dir"] = st["modded_dir"]
        _save_cfg(cfg)


def choices(game):
    """{"selected": [mod ids], "overrides": {id: {param: value}}} as last left on the page;
    at first, what the modded copy was built with."""
    got = _load_cfg()["choices"].get(game)
    if not isinstance(got, dict):
        st = installs().get(game, {})
        got = {"selected": st.get("installed", []), "overrides": st.get("installed_params", {})}
    return got


def save_choices(game, selected, overrides):
    if game not in GAMES:
        raise RuntimeError("Unknown game: %s" % game)
    with _CFG_LOCK:
        cfg = _load_cfg()
        cfg["choices"][game] = {"selected": list(selected), "overrides": dict(overrides)}
        _save_cfg(cfg)


def _pak_game(pak):
    """Which game a main.pak belongs to, or None if it's neither's."""
    from bwakit import popcap_pak as P

    try:
        names = {e["name"].lower().replace("\\", "/") for e in P.parse(pak)[1]}
    except Exception:  # noqa: BLE001 - not a pak; unpacking it reports that
        return None
    for game, book in (("ba1", "book1"), ("ba2", "book0")):
        if "scripts/books/%s.luc" % book in names:
            return game
    return None


def _earlier_setup(game_dir, modded):
    """The state of a modded copy already made from this same game, updated if its folder
    has moved since; None if `modded` is anything else."""
    st = _read_state(modded)
    data = os.path.join(modded, BWAMOD)
    template, originals = os.path.join(data, "template.pak"), os.path.join(data, "originals")
    if not (st and st.get("exe") and os.path.exists(os.path.join(modded, st["exe"]))):
        return None
    if not os.path.exists(os.path.join(originals, "data", "compressed.txt")):
        originals = st.get("originals") or ""
    if not (os.path.exists(template) and os.path.exists(os.path.join(originals, "data", "compressed.txt"))):
        return None
    digest = MB.sha256(template)
    if digest != st.get("template_sha256") or digest != MB.sha256(os.path.join(game_dir, "main.pak")):
        return None
    return dict(st, game_dir=game_dir, modded_dir=modded, template=template, originals=originals)


@contextlib.contextmanager
def _install_lock(key_path, what="build"):
    """Exclusive, cross-process lock so two Mod Builder processes can't work on the same
    install at once -- the footgun where two windows both extract/repack into one folder
    and deadlock over the files. It's an OS advisory lock in the temp dir, keyed by the
    install path. It lives OUTSIDE the modded folder on purpose: init wipes that folder,
    and Windows refuses to delete a file whose lock is held. The OS drops the lock
    automatically if a process crashes, so it can never get stuck stale. Holder PID is
    written for the message."""
    digest = hashlib.sha256(os.path.abspath(key_path).encode()).hexdigest()[:16]
    key = os.path.join(tempfile.gettempdir(), f"bwamod-{digest}.lock")
    pid_file = key + ".pid"  # Windows won't let anyone read the locked byte itself
    f = open(key, "a+")
    try:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                with open(pid_file) as pf:
                    holder = pf.read().strip() or "another process"
            except OSError:
                holder = "another process"
            raise RuntimeError(
                f"This install is already being worked on by {holder} (a {what} is in "
                "progress). Close the extra Mod Builder window and try again."
            )
        with open(pid_file, "w") as pf:
            pf.write(f"PID {os.getpid()}")
        yield
    finally:
        try:
            if os.name == "nt":
                f.seek(0)
                import msvcrt

                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            f.close()
        except Exception:  # noqa: BLE001 - releasing the lock must never raise
            pass


def _is_protected(path):
    """True if `path` sits inside a Windows system / Program Files tree (writing there
    needs admin rights, or gets silently redirected to VirtualStore)."""
    p = os.path.abspath(path).lower()
    roots = []
    for var in (
        "ProgramFiles",
        "ProgramFiles(x86)",
        "ProgramW6432",
        "SystemRoot",
        "windir",
    ):
        v = os.environ.get(var)
        if v:
            roots.append(os.path.abspath(v).lower())
    roots += [r"c:\program files", r"c:\program files (x86)", r"c:\windows"]
    return any(p == r or p.startswith(r + os.sep) for r in roots)


def _writable_dir(path):
    """Can we create a file under `path`? Walks up to the nearest folder that already
    exists, since `path` itself may not have been created yet."""
    probe = os.path.abspath(path)
    while probe and not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            return False
        probe = parent
    test = os.path.join(probe, ".bwamod_write_test_%d" % os.getpid())
    try:
        with open(test, "w"):
            pass
        os.remove(test)
        return True
    except OSError:
        return False


def _clean_path(s):
    """Tidy a user-pasted path: trim whitespace, strip surrounding quotes (Windows
    Explorer's / PowerShell's 'Copy as path' wraps it in double quotes), and expand ~
    and environment variables (%USERPROFILE%, $HOME, ...)."""
    if not s:
        return s
    s = str(s).strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1].strip()
    return os.path.expandvars(os.path.expanduser(s))


def init_install(
    game,
    modded=None,
    originals=None,
    no_rename=False,
    force=False,
    exe=None,
    keep_extra_exes=False,
    log=None,
    expect=None,
):
    """Duplicate the install, back up + hash the template, cache unpacked originals,
    settle on a single game executable, and persist state. Returns the state dict.

    The duplicate is a verbatim copy, so any extra .exe in the source install (e.g. a
    DRM-carved trial alongside the retail exe) is copied too. We rename the game exe to
    "<name> Modded.exe" and, when it's unambiguous which exe is the game, drop the other
    .exe copies from the (disposable) duplicate so the folder has exactly one. Pass `exe`
    to pin a specific one, or keep_extra_exes=True to leave them all.

    A modded copy made from the same game earlier is taken up again, not refused, unless
    `force` is given. `expect` ('ba1'/'ba2') refuses a folder that holds the other game."""
    log = log or (lambda m: None)
    game = os.path.abspath(_clean_path(game))
    if not os.path.exists(os.path.join(game, "main.pak")):
        raise RuntimeError("No main.pak in %s -- point at the game folder." % game)
    if os.path.isdir(os.path.join(game, BWAMOD)):
        raise RuntimeError("%s is a modded copy. Choose the original game's folder." % game)
    holds = _pak_game(os.path.join(game, "main.pak")) if expect else None
    if holds and holds != expect:
        raise RuntimeError("That folder holds %s, not %s." % (GAMES[holds], GAMES[expect]))
    base = os.path.basename(game.rstrip("/\\"))
    if modded:
        modded = os.path.abspath(_clean_path(modded))
    else:
        modded = os.path.join(os.path.dirname(game.rstrip("/\\")), base + " Modded")
        # A game under Program Files (x86) would put the modded copy there too, where
        # writing needs admin rights (or gets silently redirected to VirtualStore). Fall
        # back to the user's home folder, which is always writable. state.json still gets
        # found afterwards because its location is recorded in USER_CFG (~/.bwa-mod.json).
        if _is_protected(modded) or not _writable_dir(os.path.dirname(modded)):
            modded = os.path.join(os.path.expanduser("~"), base + " Modded")
            log(
                "Game is in a protected location; putting the modded copy in your "
                "home folder instead: %s" % modded
            )
    g = os.path.normcase(os.path.abspath(game))
    mo = os.path.normcase(os.path.abspath(modded))
    if g == mo or mo.startswith(g + os.sep) or g.startswith(mo + os.sep):
        raise RuntimeError(
            "The modded copy (%s) can't be the game folder or sit inside/around it -- "
            "choose a separate folder." % modded
        )
    if not _writable_dir(os.path.dirname(modded) or "."):
        raise RuntimeError(
            "Can't write the modded copy to %s (no permission). Choose a different "
            "location with --modded (e.g. your Desktop or Documents)." % modded
        )

    with _install_lock(modded, "setup"):
        if os.path.exists(modded):
            st = None if force or originals else _earlier_setup(game, modded)
            if st:
                save_state(st)
                log("Using the modded copy you already have: %s" % modded)
                return st
            if not force:
                raise RuntimeError(
                    "%s already exists (enable overwrite to recreate)." % modded
                )
            shutil.rmtree(modded)
        log("Duplicating install -> %s" % modded)
        shutil.copytree(game, modded)

        data = os.path.join(modded, BWAMOD)
        os.makedirs(data, exist_ok=True)
        template = os.path.join(data, "template.pak")
        shutil.copy2(os.path.join(modded, "main.pak"), template)
        digest = MB.sha256(template)

        originals = (
            os.path.abspath(_clean_path(originals))
            if originals
            else os.path.join(data, "originals")
        )
        if not os.path.exists(os.path.join(originals, "data", "compressed.txt")):
            log("Unpacking template (one-time, this can take a minute)...")
            from bwakit import popcap_pak as P

            P.extract(template, originals)

    exes = _list_exes(modded)
    # the DRM loader stub won't run a modded pak; prefer the carved/real exe beside it
    games = sorted(
        (f for f in exes if _is_game_exe(f)),
        key=lambda f: _drm_wrapped(os.path.join(modded, f)),
    )
    chosen = (
        exe
        if (exe and exe in exes)
        else (games[0] if games else (exes[0] if exes else None))
    )
    if len(exes) > 1:
        log(
            "Found %d executables (%s); using %s."
            % (len(exes), ", ".join(exes), chosen)
        )
    if chosen and not no_rename:
        new_exe = base + " Modded.exe"
        if chosen != new_exe:
            os.replace(os.path.join(modded, chosen), os.path.join(modded, new_exe))
        chosen = new_exe
    others = [f for f in _list_exes(modded) if f != chosen]
    if others and not keep_extra_exes and (exe or len(games) <= 1):
        for f in others:
            os.remove(os.path.join(modded, f))
        log("Removed redundant executable(s) from the copy: %s" % ", ".join(others))
    elif others and not keep_extra_exes:
        log(
            "Left %d other executable(s) in place (%s) -- can't tell which one runs; "
            "delete the DRM-locked one (keep the carved/trial one), or re-init with "
            "exe=<name> to pin it." % (len(others), ", ".join(others))
        )
    exe = chosen

    st = {
        "game_dir": game,
        "modded_dir": modded,
        "exe": exe,
        "template": template,
        "template_sha256": digest,
        "originals": originals,
        "title": MB.detect_game(originals),
        "installed": [],
    }
    save_state(st)
    log("Ready (template %s...)." % digest[:16])
    return st


def _params(ids, overrides):
    """{id: params} for the selected builder mods, validated (raises naming the option)."""
    cat = {m["id"]: m for m in catalog()}
    return {
        i: MB.mod_params(cat[i], (overrides or {}).get(i))
        for i in ids
        if cat[i].get("param_spec") or (overrides or {}).get(i)
    }


def build(ids, overrides=None, log=None, game=None):
    """Compose the selected mods into the modded main.pak. `overrides` maps mod id ->
    {param: value} (validated against each mod's param_spec). Returns {out, order,
    files}. Raises RuntimeError on unknown mods / conflicts."""
    log = log or (lambda m: None)
    st = load_state(game)
    game = st.get("title", "ba1")
    known = {m["id"] for m in catalog(game)}
    bad = [i for i in ids if i not in known]
    if bad:
        raise RuntimeError(
            "Unknown mod(s) for this game (%s): %s" % (game, ", ".join(bad))
        )
    if not ids:
        raise RuntimeError("Select at least one mod.")
    overrides = {i: v for i, v in (overrides or {}).items() if i in ids}
    try:
        params = _params(ids, overrides)
    except ValueError as e:
        raise RuntimeError(str(e))
    by_id = {m["id"]: m for m in catalog(game)}
    mod_dirs = [by_id[i]["_dir"] for i in ids]
    out = os.path.join(st["modded_dir"], "main.pak")
    log("Verifying template and composing: %s" % ", ".join(ids))
    sink = io.StringIO()  # swallow builders' chatty stdout
    try:
        with _install_lock(st["modded_dir"], "build"), contextlib.redirect_stdout(sink):
            r = MB.build(
                st["template"],
                st["originals"],
                mod_dirs,
                out,
                known_hashes=[st["template_sha256"]],
                work_dir=os.path.join(st["modded_dir"], BWAMOD, "stage"),
                overrides=overrides,
                game=game,
                log=log,
            )
    except Exception as e:
        debuglog.record(f"build failed: {','.join(ids)} | set={overrides}")
        tail = "\n".join(sink.getvalue().splitlines()[-4:])
        raise RuntimeError(str(e) + (("\n" + tail) if tail.strip() else ""))
    st["installed"] = r["mods"]
    st["installed_params"] = params  # to reproduce a build that crashes in game
    save_state(st)
    log("Built %s" % out)
    log("Files changed: %d   order: %s" % (len(r["files"]), " -> ".join(r["mods"])))
    debuglog.note(
        f"build ok: {','.join(ids)} | set={overrides} -> {out} ({len(r['files'])} files)"
    )
    return {"out": out, "order": r["mods"], "files": len(r["files"])}


@contextlib.contextmanager
def _default_dll_search():
    """The packaged app points Windows' DLL search at its own files, and programs it starts
    inherit that. The game then can't find bass.dll: its real program runs from another
    folder and finds the DLL through the current directory, which that setting turns off."""
    bundle = getattr(sys, "_MEIPASS", None)
    if not (bundle and sys.platform.startswith("win")):
        yield
        return
    set_dir = ctypes.windll.kernel32.SetDllDirectoryW
    set_dir(None)
    try:
        yield
    finally:
        set_dir(ctypes.c_wchar_p(bundle))


def launch(game=None):
    st = load_state(game)
    exe = st.get("exe")
    if not exe:
        raise RuntimeError("No executable recorded for this install.")
    path = os.path.join(st["modded_dir"], exe)
    if sys.platform.startswith("win"):
        # Run from the game folder: BASS-based games load bass.dll (and other resources)
        # relative to the current directory, so launching with the builder's cwd fails with
        # "Can't find bass.dll" even though it sits next to the exe. os.startfile can't set
        # cwd on older Pythons, so use Popen; fall back to os.startfile if that's refused
        # (e.g. an exe that demands elevation).
        with _default_dll_search():
            try:
                subprocess.Popen([path], cwd=st["modded_dir"])
            except OSError:
                os.startfile(path)  # noqa
        return {"path": path, "launched": True}
    if shutil.which("wine"):
        subprocess.Popen(["wine", path], cwd=st["modded_dir"])
        return {"path": path, "launched": True}
    return {"path": path, "launched": False}


def restore(game=None):
    st = load_state(game)
    out = os.path.join(st["modded_dir"], "main.pak")
    with _install_lock(st["modded_dir"], "restore"):
        try:
            shutil.copy2(st["template"], out + ".tmp")
            os.replace(out + ".tmp", out)
        except PermissionError as e:
            raise RuntimeError(
                "Can't write %s -- close the game if it's running (%s)" % (out, e)
            )
    st["installed"] = []
    st.pop("installed_params", None)
    save_state(st)
    return {"restored": True}
