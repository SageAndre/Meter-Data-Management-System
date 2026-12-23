"""Reading a client's list of sites and meters. Names and numbers are made up; no database needed."""

from __future__ import annotations

import io
import zipfile

import pytest

from mdms.client.site_list import ListRefused, read


def docx(*tables, body: str | None = None) -> bytes:
    cell = lambda t: "<w:tc><w:p><w:r><w:t>%s</w:t></w:r></w:p></w:tc>" % t.replace("&", "&amp;")
    xml = body if body is not None else "".join(
        "<w:tbl>" + "".join("<w:tr>" + "".join(cell(c) for c in row) + "</w:tr>" for row in t) + "</w:tbl>" for t in tables)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   f"<w:body>{xml}</w:body></w:document>")
    return out.getvalue()


def by_number(rows):
    return {r["meter_number"]: r for r in rows}


def test_headings_with_their_meters():
    rows = read("list.docx", docx([
        ["METER NO.", "FIRMWARE", "METER LOCATION", "METER MODEL"],
        ["North School", "", "", ""],
        ["1000000001", "Bulk", "", "XY"],
        ["'020000000001", "1.2.3", "Kitchen & Hall", "Maker"],
        ["", "", "Guard House", "Maker"],
        ["South School", "", "", ""],
        ["020000000002", "1.2.3", "Kitchen", "Maker"],
        ["1000000002", "Bulk meter", "", ""],
    ]))
    assert [(r["site"], r["place"], r["meter_number"], r["bulk"]) for r in rows] == [
        ("North School", "Bulk meter", "1000000001", True), ("North School", "Kitchen & Hall", "020000000001", False),
        ("North School", "Guard House", "", False), ("South School", "Kitchen", "020000000002", False),
        ("South School", "Bulk meter", "1000000002", True)]
    assert rows[0]["model"] == "XY" and rows[1]["firmware"] == "1.2.3"
    assert rows[2]["notes"] == ["no_number"]


def test_shared_cells_and_rows_that_are_their_own_site():
    rows = by_number(read("list.docx", docx([
        ["SITE", "METER NUMBER", "METER MODEL", ""],
        ["East Clinic", "", "", ""],
        ["Toilet block -1.2.3", "020000000001", "Maker", ""],
        ["LAB1.2.3", "020000000002", "Maker", ""],
        ["BULK", "1000000001", "", ""],
        ["West Clinic", "", "", ""],
        ["1.2.3", "020000000003", "Maker", ""],
        ["", "", "", ""],
        ["Depot", "1000000002", "BULK", ""],
        ["Works block", "020000000004", "Maker", "1.2.3"],
        ["Bus Rank", "1000000003", "BULK", ""],
        ["Far Clinic", "020000000005", "Maker", "1.2.3"],
        ["", "", "", ""],
        ["Fire Post", "1000000004", "Maker", ""],
    ] + [[f"Block {i}", f"0200000001{i:02}", "Maker", ""] for i in range(10)])))
    where = {n: (r["site"], r["place"]) for n, r in rows.items()}
    assert where["020000000001"] == ("East Clinic", "Toilet block")
    assert where["020000000002"] == ("East Clinic", "LAB")
    assert where["1000000001"] == ("East Clinic", "Bulk meter")
    assert where["020000000003"] == ("West Clinic", "Main meter")
    assert where["1000000002"] == ("Depot", "Bulk meter") and where["020000000004"] == ("Depot", "Works block")
    assert where["1000000003"] == ("Bus Rank", "Bulk meter")
    assert where["020000000005"] == ("Far Clinic", "Main meter")
    assert rows["1000000002"]["notes"] == ["site_from_row"]
    assert rows["1000000004"]["notes"] == ["site_from_row", "looks_bulk"]      # shaped like the bulk numbers, not marked


def test_csv_with_named_columns():
    rows = read("list.csv", "Site;Place;Meter number\nEstate;House 1;020000000001\n;House 2;020000000001\n;House 2;2.7E+11\n".encode("utf-8-sig"))
    assert [(r["site"], r["place"], r["meter_number"], r["notes"]) for r in rows] == [
        ("Estate", "House 1", "020000000001", []), ("Estate", "House 2", "020000000001", ["number_repeated"]),
        ("Estate", "House 2", "", ["number_shortened", "place_repeated"])]


@pytest.mark.parametrize("name,data,code", [
    ("a.docx", b"", "list_empty"), ("a.pdf", b"%PDF-1.7", "list_type_unsupported"),
    ("a.docx", b"PK\x03\x04broken", "list_type_unsupported"), ("a.csv", b"\n\n", "list_has_no_meters"),
    ("a.docx", docx(body="<!DOCTYPE x>"), "list_type_unsupported"), ("a.csv", b"x\n" * 2001, "list_too_long")])
def test_refusals(name, data, code):
    with pytest.raises(ListRefused, match=code):
        read(name, data)


def test_letters_in_front_of_a_number_are_left_out_with_a_note():
    rows = read("list.csv", b"Site,Place,Meter number\nHill School,Kitchen,ABCD270002068666\nHill School,Hall,270002068667\n")
    got = by_number(rows)
    assert got["270002068666"]["notes"] == ["number_prefix_removed"]
    assert got["270002068667"]["notes"] == []
