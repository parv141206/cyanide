"""Developer CLI for poking at a project without the UI.

    python -m cyanide.devtools info  paper.pdf
    python -m cyanide.devtools note  paper.pdf "some text" [--page N]
    python -m cyanide.devtools recover paper.pdf        # restore newest valid backup
"""

from __future__ import annotations

import argparse
import sys

from .model import AddAnnots, Rect, TextAnnot
from .pdf.info import read_info
from .persistence import Session, SidecarDamaged
from .persistence import backups as backups_mod


def _open(pdf: str, **kw) -> Session:
    return Session.open(pdf, read_info(pdf).page_count, **kw)


def cmd_info(a: argparse.Namespace) -> int:
    try:
        s = _open(a.pdf)
    except SidecarDamaged as e:
        print(f"Sidecar is damaged: {e.reason}")
        for b, doc in e.backups:
            print(f"  valid backup: {b.path.name}  ({len(doc)} annotations, "
                  f"{backups_mod.age_text(b)})")
        print("Run `recover` to restore the newest one.")
        return 2
    with s:
        r = s.report
        print(f"sidecar:      {s.paths.sidecar}{'  (fallback location)' if s.paths.fallback else ''}")
        print(f"pages:        {len(s.doc.pages)} ({sum(p.inserted for p in s.doc.pages)} inserted)")
        print(f"annotations:  {len(s.doc)}")
        kinds: dict[str, int] = {}
        for an in s.doc.annotations():
            kinds[an.kind] = kinds.get(an.kind, 0) + 1
        for k, n in sorted(kinds.items()):
            print(f"  {k:10s} {n}")
        print(f"change seq:   {s.doc.seq}")
        print(f"backups:      {len(backups_mod.list_backups(s.paths.backups))}")
        print(f"new project:  {r.created_new}")
        print(f"journal replayed: {r.journal_replayed}")
        if r.pdf_changed:
            print("WARNING: the PDF changed since these annotations were made")
        for n in r.notes:
            print(f"note: {n}")
    return 0


def cmd_note(a: argparse.Namespace) -> int:
    with _open(a.pdf) as s:
        page = s.doc.pages[a.page - 1]
        y = 40 + 20 * len(s.doc.annotations_on(page.id))
        s.execute(AddAnnots((TextAnnot(page_id=page.id, rect=Rect(40, y, 300, y + 18),
                                       text=a.text, color="#c8785a"),)))
        print(f"added note on page {a.page}; {len(s.doc)} annotations total")
    return 0


def cmd_recover(a: argparse.Namespace) -> int:
    try:
        _open(a.pdf).close()
        print("Sidecar is fine; nothing to recover.")
        return 0
    except SidecarDamaged as e:
        if not e.backups:
            print("No valid backups. Use --fresh to start over (damaged file is kept).")
            if not a.fresh:
                return 2
            with _open(a.pdf, start_fresh=True) as s:
                print(f"Started fresh; damaged file kept at {s.report.started_fresh_after_damage}")
            return 0
        b, _ = e.backups[0]
        with _open(a.pdf, recover_from=b.path) as s:
            print(f"Restored {b.path.name}, replayed {s.report.journal_replayed} journal changes; "
                  f"{len(s.doc)} annotations.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cyanide.devtools")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("info")
    i.add_argument("pdf")
    n = sub.add_parser("note")
    n.add_argument("pdf")
    n.add_argument("text")
    n.add_argument("--page", type=int, default=1)
    r = sub.add_parser("recover")
    r.add_argument("pdf")
    r.add_argument("--fresh", action="store_true")
    a = p.parse_args(argv)
    return {"info": cmd_info, "note": cmd_note, "recover": cmd_recover}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
