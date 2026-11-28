"""Deterministic random editing driver, shared by the in-process stress test
and the kill -9 subprocess test (which runs this module as a script)."""

from __future__ import annotations

import random
import sys
from dataclasses import replace
from pathlib import Path

from cyanide.model import (AddAnnots, Batch, Command, Document, History, InsertPage, Page,
                           RemoveAnnots, RemovePage, UpdateAnnots)

from .helpers import PALETTE, TINY_PNG, random_annot

IMAGE_REF = None  # filled lazily


def next_command(rng: random.Random, doc: Document, image_ref: str) -> Command | str:
    """Pick a random edit valid for ``doc``. Returns a Command, or "undo"/"redo"."""
    annots = list(doc.annotations())
    r = rng.random()
    if r < 0.40 or not annots:
        page = rng.choice(doc.pages).id
        n = 1 if rng.random() < 0.9 else rng.randint(2, 4)
        return AddAnnots(tuple(random_annot(rng, page, image_ref) for _ in range(n)), label="Add")
    if r < 0.65:
        picked = rng.sample(annots, min(len(annots), rng.randint(1, 3)))
        new = []
        for a in picked:
            stamp = rng.uniform(1e9, 2e9)
            choice = rng.random()
            if choice < 0.4 and a.movable:
                b = a.moved(rng.uniform(-50, 50), rng.uniform(-50, 50))
            elif choice < 0.6 and a.resizable:
                bb = a.bbox()
                b = a.resized(bb.moved(1, 1).inflated(rng.uniform(1, 10)))
            elif choice < 0.8:
                b = a.on_page(rng.choice(doc.pages).id)
            else:
                b = a.recolored(rng.choice(PALETTE))
            new.append(replace(b, modified=stamp))
        return UpdateAnnots(tuple(picked), tuple(new), label="Edit")
    if r < 0.80:
        ids = [a.id for a in rng.sample(annots, min(len(annots), rng.randint(1, 3)))]
        return RemoveAnnots.of(doc, ids)
    if r < 0.85:
        inserted = [p for p in doc.pages if p.inserted]
        if inserted and rng.random() < 0.5:
            p = rng.choice(inserted)
            idx = doc.page_index(p.id)
            on_page = [a.id for a in doc.annotations_on(p.id)]
            cmds: list[Command] = []
            if on_page:
                cmds.append(RemoveAnnots.of(doc, on_page))
            cmds.append(RemovePage(idx, p))
            return Batch(tuple(cmds), label="Delete page")
        page = Page(id="%032x" % rng.getrandbits(128), source_index=None,
                    width=595.0, height=842.0, background=rng.choice(["plain", "lined", "grid"]))
        return InsertPage(rng.randint(0, len(doc.pages)), page)
    return "undo" if r < 0.94 else "redo"


class PureEditor:
    """Same semantics as Session, without persistence — the reference model."""

    def __init__(self, doc: Document) -> None:
        self.doc = doc
        self.history = History()

    def _apply(self, cmd: Command) -> None:
        cmd.apply(self.doc)
        self.doc.seq += 1

    def step(self, rng: random.Random, image_ref: str) -> None:
        run_step(self, rng, image_ref)


def run_step(editor, rng: random.Random, image_ref: str) -> None:
    """Works for both Session and PureEditor."""
    cmd = next_command(rng, editor.doc, image_ref)
    if cmd == "undo":
        if isinstance(editor, PureEditor):
            c = editor.history.pop_undo()
            if c:
                editor._apply(c)
        else:
            editor.undo()
    elif cmd == "redo":
        if isinstance(editor, PureEditor):
            c = editor.history.pop_redo()
            if c:
                editor._apply(c)
        else:
            editor.redo()
    else:
        if isinstance(editor, PureEditor):
            editor._apply(cmd)
            editor.history.record(cmd)
        else:
            editor.execute(cmd)


def child_main(pdf: str, home: str, seed: int, backup_interval: float) -> None:
    from cyanide.persistence import Session
    s = Session.open(pdf, 3, home=Path(home), backup_interval=backup_interval)
    ref = s.add_image(TINY_PNG)
    rng = random.Random(seed)
    save_rng = random.Random(seed + 1)
    print(f"ready {s.doc.seq}", flush=True)
    while True:
        run_step(s, rng, ref)
        # journal entry is fsynced at this point: report it as durable
        print(f"seq {s.doc.seq}", flush=True)
        if save_rng.random() < 0.3:
            s.save()


if __name__ == "__main__":
    child_main(sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4]))
