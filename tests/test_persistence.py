"""Sidecar round trip, atomic saves, backups, recovery, journal replay."""

import json
import os
import random

import pytest

from cyanide.model import AddAnnots, InsertPage, Page, RemoveAnnots, TextAnnot, UpdateAnnots
from cyanide.persistence import ProjectLocked, SaveError, Session, SidecarDamaged, atomic
from cyanide.persistence import backups as backups_mod
from cyanide.persistence.journal import read_journal
from cyanide.persistence.paths import resolve
from cyanide.persistence.store import _release_lock

from .helpers import TINY_PNG, make_pdf, random_annot, snapshot


def open_session(pdf, home, **kw):
    return Session.open(pdf, 3, home=home, **kw)


def crash(session: Session) -> None:
    """Simulate the process dying: no save, no close — just drop file handles."""
    session._journal.close()
    _release_lock(session._lock_fd)
    session._lock_fd = None
    session._closed = True


def populate(session: Session, n: int = 30, seed: int = 0) -> None:
    rng = random.Random(seed)
    ref = session.add_image(TINY_PNG)
    pages = [p.id for p in session.doc.pages]
    for _ in range(n):
        session.execute(AddAnnots((random_annot(rng, rng.choice(pages), ref),)))


# --- round trip ----------------------------------------------------------

def test_new_project_creates_sidecar_and_never_touches_pdf(pdf, home):
    original = pdf.read_bytes()
    mtime = pdf.stat().st_mtime_ns
    with open_session(pdf, home) as s:
        assert s.report.created_new
        populate(s)
    assert pdf.read_bytes() == original and pdf.stat().st_mtime_ns == mtime
    side = pdf.with_name("paper.pdf.annot.json")
    env = json.loads(side.read_text())
    assert env["schema_version"] == 2
    assert env["document"]["pdf"]["sha256"]
    assert (pdf.with_name("paper.pdf.annot") / "images").is_dir()


def test_round_trip_restores_everything_exactly(pdf, home):
    with open_session(pdf, home) as s:
        populate(s, 50)
        p = Page.blank(595, 842, "grid")
        s.execute(InsertPage(1, p))
        s.execute(AddAnnots((TextAnnot(page_id=p.id, text="on blank"),)))
        expected = snapshot(s.doc)
    with open_session(pdf, home) as s2:
        assert snapshot(s2.doc) == expected
        assert not s2.report.created_new and not s2.report.pdf_changed
        for a in s2.doc.annotations():
            if a.kind == "image":
                assert s2.image_path(a.image_ref).read_bytes() == TINY_PNG


def test_images_are_content_addressed(pdf, home):
    with open_session(pdf, home) as s:
        r1 = s.add_image(TINY_PNG)
        r2 = s.add_image(TINY_PNG)
        assert r1 == r2 and r1.endswith(".png")
        with pytest.raises(ValueError):
            s.add_image(b"not an image")


def test_pdf_change_detected(pdf, home):
    with open_session(pdf, home) as s:
        populate(s, 3)
    make_pdf(pdf, pages=3, size=(600, 800))  # someone replaced the PDF
    with open_session(pdf, home) as s:
        assert s.report.pdf_changed
        s.accept_pdf_change()
    with open_session(pdf, home) as s:
        assert not s.report.pdf_changed


def test_second_window_is_locked_out(pdf, home):
    with open_session(pdf, home):
        with pytest.raises(ProjectLocked):
            open_session(pdf, home)
    open_session(pdf, home).close()  # lock released on close


def test_read_only_folder_uses_fallback(tmp_path, home):
    ro = tmp_path / "ro"
    ro.mkdir()
    pdf = make_pdf(ro / "book.pdf")
    os.chmod(ro, 0o555)
    try:
        if os.access(ro, os.W_OK):
            pytest.skip("running as root")
        with open_session(pdf, home) as s:
            assert s.paths.fallback
            populate(s, 5)
            expected = snapshot(s.doc)
        assert not (ro / "book.pdf.annot.json").exists()
        with open_session(pdf, home) as s:
            assert snapshot(s.doc) == expected
    finally:
        os.chmod(ro, 0o755)


# --- atomic saves --------------------------------------------------------

@pytest.mark.parametrize("stage", ["partial", "written", "synced"])
def test_atomic_write_never_leaves_half_file(tmp_path, stage):
    target = tmp_path / "f.json"
    atomic.atomic_write(target, b"old contents")

    def boom(s):
        if s == stage:
            raise OSError("simulated crash")
    atomic.fault_hook = boom
    with pytest.raises(OSError):
        atomic.atomic_write(target, b"new contents that are longer")
    atomic.fault_hook = None
    assert target.read_bytes() == b"old contents"
    assert [p.name for p in tmp_path.iterdir()] == ["f.json"]


def test_failed_save_keeps_data_dirty_and_journaled(pdf, home):
    s = open_session(pdf, home)
    populate(s, 5)

    def boom(stage):
        if stage == "written":
            raise OSError("disk on fire")
    atomic.fault_hook = boom
    with pytest.raises(SaveError):
        s.save()
    atomic.fault_hook = None
    assert s.dirty
    expected = snapshot(s.doc)
    crash(s)
    with open_session(pdf, home) as s2:
        assert snapshot(s2.doc) == expected


def test_leftover_temp_files_are_cleaned(pdf, home):
    with open_session(pdf, home):
        pass
    stray = pdf.parent / f"{atomic.TMP_PREFIX}paper.pdf.annot.json.abc123"
    stray.write_text("{half")
    with open_session(pdf, home) as s:
        assert s.report.temp_files_cleaned >= 1
    assert not stray.exists()


# --- backups & recovery --------------------------------------------------

def test_backups_rotate_to_ten(pdf, home):
    s = open_session(pdf, home, backup_interval=0)
    for i in range(25):
        s.execute(AddAnnots((TextAnnot(page_id="src-0", text=str(i)),)))
        s.save()
    s.close()
    bks = backups_mod.list_backups(resolve(pdf, home).backups)
    assert len(bks) == 10
    assert bks[0].seq == s.doc.seq


def test_corrupt_sidecar_offers_newest_valid_backup(pdf, home):
    with open_session(pdf, home) as s:
        populate(s, 20)
        expected = snapshot(s.doc)
    side = pdf.with_name("paper.pdf.annot.json")
    side.write_bytes(side.read_bytes()[:200])  # truncated / corrupt
    with pytest.raises(SidecarDamaged) as exc:
        open_session(pdf, home)
    damaged = exc.value
    assert damaged.backups, "a valid backup must be offered"
    backup, doc = damaged.backups[0]
    assert snapshot(doc) == expected
    with open_session(pdf, home, recover_from=backup.path) as s:
        assert snapshot(s.doc) == expected
        assert s.report.restored_from_backup == backup.path
    # damaged file is preserved, not deleted
    assert any(p.name.startswith("paper.pdf.annot.json.damaged-") for p in pdf.parent.iterdir())
    with open_session(pdf, home) as s:  # opens cleanly now
        assert snapshot(s.doc) == expected


def test_checksum_catches_silent_bit_flip(pdf, home):
    with open_session(pdf, home) as s:
        s.execute(AddAnnots((TextAnnot(page_id="src-0", text="hello"),)))
    side = pdf.with_name("paper.pdf.annot.json")
    side.write_text(side.read_text().replace('"hello"', '"jello"'))  # still valid JSON
    with pytest.raises(SidecarDamaged):
        open_session(pdf, home)


def test_backup_plus_journal_recovers_latest_state(pdf, home):
    """Sidecar damaged *after* edits that were saved but not yet backed up."""
    s = open_session(pdf, home, backup_interval=3600)
    populate(s, 10)
    s.save()  # sidecar written, no new backup (interval not reached)
    populate(s, 10, seed=1)
    s.save()
    expected = snapshot(s.doc)
    crash(s)
    side = pdf.with_name("paper.pdf.annot.json")
    side.write_bytes(b"\x00" * 100)
    with pytest.raises(SidecarDamaged) as exc:
        open_session(pdf, home)
    backup, _ = exc.value.backups[0]
    with open_session(pdf, home, recover_from=backup.path) as s2:
        assert s2.report.journal_replayed == 20
        assert snapshot(s2.doc) == expected


def test_missing_sidecar_with_backups_is_not_silently_fresh(pdf, home):
    with open_session(pdf, home) as s:
        populate(s, 3)
    pdf.with_name("paper.pdf.annot.json").unlink()
    with pytest.raises(SidecarDamaged):
        open_session(pdf, home)


def test_start_fresh_preserves_damaged_file(pdf, home):
    with open_session(pdf, home) as s:
        populate(s, 3)
    side = pdf.with_name("paper.pdf.annot.json")
    side.write_text("garbage")
    with open_session(pdf, home, start_fresh=True) as s:
        assert len(s.doc) == 0
        assert s.report.started_fresh_after_damage.read_text() == "garbage"


# --- journal -------------------------------------------------------------

def test_crash_before_save_replays_journal(pdf, home):
    s = open_session(pdf, home)
    populate(s, 15)
    a = next(iter(s.doc.annotations()))
    s.execute(UpdateAnnots((a,), (a.recolored("#123456"),)))
    s.execute(RemoveAnnots.of(s.doc, [list(s.doc.annotations())[-1].id]))
    s.undo()
    s.redo()
    expected = snapshot(s.doc)
    crash(s)
    with open_session(pdf, home) as s2:
        assert s2.report.journal_replayed == 19
        assert snapshot(s2.doc) == expected


def test_torn_journal_tail_is_ignored(pdf, home):
    s = open_session(pdf, home)
    populate(s, 5)
    expected = snapshot(s.doc)
    crash(s)
    jpath = resolve(pdf, home).journal
    with open(jpath, "ab") as f:
        f.write(b'{"seq": 99, "crc": 1, "cmd": {"op": "ad')  # half-written line
    with open_session(pdf, home) as s2:
        assert snapshot(s2.doc) == expected
        # journal was consolidated into a backup and cleared
    assert read_journal(jpath).entries == []


def test_journal_cleared_after_backup(pdf, home):
    with open_session(pdf, home) as s:
        populate(s, 5)
    assert read_journal(resolve(pdf, home).journal).entries == []


def test_reopening_without_changes_does_not_rotate_out_history(pdf, home):
    with open_session(pdf, home) as s:
        populate(s, 3)
    before = backups_mod.list_backups(resolve(pdf, home).backups)
    for _ in range(15):
        open_session(pdf, home).close()
    after = backups_mod.list_backups(resolve(pdf, home).backups)
    assert [b.path for b in after] == [b.path for b in before]
