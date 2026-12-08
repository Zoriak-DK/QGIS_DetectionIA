import pytest

from detection_ia.core import (
    Detection,
    ResponseError,
    detections_to_map,
    extract_json,
    iou,
    match_class,
    merge_detections,
    normalize_label,
    parse_classes,
    parse_detections,
    plan_tiles,
    to_english,
    zone_pixel_size,
)


def test_zone_pixel_size():
    assert zone_pixel_size((0, 0, 100, 50), 0.5) == (200, 100)
    assert zone_pixel_size((0, 0, 100.2, 50), 0.5) == (201, 100)
    with pytest.raises(ValueError):
        zone_pixel_size((0, 0, 1, 1), 0)


def test_single_tile_when_zone_is_small():
    tiles = plan_tiles((1000, 2000, 1100, 2050), 0.5, tile_size=1024)
    assert len(tiles) == 1
    t = tiles[0]
    assert (t.width, t.height) == (200, 100)
    assert t.extent() == pytest.approx((1000, 2000, 1100, 2050))
    assert not (t.inner_left or t.inner_right or t.inner_top or t.inner_bottom)


def test_tiles_cover_zone_with_overlap():
    extent = (0, 0, 2500, 1200)
    tiles = plan_tiles(extent, 1.0, tile_size=1000, overlap=0.2)
    cols = sorted({t.col for t in tiles})
    rows = sorted({t.row for t in tiles})
    assert cols == [0, 800, 1500]
    assert rows == [0, 200]
    assert all(t.width == 1000 and t.height == 1000 for t in tiles)
    # Couverture complète
    assert min(t.xmin for t in tiles) == 0 and max(t.xmax for t in tiles) == 2500
    assert min(t.ymin for t in tiles) == 0 and max(t.ymax for t in tiles) == 1200
    first = tiles[0]
    assert first.inner_right and first.inner_bottom and not first.inner_left and not first.inner_top


def test_pixel_box_to_map():
    t = plan_tiles((100, 200, 300, 400), 2.0, tile_size=1024)[0]
    # pixel (10, 20)-(30, 40) -> x 120..160, y 400-80=320 .. 400-40=360
    assert t.pixel_box_to_map((10, 20, 30, 40)) == pytest.approx((120, 320, 160, 360))


def test_parse_classes_and_normalize():
    assert parse_classes("Avions, bateaux ;véhicules\navions") == ["Avions", "bateaux", "véhicules"]
    assert normalize_label("Véhicules") == "vehicule"
    assert normalize_label("Gas") == "gas"
    assert to_english("bateaux") == "boat"
    assert to_english("soucoupe") == "soucoupe"


def test_match_class():
    classes = ["avions", "bateaux", "véhicules"]
    assert match_class("Avion", classes) == "avions"
    assert match_class("airplane", classes) == "avions"
    assert match_class("small boat", classes) == "bateaux"
    assert match_class("vehicule", classes) == "véhicules"
    assert match_class("tank", classes) == "tank"
    assert match_class("", ["navires"]) == "navires"


def test_extract_json_variants():
    assert extract_json('```json\n[{"a": 1}]\n```') == [{"a": 1}]
    assert extract_json('Voici le résultat : [{"a": 1}] fin') == [{"a": 1}]
    assert extract_json("") == []
    with pytest.raises(ResponseError):
        extract_json("je ne vois rien")


def test_parse_gemini_box_2d():
    text = '[{"label": "avion", "box_2d": [100, 200, 300, 400], "score": 0.9}]'
    (d,) = parse_detections(text, 1000, 500, ["avions"])
    # box_2d = [ymin, xmin, ymax, xmax] normalisé -> pixels
    assert d.box == pytest.approx((200, 50, 400, 150))
    assert d.label == "avions" and d.score == 0.9 and d.raw_label == "avion"


def test_parse_bbox_2d_and_object_wrappers():
    text = '{"detections": [{"label": "boat", "bbox_2d": [500, 0, 1000, 250], "confidence": 85},' \
           ' {"label": "car", "bbox": {"x_min": 0, "y_min": 0, "x_max": 100, "y_max": 100}},' \
           ' {"label": "bad", "bbox_2d": [1, 2, 3]},' \
           ' {"label": "flat", "bbox_2d": [10, 10, 10, 500]}]}'
    dets = parse_detections(text, 200, 200, ["bateaux", "voitures"])
    assert len(dets) == 2
    assert dets[0].box == pytest.approx((100, 0, 200, 50))
    assert dets[0].label == "bateaux" and dets[0].score == pytest.approx(0.85)
    assert dets[1].label == "voitures" and dets[1].score is None


def test_parse_clamps_and_sorts_coordinates():
    (d,) = parse_detections('[{"label": "x", "bbox_2d": [900, 1200, -50, 100]}]', 100, 100, ["x"])
    assert d.box == pytest.approx((0, 10, 90, 100))


def test_merge_removes_duplicates_and_keeps_untruncated():
    full = Detection("avions", (0, 0, 10, 10), 0.6)
    partial = Detection("avions", (5, 0, 10, 10), 0.95, truncated=True)
    other_class = Detection("bateaux", (0, 0, 10, 10), 0.5)
    far = Detection("avions", (50, 50, 60, 60), 0.4)
    kept = merge_detections([partial, full, other_class, far])
    assert full in kept and partial not in kept
    assert other_class in kept and far in kept
    assert iou((0, 0, 10, 10), (5, 0, 15, 10)) == pytest.approx(1 / 3)


def test_detections_to_map_flags_truncated_boxes():
    tiles = plan_tiles((0, 0, 200, 100), 1.0, tile_size=128, overlap=0.25)
    t0 = tiles[0]
    dets = detections_to_map(t0, [Detection("x", (120, 10, 128, 20)), Detection("x", (10, 10, 20, 20))])
    assert dets[0].truncated and not dets[1].truncated
    assert dets[1].box == pytest.approx((10, 80, 20, 90))
