import pymupdf
import pytest

from cyanide.model.geometry import Point
from cyanide.ui.layout import PX_PER_PT, Layout, PageSpec


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_rotation_matches_pymupdf(rot):
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=400)
    page.set_rotation(rot)
    spec = PageSpec(200, 400, rot)
    assert spec.display_size == (page.rect.width, page.rect.height)
    for x, y in [(0, 0), (20, 50), (200, 400), (150, 10)]:
        expected = pymupdf.Point(x, y) * page.rotation_matrix
        got = spec.to_display(Point(x, y))
        assert got.x == pytest.approx(expected.x) and got.y == pytest.approx(expected.y)
        back = spec.from_display(got)
        assert back.x == pytest.approx(x) and back.y == pytest.approx(y)


def test_layout_stacks_and_centres():
    specs = [PageSpec(600, 800), PageSpec(800, 600), PageSpec(600, 800, 90)]
    L = Layout(specs, 1.0, 2000)
    assert L.content_width == 2000
    for r, s in zip(L.rects, specs):
        assert r.width == pytest.approx(s.display_size[0] * PX_PER_PT)
        assert (r.x0 + r.x1) / 2 == pytest.approx(1000)
    assert L.rects[1].y0 == pytest.approx(L.rects[0].y1 + L.gap)
    assert L.content_height == pytest.approx(L.rects[-1].y1 + L.pad)


def test_round_trip_canvas_page_coords():
    specs = [PageSpec(595, 842, r) for r in (0, 90, 180, 270)]
    L = Layout(specs, 1.7, 900)
    for i in range(4):
        p = Point(123.4, 456.7)
        c = L.from_page(i, p)
        assert L.page_at(c.x, c.y) == i
        q = L.to_page(i, c.x, c.y)
        assert q.x == pytest.approx(p.x) and q.y == pytest.approx(p.y)


def test_visible_and_current():
    specs = [PageSpec(595, 842)] * 50
    L = Layout(specs, 1.0, 1000)
    r10 = L.rects[10]
    vis = L.visible(r10.y0 + 10, r10.y0 + 20)
    assert list(vis) == [10]
    span = L.visible(L.rects[3].y1 - 5, L.rects[5].y0 + 5)
    assert list(span) == [3, 4, 5]
    assert L.current_page(r10.y0 - 100, r10.y1) == 10
    assert L.page_at(5, r10.y0 + 5) is None  # left of the page, on the desk


def test_fit_width():
    specs = [PageSpec(595, 842), PageSpec(842, 595)]
    z = Layout.fit_width_zoom(specs, 1000)
    L = Layout(specs, z, 1000)
    assert max(r.width for r in L.rects) == pytest.approx(1000 - 2 * L.pad)


def test_scroll_speed_follows_zoom():
    from cyanide.ui.layout import scroll_speed
    assert scroll_speed(1.0) == 2.0
    assert scroll_speed(2.0) > scroll_speed(1.0)          # zoomed in: faster too
    assert scroll_speed(0.6) < scroll_speed(0.4) < scroll_speed(0.25)
    assert scroll_speed(0.25) < 10                         # fast, but controllable
    assert scroll_speed(1.0, user=1.5) == 3.0
