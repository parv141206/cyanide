"""Reliability stress tests.

1. In-process: 1,000 random add/modify/delete/page/undo/redo operations with
   saves in between, saves that fail at random points mid-write, simulated
   crashes, and a corrupted sidecar — after every crash the reloaded project
   must equal what was in memory.
2. Real crashes: a child process edits and saves in a loop and is killed with
   SIGKILL at random moments (often mid-save). Every change it reported as
   done must survive, and the recovered state must equal a deterministic
   re-run of the same edits.
"""

import hashlib
import os
import random
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from cyanide.model import Document
from cyanide.persistence import SaveError, Session, SidecarDamaged, atomic

from .helpers import TINY_PNG, make_pdf, snapshot
from .stress_driver import PureEditor, run_step
from .test_persistence import crash

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("seed,backup_interval", [(1, 0.0), (2, 3600.0), (3, 0.05)])
def test_thousand_random_ops_with_crashes(tmp_path, seed, backup_interval):
    pdf = make_pdf(tmp_path / "doc.pdf")
    home = tmp_path / "xdg"
    rng = random.Random(seed)
    chaos = random.Random(seed * 1000)
    s = Session.open(pdf, 3, home=home, backup_interval=backup_interval)
    ref = s.add_image(TINY_PNG)
    crashes = failed_saves = recoveries = 0

    for i in range(1000):
        run_step(s, rng, ref)
        roll = chaos.random()
        if roll < 0.10:
            s.save()
        elif roll < 0.13:
            stage = chaos.choice(["partial", "written", "synced"])

            def boom(st, stage=stage):
                if st == stage:
                    raise OSError(f"simulated crash at {stage}")
            atomic.fault_hook = boom
            with pytest.raises(SaveError):
                s.save(force_backup=chaos.random() < 0.5)
            atomic.fault_hook = None
            failed_saves += 1
        elif roll < 0.15:
            expected = snapshot(s.doc)
            crash(s)
            crashes += 1
            if chaos.random() < 0.25:
                # worst case: the main sidecar is also damaged on disk
                s.paths.sidecar.write_bytes(os.urandom(64))
                with pytest.raises(SidecarDamaged) as exc:
                    Session.open(pdf, 3, home=home, backup_interval=backup_interval)
                backup, _ = exc.value.backups[0]
                s = Session.open(pdf, 3, home=home, backup_interval=backup_interval,
                                 recover_from=backup.path)
                recoveries += 1
            else:
                s = Session.open(pdf, 3, home=home, backup_interval=backup_interval)
            assert snapshot(s.doc) == expected, f"state lost after crash at op {i}"

    expected = snapshot(s.doc)
    s.close()
    with Session.open(pdf, 3, home=home) as final:
        assert snapshot(final.doc) == expected
    assert crashes > 5 and failed_saves > 5
    assert len(expected["annotations"]) > 0


def _run_child(pdf, home, seed, backup_interval, kill_after):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    proc = subprocess.Popen(
        [sys.executable, "-m", "tests.stress_driver", str(pdf), str(home), str(seed),
         str(backup_interval)],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    last_durable = 0
    try:
        for line in proc.stdout:
            kind, _, num = line.strip().partition(" ")
            if kind == "seq":
                last_durable = int(num)
                if last_durable >= kill_after:
                    break
        else:
            raise AssertionError("child exited early: " + proc.stderr.read())
    finally:
        proc.send_signal(signal.SIGKILL)
        proc.wait()
    return last_durable


@pytest.mark.slow
@pytest.mark.parametrize("seed", range(6))
def test_sigkill_never_loses_acknowledged_changes(tmp_path, seed):
    pdf = make_pdf(tmp_path / "doc.pdf")
    home = tmp_path / "xdg"
    kill_after = random.Random(seed).randint(50, 400)
    durable = _run_child(pdf, home, seed, [0.0, 0.01, 3600.0][seed % 3], kill_after)

    with Session.open(pdf, 3, home=home) as s:
        loaded = snapshot(s.doc)
        seq = s.doc.seq
    # every change the child reported was fsynced → must be there
    assert seq >= durable

    # rebuild the same edits in pure memory up to the recovered sequence number
    ref_doc = Document.new(loaded["pdf"]["sha256"], "doc.pdf", 3)
    ref_doc.project_id = loaded["project_id"]
    editor = PureEditor(ref_doc)
    rng = random.Random(seed)
    image_ref = hashlib.sha256(TINY_PNG).hexdigest() + ".png"
    while editor.doc.seq < seq:
        run_step(editor, rng, image_ref)
    assert snapshot(editor.doc) == loaded
