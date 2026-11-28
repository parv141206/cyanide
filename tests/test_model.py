import random

import pytest

from cyanide.model import (AddAnnots, Batch, Document, DocumentError, History, InkAnnot,
                           InsertPage, MarkupAnnot, Page, Point, Rect, RemoveAnnots, RemovePage,
                           SchemaError, ShapeAnnot, TextAnnot, UpdateAnnots, command_from_dict)
from cyanide.model.schema import annot_from_dict, annot_to_dict, document_from_dict, document_to_dict

from .helpers import random_annot, snapshot


def doc3() -> Document:
    return Document.new("0" * 64, "x.pdf", 3)


def test_annotation_validation():
    with pytest.raises(ValueError):
        TextAnnot(page_id="src-0", color="red")
    with pytest.raises(ValueError):
        MarkupAnnot(page_id="src-0", rects=())
    with pytest.raises(ValueError):
        InkAnnot(page_id="src-0", strokes=((),))
    with pytest.raises(ValueError):
        ShapeAnnot(page_id="src-0", shape="star")


def test_every_type_round_trips_through_json():
    rng = random.Random(1)
    for _ in range(200):
        a = random_annot(rng, "src-1", image_ref="a" * 64 + ".png")
        assert annot_from_dict(annot_to_dict(a)) == a


def test_schema_rejects_garbage():
    for bad in [None, [], {"type": "nope"}, {"type": "text", "id": "x"},
                {"type": "ink", "id": "x", "page_id": "p", "color": "#000000", "opacity": 1,
                 "strokes": [[1, 2, 3]], "width": 1},
                {"type": "text", "id": "x", "page_id": "p", "color": "#000000", "opacity": True,
                 "rect": [0, 0, 1, 1], "text": "", "font_size": 3}]:
        with pytest.raises(SchemaError):
            annot_from_dict(bad)


def test_move_and_resize():
    ink = InkAnnot(page_id="src-0", strokes=((Point(0, 0), Point(10, 10)),), width=2)
    moved = ink.moved(5, 5)
    assert moved.strokes[0][0] == Point(5, 5)
    r = ink.resized(Rect(0, 0, 22, 22))
    assert r.bbox() == Rect(0, 0, 22, 22)
    t = TextAnnot(page_id="src-0", rect=Rect(10, 10, 0, 0))
    assert t.rect == Rect(0, 0, 10, 10)  # normalised
    hl = MarkupAnnot(page_id="src-0", rects=(Rect(0, 0, 5, 5),))
    assert hl.moved(3, 3) is hl  # markup is snapped to text


def test_add_remove_update_inverse():
    doc = doc3()
    before = snapshot(doc)
    a = TextAnnot(page_id="src-0", text="hi")
    add = AddAnnots((a,))
    add.apply(doc)
    assert doc.get(a.id) == a
    upd = UpdateAnnots((a,), (a.moved(1, 1),))
    upd.apply(doc)
    upd.inverse().apply(doc)
    assert doc.get(a.id) == a
    add.inverse().apply(doc)
    assert snapshot(doc) == before


def test_remove_restores_z_order():
    doc = doc3()
    annots = [TextAnnot(page_id="src-0", text=str(i)) for i in range(5)]
    AddAnnots(tuple(annots)).apply(doc)
    order = [a.id for a in doc.annotations()]
    rm = RemoveAnnots.of(doc, [annots[3].id, annots[1].id])
    rm.apply(doc)
    rm.inverse().apply(doc)
    assert [a.id for a in doc.annotations()] == order


def test_stale_update_is_rejected_without_side_effects():
    doc = doc3()
    a = TextAnnot(page_id="src-0", text="a")
    AddAnnots((a,)).apply(doc)
    snap = snapshot(doc)
    with pytest.raises(DocumentError):
        UpdateAnnots((a.moved(9, 9),), (a.moved(1, 1),)).apply(doc)
    assert snapshot(doc) == snap


def test_batch_is_all_or_nothing():
    doc = doc3()
    a = TextAnnot(page_id="src-0", text="a")
    snap = snapshot(doc)
    bad = Batch((AddAnnots((a,)), AddAnnots((a,))))  # second add duplicates
    with pytest.raises(DocumentError):
        bad.apply(doc)
    assert snapshot(doc) == snap


def test_pages_insert_and_delete():
    doc = doc3()
    p = Page.blank(595, 842, "lined")
    InsertPage(1, p).apply(doc)
    assert [x.id for x in doc.pages] == ["src-0", p.id, "src-1", "src-2"]
    with pytest.raises(DocumentError):
        RemovePage(0, doc.pages[0]).apply(doc)  # original pages are protected
    note = TextAnnot(page_id=p.id, text="on blank page")
    AddAnnots((note,)).apply(doc)
    # deleting a page with annotations is a batch: annots first, then page
    cmd = Batch((RemoveAnnots.of(doc, [note.id]), RemovePage(1, p)))
    snap = snapshot(doc)
    cmd.apply(doc)
    assert len(doc.pages) == 3 and len(doc) == 0
    cmd.inverse().apply(doc)
    assert snapshot(doc) == snap


def test_commands_serialise():
    doc = doc3()
    rng = random.Random(7)
    annots = tuple(random_annot(rng, "src-2") for _ in range(4))
    p = Page.blank(100, 200, "grid")
    cmds = [AddAnnots(annots), UpdateAnnots(annots[:1], (annots[0].moved(2, 2),)),
            Batch((InsertPage(0, p), AddAnnots((TextAnnot(page_id=p.id),))), label="x")]
    for c in cmds:
        rebuilt = command_from_dict(c.to_dict())
        assert rebuilt.to_dict() == c.to_dict()
    for c in cmds:
        command_from_dict(c.to_dict()).apply(doc)
    assert document_from_dict(document_to_dict(doc)) == doc


def test_history():
    h = History()
    doc = doc3()
    a = TextAnnot(page_id="src-0")
    c = AddAnnots((a,), label="Add text")
    c.apply(doc)
    h.record(c)
    assert h.undo_label() == "Add text"
    h.pop_undo().apply(doc)
    assert len(doc) == 0
    h.pop_redo().apply(doc)
    assert len(doc) == 1


def test_schema_v1_migrates_to_v2(tmp_path):
    import hashlib
    import json

    from cyanide.persistence import sidecar
    from cyanide.persistence.sidecar import _canonical
    doc = doc3()
    AddAnnots((TextAnnot(page_id="src-1", text="old"),)).apply(doc)
    body = document_to_dict(doc)
    del body["project_id"]
    env = {"schema_version": 1, "app": "cyanide", "saved_at": 0,
           "checksum": hashlib.sha256(_canonical(body)).hexdigest(), "document": body}
    migrated = sidecar.decode(json.dumps(env).encode())
    assert migrated.project_id and len(migrated) == 1
    again = sidecar.decode(json.dumps(env).encode())
    assert again.project_id == migrated.project_id  # deterministic


def test_newer_schema_is_refused():
    import json

    from cyanide.persistence import sidecar
    env = {"schema_version": 99, "app": "cyanide", "checksum": "x", "document": {}}
    with pytest.raises(sidecar.SidecarError):
        sidecar.decode(json.dumps(env).encode())


def test_freehand_arrow():
    from cyanide.model import Point
    from cyanide.model.hittest import hit
    curve = tuple(Point(100 + t * 4, 100 + (t / 3) ** 2) for t in range(20))
    a = InkAnnot(page_id="p", strokes=(curve,), width=2.0, color="#000000", arrow=True)
    plain = InkAnnot(page_id="p", strokes=(curve,), width=2.0, color="#000000")
    left, tip, right = a.drawn_strokes()[-1]
    assert tip == curve[-1] and len(a.drawn_strokes()) == 2 and len(plain.drawn_strokes()) == 1
    # wings trail behind the tip, on either side of the stroke's final direction
    assert left.x < tip.x and right.x < tip.x
    assert a.bbox().contains(left) and a.bbox().contains(right)
    assert hit(a, left, 1.0) and not hit(plain, left, 0.5)
    # survives a save/load round trip; plain ink stays without the key
    assert annot_from_dict(annot_to_dict(a)) == a
    assert "arrow" not in annot_to_dict(plain)
    assert a.moved(5, 5).arrow and a.resized(a.bbox().inflated(10)).arrow
