"""Regression cases for CAP area unions, source preferences and simple rings."""
from __future__ import annotations

from itertools import permutations
from unittest.mock import patch
import xml.etree.ElementTree as ET

import pytest

from custom_components.lueftungsberater import auto_providers as ap
from custom_components.lueftungsberater import national_warnings as national
from custom_components.lueftungsberater.be_alert import _candidate_ids
from test_be_alert import BE_LOCATION, GUID, feed, row
from test_provider_location_regressions import NOW
from test_v0123_warning_geodata import alert, area, code

INSIDE = "50,6 50,7 51,7 51,6 50,6"
OUTSIDE = "40,2 40,3 41,3 41,2 40,2"
CROSS = "50,6 51,7 51,6 50,6.6 50,6"
POINT = (50.5, 6.5)
P = f"<polygon>{INSIDE}</polygon>"
C = "<circle>50.5,6.5 2</circle>"
BAD_P = "<polygon>bad</polygon>"
BAD_C = "<circle>50,6 -2</circle>"
MISS = f"<polygon>{OUTSIDE}</polygon>"
CODE = code("EMMA_ID|BE001")
SELECTOR = "<valueName>use_polygon_over_geocode</valueName>"


@pytest.mark.parametrize("bad", [BAD_P, BAD_C, "<polygon/>", f"<polygon>{CROSS}</polygon>"])
@pytest.mark.parametrize("good", [P, C])
@pytest.mark.parametrize("separate", [False, True])
def test_bad_piece_does_not_hide_independent_hit(bad, good, separate):
    joiner = "</area><area>" if separate else ""
    for first, last in ((bad, good), (good, bad)):
        record = ap._parse_cap_document(alert(first + joiner + last), *POINT)
        assert record is not None
        assert record.info_blocks[0].area_match is True
        with pytest.raises(ap.UnresolvedWarningArea):
            ap._parse_cap_document(alert(first + joiner + last), 45, 5)


def test_partial_union_keeps_height_only_from_proven_area():
    bad = BAD_P + "<altitude>2000</altitude>"
    good = P + "<altitude>15</altitude><ceiling>400</ceiling>"
    for parts in permutations([bad, good, MISS]):
        record = ap._parse_cap_document(alert("</area><area>".join(parts)), *POINT)
        assert (record.area_altitude, record.area_ceiling) == (15, 400)
        assert (record.info_blocks[0].altitude, record.info_blocks[0].ceiling) == (15, 400)
        assert not record.area_restriction_unknown


def test_bad_piece_alone_cannot_be_cancelled_by_exclusion_or_broader_code():
    for pieces in permutations([BAD_C, BAD_P, MISS]):
        with pytest.raises(ap.UnresolvedWarningArea):
            ap._parse_cap_document(alert("".join(pieces) + CODE), 50, 5.5)
    assert ap._parse_cap_document(alert(MISS), *POINT) is None


def test_mixed_atom_footprint_with_and_without_cap_link():
    link = '<link type="application/cap+xml" href="https://feeds.meteoalarm.org/test.cap"/>'
    for first, second in [(BAD_P, P), (P, BAD_P)]:
        entry = f"<entry><id>one</id>{first}{second}</entry>"
        records, links, failures = ap._parse_atom_entries(f"<feed>{entry}</feed>", *POINT)
        assert len(records) == 1 and not links and failures == 0
        assert ap._parse_atom_entries(f"<feed>{entry}</feed>", 30, 2) == ([], [], 1)
        with_link = entry.replace("</entry>", link + "</entry>")
        assert ap._parse_atom_entries(f"<feed>{with_link}</feed>", *POINT) == (
            [], ["https://feeds.meteoalarm.org/test.cap"], 0
        )


@pytest.mark.parametrize("fields", [
    SELECTOR + "<value>True</value><value>False</value>",
    SELECTOR + "<value>False</value><value>True</value>",
    SELECTOR + "<value>True</value><value/>",
    SELECTOR + "<value>True</value><value>invalid</value>",
    SELECTOR + "<valueName>something</valueName><value>True</value>",
    "<valueName>something</valueName>" + SELECTOR + "<value>True</value>",
    SELECTOR + "<value>False<extra>True</extra></value>",
    SELECTOR + "<value/>",
    SELECTOR,
])
def test_ambiguous_parameter_never_selects_first_value(fields):
    parameter = f"<parameter>{fields}</parameter>"
    for point in (POINT, (50, 5.5), (40, -10)):
        with pytest.raises(ap.UnresolvedWarningArea):
            ap._parse_cap_document(alert(P + CODE, parameter), *point)
    # A preference applies only to areas with a choice. An independent
    # footprint is still evidence for the location.
    for parts in ((P + CODE, C), (C, P + CODE)):
        assert ap._parse_cap_document(alert("</area><area>".join(parts), parameter), *POINT)
    assert ap._parse_cap_document(alert(P, parameter), *POINT)


def test_equal_separate_parameters_and_unrelated_parameter():
    other = "<parameter><valueName>unrelated</valueName><value>1</value><value>2</value></parameter>"
    parameter = f"<parameter>{SELECTOR}<value>  fAlSe </value></parameter>"
    parts = P + CODE + "<altitude>100</altitude>"
    for params in (parameter, other + parameter, parameter + parameter):
        assert ap._parse_cap_document(alert(parts, params), 50, 5.5).area_altitude == 100
        assert ap._parse_cap_document(alert(parts, params), *POINT) is None
        # Excluding a polygon must not widen a remaining explicit circle to
        # the entire region. This is the existing precedence for valid input.
        assert ap._parse_cap_document(alert(parts + C, params), 50, 5.5) is None
        assert ap._parse_cap_document(alert(parts + C, params), *POINT)
    assert ap._parse_cap_document(alert(parts, other), *POINT)


@pytest.mark.parametrize("ring", [
    CROSS,  # asymmetric bow tie, signed area is nonzero
    "0,0 4,0 4,4 2,0 0,4 0,0",  # non-adjacent vertex on an edge
    "0,0 4,0 2,0 2,3 0,3 0,0",  # adjacent reversal
    "0,0 3,0 3,2 1,2 1,0 0,0",  # reversal across closing vertex
    "0,0 4,0 4,4 2,2 0,4 2,2 0,0",  # repeated vertex
    "0,0 4,0 4,4 0,4 0,1 0,3 1,3 0,0",  # overlapping edges
    "0,0 5,0 2,3 4,-1 5,5 0,0",  # closing edge crosses an earlier edge
])
def test_invalid_rings_are_unknown_in_both_orientations(ring):
    vertices = ring.split()[:-1]
    for points in (vertices, vertices[::-1]):
        for i in range(len(points)):
            ordered = points[i:] + points[:i]
            polygon = " ".join(ordered + ordered[:1])
            for lat, lon in (POINT, (0, 0), (1, 1), (-60, 170)):
                with pytest.raises(ap.UnresolvedWarningArea):
                    ap._cap_polygon_contains(polygon, lat, lon)
            with pytest.raises(ap.UnresolvedWarningArea):
                ap._cap_area_matches(area(f"<polygon>{polygon}</polygon>" + CODE), 50, 5.5)


@pytest.mark.parametrize("ring", [
    INSIDE,
    "50,6 50,6 50,6.5 50,7 51,7 51,7 51,6 50,6 50,6",
    "50,6 50,7 51,7 50.7,6.5 51,6 50,6",
    "50,6 50,7 51,7 51,6.6 50.6,6.6 50.6,6.5999999999 51,6.5999999999 51,6 50,6",
])
def test_valid_vertices_edges_duplicates_concavity_and_narrow_gap(ring):
    for text in (ring, " ".join(reversed(ring.split()))):
        assert ap._cap_polygon_contains(text, *POINT)
        assert ap._cap_polygon_contains(text, 50, 6)
        assert ap._cap_polygon_contains(text, 50, 6.5)
        assert not ap._cap_polygon_contains(text, 40, 4)


def test_namespaced_duplicate_selector_fields_without_full_alert():
    xml = ET.fromstring(
        '<cap:info xmlns:cap="urn:oasis:names:tc:emergency:cap:1.2">'
        '<cap:parameter><cap:valueName>use_polygon_over_geocode</cap:valueName>'
        '<cap:value>True</cap:value><cap:value>False</cap:value></cap:parameter>'
        f'<cap:area>{P}{CODE}</cap:area></cap:info>'
    )
    with pytest.raises(ap.UnresolvedWarningArea):
        ap._cap_area_matches(xml, *POINT)


def test_at_alert_legacy_cap_union():
    for bad in ({"polygon": "invalid"}, {"polygon": CROSS}, None):
        for parts in ([bad, {"polygon": INSIDE}], [{"polygon": INSIDE}, bad]):
            item = {"consolidation_identifier": "one", "geometries": [], "polygons": parts}
            records, errors = national._parse_rows([item], BE_LOCATION, "AT")
            assert len(records) == 1 and errors == 0
        item["polygons"] = [bad, {"polygon": OUTSIDE}]
        assert national._parse_rows([item], BE_LOCATION, "AT") == ([], 1)


def test_be_alert_candidate_union():
    good = row()["area"][0]
    outside = {"type": "Polygon", "coordinates": [{"type": "LineString", "coordinates": [
        {"x": 1, "y": 1}, {"x": 1, "y": 2}, {"x": 2, "y": 2}, {"x": 1, "y": 1},
    ]}]}
    bad = {"type": "Polygon", "coordinates": [{"type": "LineString", "coordinates": []}]}
    with patch.object(ap.dt_util, "utcnow", return_value=NOW):
        for invalid in [bad, {}, None]:
            for parts in ([invalid, good], [good, invalid]):
                assert _candidate_ids(feed(items=[row(area=parts)]), BE_LOCATION) == ([GUID], 0)
            assert _candidate_ids(feed(items=[row(area=[invalid, outside])]), BE_LOCATION) == ([], 1)
        for parts in permutations(good["coordinates"] + bad["coordinates"]):
            mixed = {"type": "Polygon", "coordinates": list(parts)}
            assert _candidate_ids(feed(items=[row(area=[mixed])]), BE_LOCATION) == ([GUID], 0)


def test_selectors_are_local_to_each_info_and_circle_is_independent():
    parameter = f"<parameter>{SELECTOR}<value>True</value><value>False</value></parameter>"
    parts = P + CODE
    bad = alert(parts, parameter)
    good = alert(parts, f"<parameter>{SELECTOR}<value>False</value></parameter>")
    assert ap._parse_cap_document(alert(parts + C, parameter), *POINT)
    for first, last in ((bad, good), (good, bad)):
        combined = first.split("</alert>")[0] + "<info>" + last.split("<info>")[1]
        record = ap._parse_cap_document(combined, 50, 5.5)
        assert [x.area_match for x in record.info_blocks] == ([None, True] if first == bad else [True, None])
        with pytest.raises(ap.UnresolvedWarningArea):
            ap._parse_cap_document(combined, *POINT)


def test_polygon_is_checked_once_and_different_altitudes_stay_uncertain(monkeypatch):
    calls = []
    original = ap._cap_polygon_contains

    def counted(text, lat, lon):
        calls.append(text)
        return original(text, lat, lon)

    monkeypatch.setattr(ap, "_cap_polygon_contains", counted)
    text = alert(P + "<altitude>20</altitude></area><area>" + BAD_C + "</area><area>" +
                 P + "<altitude>200</altitude>")
    record = ap._parse_cap_document(text, *POINT)
    assert record.area_restriction_unknown and record.info_blocks[0].area_uncertain
    assert record.area_altitude is None and record.info_blocks[0].altitude is None
    assert calls == [INSIDE, INSIDE]


def test_two_valid_overlapping_pieces_are_still_a_union():
    polygon = "<polygon>50.2,6.2 50.2,7.2 51.2,7.2 51.2,6.2 50.2,6.2</polygon>"
    for parts in (P + polygon, polygon + P):
        assert ap._parse_cap_document(alert(parts), *POINT)
        assert ap._parse_cap_document(alert(parts), 50.1, 6.1)
        assert ap._parse_cap_document(alert(parts), 51.1, 7.1)
        assert ap._parse_cap_document(alert(parts), 53, 7) is None


def test_bad_entry_does_not_drop_other_warning_or_invent_clearance():
    malformed = f"<entry><id>bad</id><polygon>{CROSS}</polygon></entry>"
    good = f"<entry><id>valid</id>{P}</entry>"
    for entries in (malformed + good, good + malformed):
        records, links, errors = ap._parse_atom_entries(f"<feed>{entries}</feed>", *POINT)
        assert [r.warning_id for r in records] == ["valid"] and not links and errors == 1
        assert ap._parse_atom_entries(f"<feed>{entries}</feed>", 30, -10) == ([], [], 1)

