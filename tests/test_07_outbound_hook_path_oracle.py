"""A denied Read says the same for every path outside the allowed folders, whether or not something is there.

The two answers were different, so the model could ask which files and user folders exist anywhere on the disk.
Invented names.
"""

import os
from pathlib import Path

import pytest

from themis_shield.hooks.service import HookPolicy, HookService

from test_hooks_live import active, cli, live  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("au_pspf_markings")


def denied(live, path):
    code, response, _ = cli(live, "PreToolUse", tool_name="Read", tool_input={"file_path": str(path)})
    assert code == 0
    output = response["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    return output["permissionDecisionReason"]


def test_a_path_outside_the_roots_gets_one_answer_whether_or_not_it_exists(live, tmp_path):
    active(live)
    there = tmp_path / "Mara Lindahl"
    there.mkdir()
    (there / "note.txt").write_text("Synthetic.", encoding="utf-8")
    answers = {denied(live, path) for path in (
        there, there / "note.txt", there / "missing.txt", tmp_path / "Ravi Example", tmp_path / "none" / "a.txt",
        live.workspace.parent, live.workspace.with_name("workspace2") / "a.txt",
    )}
    assert len(answers) == 1


def test_the_file_system_is_not_asked_about_a_path_outside_the_roots(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    service = HookService.__new__(HookService)
    service.policy = HookPolicy(roots=(workspace,))
    asked = []
    outside = str(tmp_path / "elsewhere" / "a.txt")
    import pathlib
    for name in ("lstat", "stat", "resolve", "is_symlink", "exists"):
        original = getattr(pathlib.Path, name)

        def watched(self, *args, _original=original, **kwargs):
            asked.append(str(self))
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(pathlib.Path, name, watched)
    with pytest.raises(PermissionError, match="PATH_OUTSIDE_LOCAL_ROOT"):
        service._path(outside)
    assert not any("elsewhere" in item for item in asked)


@pytest.mark.skipif(os.name != "nt", reason="short file names are a Windows feature")
def test_a_root_given_by_its_short_name_takes_paths_in_both_spellings(live):
    from dataclasses import replace
    import ctypes
    folder = live.workspace / "a long folder name here"
    folder.mkdir()
    (folder / "note.txt").write_text("Harmless synthetic text.", encoding="utf-8")
    buffer = ctypes.create_unicode_buffer(600)
    ctypes.windll.kernel32.GetShortPathNameW(str(folder), buffer, 600)
    short = Path(buffer.value)
    if short == folder:
        pytest.skip("this drive makes no short names")
    active(live)
    service = live.app.state.hooks
    service.policy = replace(service.policy, roots=(short,))
    for path in (short / "note.txt", folder / "note.txt"):
        code, response, _ = cli(live, "PreToolUse", tool_name="Read", tool_input={"file_path": str(path)})
        assert code == 0 and response["hookSpecificOutput"]["permissionDecision"] == "allow", path


def test_a_file_in_an_allowed_folder_is_still_allowed_whatever_its_case(live):
    active(live)
    path = live.workspace / "Clean.txt"
    path.write_text("Harmless synthetic text.", encoding="utf-8")
    for spelling in {str(path), str(path).upper() if os.name == "nt" else str(path)}:
        code, response, _ = cli(live, "PreToolUse", tool_name="Read", tool_input={"file_path": spelling})
        assert code == 0 and response["hookSpecificOutput"]["permissionDecision"] == "allow", spelling
