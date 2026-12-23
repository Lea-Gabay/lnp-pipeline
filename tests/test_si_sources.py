"""The supplementary information must fill holes and never do anything else.

These run against the REAL fill_field and coverage_key (see fake_merge_sources.py), with no
data files and no pipeline dependencies.
"""
from collections import defaultdict

import pytest

import merge_sources as MS
import si_sources as SI


@pytest.fixture
def paper():
    """LNP-1 has a size and a PDI, LNP-2 only a size, LNP-3 nothing."""
    org = defaultdict(list)
    org["formulations"] = [{"LNP-1": {}, "LNP-2": {}, "LNP-3": {}}]
    org["size_nm"] = [
        {"value": 95.0, "unit": "nm", "sample_code": "LNP-1", "drug_name": "LNP-1", "source": "paragraph"},
        {"value": 110.0, "unit": "nm", "sample_code": "LNP-2", "drug_name": "LNP-2", "source": "paragraph"},
    ]
    org["pdi"] = [{"value": 0.12, "sample_code": "LNP-1", "methodology": "LNP-1", "source": "paragraph"}]
    return org


def si_tables(rows):
    MS.STUB["table_entries"] = rows
    MS.STUB["tables"] = ({}, {}, [])
    MS.STUB["paragraphs"] = None
    MS.STUB["images"] = ({}, [], {})
    return {"name": "P__si", "tables": "x"}


def run(org, doc, fill_level="sample", alias=None):
    report = {}
    return SI.fill_from_si(org, MS.NameResolver(org), report, fill_level, doc, alias=alias), report


def test_fills_a_hole_without_overwriting(paper):
    doc = si_tables({"pdi": [
        {"value": 0.19, "sample_code": "LNP-2", "methodology": "LNP-2", "from": {"table": "Table S1"}},
        {"value": 0.12, "sample_code": "LNP-1", "methodology": "LNP-1", "from": {"table": "Table S1"}}]})
    rep_si, report = run(paper, doc)
    by_sample = {e["sample_code"]: e for e in paper["pdi"]}
    assert by_sample["LNP-2"]["value"] == 0.19, "the hole must be filled"
    assert by_sample["LNP-1"]["value"] == 0.12, "the article's value must survive"
    assert by_sample["LNP-2"]["source"] == "si_table"
    assert by_sample["LNP-2"]["document"] == "SI"
    assert report["pdi"]["si_table"] == 1
    assert rep_si["filled"] == {"pdi": 1}


def test_a_real_disagreement_is_flagged_and_the_article_wins(paper):
    doc = si_tables({"pdi": [{"value": 0.28, "sample_code": "LNP-1", "methodology": "LNP-1",
                              "from": {"table": "Table S1"}}]})
    rep_si, _ = run(paper, doc)
    assert [e["value"] for e in paper["pdi"]] == [0.12]
    assert len(rep_si["conflicts"]) == 1
    assert any("si_conflict" in f for f in paper["pdi"][0]["flags"])


def test_values_that_agree_within_tolerance_are_silent(paper):
    doc = si_tables({"pdi": [{"value": 0.123, "sample_code": "LNP-1", "methodology": "LNP-1",
                              "from": {"table": "Table S1"}}]})
    rep_si, _ = run(paper, doc)
    assert rep_si["conflicts"] == []
    assert "flags" not in paper["pdi"][0]


def test_an_unknown_formulation_is_parked_not_invented(paper):
    doc = si_tables({"size_nm": [{"value": 77.0, "sample_code": "Formulation Q",
                                  "drug_name": "Formulation Q", "from": {"table": "Table S2"}}]})
    rep_si, _ = run(paper, doc)
    assert len(paper["size_nm"]) == 2, "no new row may appear"
    assert [u["sample_in_si"] for u in rep_si["unassigned"]] == ["Formulation Q"]


def test_an_alias_makes_that_value_usable(paper):
    doc = si_tables({"size_nm": [{"value": 77.0, "sample_code": "Formulation Q",
                                  "drug_name": "Formulation Q", "from": {"table": "Table S2"}}]})
    rep_si, _ = run(paper, doc, alias={"Formulation Q": "LNP-3"})
    assert [e["value"] for e in paper["size_nm"] if e.get("sample_code") == "LNP-3"] == [77.0]
    assert rep_si["unassigned"] == []


def test_inside_the_si_a_table_beats_a_paragraph(paper):
    MS.STUB["table_entries"] = {"pdi": [{"value": 0.19, "sample_code": "LNP-2", "methodology": "LNP-2",
                                         "from": {"table": "Table S1"}}]}
    si_para = defaultdict(list)
    si_para["pdi"] = [{"value": 0.25, "sample_code": "LNP-2", "methodology": "LNP-2",
                       "source": "paragraph", "from": [{"paragraph": 4, "page": 2}]}]
    MS.STUB["paragraphs"] = (si_para, {1: {}}, {}, [], [], [])
    MS.STUB["images"] = ({}, [], {})
    run(paper, {"name": "P__si", "tables": "x", "paragraphs": {"results": []}})
    got = [(e["value"], e["source"]) for e in paper["pdi"] if e["sample_code"] == "LNP-2"]
    assert got == [(0.19, "si_table")]


def test_biodistribution_is_per_organ(paper):
    paper["biodistribution"] = [{"value": 12.0, "organ": "liver", "condition": "liver",
                                 "sample_code": "LNP-1", "source": "paragraph"}]
    doc = si_tables({"biodistribution": [
        {"value": 13.0, "organ": "liver", "condition": "liver", "sample_code": "LNP-1",
         "from": {"table": "Table S3"}},
        {"value": 4.5, "organ": "spleen", "condition": "spleen", "sample_code": "LNP-1",
         "from": {"table": "Table S3"}}]})
    rep_si, _ = run(paper, doc)
    assert sorted((e["organ"], e["value"]) for e in paper["biodistribution"]) == [
        ("liver", 12.0), ("spleen", 4.5)]
    assert len(rep_si["conflicts"]) == 1


def test_fill_level_field_only_fills_an_empty_field(paper):
    doc = si_tables({
        "pdi": [{"value": 0.19, "sample_code": "LNP-2", "methodology": "LNP-2", "from": {"table": "S1"}}],
        "zeta_potential_mv": [{"value": -22.0, "sample_code": "LNP-1", "from": {"table": "S1"}}]})
    run(paper, doc, fill_level="field")
    assert [e["value"] for e in paper["pdi"]] == [0.12]
    assert [e["value"] for e in paper["zeta_potential_mv"]] == [-22.0]


def test_no_supplementary_information_changes_nothing(paper):
    rep_si, _ = run(paper, None)
    assert (rep_si["documents"], rep_si["filled"]) == ([], {})
    assert len(paper["size_nm"]) == 2


@pytest.mark.parametrize("stem,expected", [
    ("10.1016_j.x__si", "10.1016_j.x"),
    ("10.1016_j.x__si2", "10.1016_j.x"),
    ("10.1016_j.x", None),
])
def test_si_name_of(stem, expected):
    assert SI.si_name_of(stem) == expected


def test_documents_are_found_from_the_image_keys():
    images = {"10.1016_j.x_Figure_1.png": {}, "10.1016_j.x__si_Figure_1.png": {},
              "10.1016_j.x__si2_Figure_7.png": {}}
    docs = SI.find_si_documents("10.1016_j.x", None, None, images)
    assert [d["name"] for d in docs] == ["10.1016_j.x__si", "10.1016_j.x__si2"]
    assert [d["image_keys"] for d in docs] == [["10.1016_j.x__si_Figure_1.png"],
                                               ["10.1016_j.x__si2_Figure_7.png"]]


def test_the_si_folder_is_recognised_by_keyword(tmp_path):
    (tmp_path / "sm_extraction_json").mkdir()
    (tmp_path / "sm_pdfs_content_vl_pro_content").mkdir()
    (tmp_path / "sm_images_final").mkdir()
    (tmp_path / "sm_extraction_json" / "P__si.json").write_text('{"results": []}')
    (tmp_path / "sm_pdfs_content_vl_pro_content" / "P__si_content.json").write_text('{"blocks": []}')
    (tmp_path / "image_results.json").write_text('{"P__si_Figure_1.png": {}}')
    tree = SI.si_tree(root=str(tmp_path))
    assert tree["results"].name == "sm_extraction_json"
    assert tree["blocks"].name == "sm_pdfs_content_vl_pro_content"
    assert len(tree["images"]) == 1
    assert [d["name"] for d in SI.si_documents_for("P", tree)] == ["P__si"]


def test_no_si_folder_at_all():
    assert SI.si_tree() is None
