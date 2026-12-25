import io
import time
from collections import Counter
from pathlib import Path

import pytest
from lxml import etree

from core.model import find_attribute
from core.parser import (
    COUNTED,
    MalformedXMLError,
    NotPowerCenterError,
    UnsafeXMLError,
    parse_file,
)

from .builders import codes, document, instance, parse, port, table, tag, transformation

FIXTURE = Path(__file__).parents[1] / "fixtures" / "customers.xml"


def read(text: str | bytes):
    return parse_file(io.BytesIO(text.encode() if isinstance(text, str) else text))


def test_counts_match_an_independent_reading_of_the_xml():
    independent = Counter(e.tag for e in etree.parse(FIXTURE).iter(etree.Element))
    parsed = parse_file(FIXTURE)
    assert {t: parsed.model_counts[t] for t in COUNTED} == {t: independent[t] for t in COUNTED}
    assert parsed.model_counts["CONNECTOR"] == 26  # عُدّت يدوياً: 22 في الـ Mapping و4 في الـ Mapplets
    assert parsed.model_counts["TARGETFIELD"] == 9
    assert "count_mismatch" not in codes(parsed)


def test_model_content():
    shared, dwh = parse_file(FIXTURE).folders
    assert (shared.name, dwh.name, dwh.repository) == ("SHARED_OBJECTS", "DWH", "REP_TEST")
    assert shared.sources[0].description == "عملاء"
    (mapping,) = dwh.mappings
    assert [t.name for t in mapping.transformations] == [
        "SQ_CUSTOMERS",
        "EXP_CUSTOMER",
        "FIL_AMOUNT",
        "SEQ_KEY",
    ]
    assert find_attribute(mapping.transformations[2].attributes, "filter condition") == "AMOUNT > 0"
    assert dwh.sessions[0].workflow_name == "wf_DIM"


def test_known_but_unanalyzed_elements_are_reported():
    parsed = parse_file(FIXTURE)
    assert [(str(d.code), d.detail) for d in parsed.diagnostics] == [
        ("element_not_analyzed", "MAPPING/TARGETLOADORDER")
    ]


def test_unknown_elements_are_reported_with_counts_at_every_level():
    parsed = parse(
        tag("NEWTHING", NAME="n"),
        tag("MAPPING", tag("ODD"), tag("ODD"), NAME="m"),
        before=tag("STRANGE"),
    )
    found = {(d.detail, d.count) for d in parsed.diagnostics if d.code == "unknown_element"}
    assert found == {("FOLDER/NEWTHING", 1), ("MAPPING/ODD", 2), ("REPOSITORY/STRANGE", 1)}


def test_elements_lost_inside_an_unknown_parent_raise_a_count_mismatch():
    parsed = parse(tag("WRAPPER", tag("MAPPING", NAME="hidden")))
    assert "count_mismatch" in codes(parsed)


def test_missing_attribute_and_duplicates():
    parsed = parse(
        tag("MAPPING", instance("I"), instance("I"), tag("CONNECTOR", FROMINSTANCE="I"), NAME="m"),
        transformation("E", "Expression", port("P", "INPUT"), port("P", "INPUT")),
    )
    details = {d.detail for d in parsed.diagnostics}
    assert {"CONNECTOR@TOFIELD", "INSTANCE I", "E port P"} <= details


def test_session_sql_override_is_reported_without_its_text():
    parsed = parse(
        tag(
            "SESSION",
            tag(
                "SESSTRANSFORMATIONINST",
                tag("ATTRIBUTE", NAME="Sql Query", VALUE="select secret_column from t"),
                SINSTANCENAME="SQ",
            ),
            NAME="s",
            MAPPINGNAME="m",
        )
    )
    (diagnostic,) = [d for d in parsed.diagnostics if d.code == "session_sql_override"]
    assert (diagnostic.owner, diagnostic.instance) == ("m", "SQ")
    assert "secret_column" not in repr(parsed.diagnostics)


def test_windows_1256_encoding():
    text = document(table("SOURCE", "جدول", "A")).decode()
    data = ('<?xml version="1.0" encoding="Windows-1256"?>' + text).encode("cp1256")
    assert read(data).folders[0].sources[0].name == "جدول"


def test_script_inside_expression_stays_plain_text():
    payload = "'<script>alert(1)</script>'"
    parsed = parse(transformation("E", "Expression", port("O", "OUTPUT", payload)))
    assert parsed.folders[0].transformations[0].ports[0].expression == payload


# --------------------------------------------------------------------- الأمان
def test_plain_doctype_is_accepted_without_loading_the_dtd():
    text = '<!DOCTYPE POWERMART SYSTEM "http://127.0.0.1:9/powrmart.dtd">' + document().decode()
    started = time.monotonic()
    assert read(text).folders[0].name == "F"
    assert time.monotonic() - started < 1


@pytest.mark.parametrize(
    "declaration",
    [
        '<!ENTITY x SYSTEM "file:///etc/passwd">',
        '<!ENTITY x "expanded">',
        '<!ENTITY % x SYSTEM "http://127.0.0.1:9/evil.dtd"> %x;',
    ],
    ids=["external", "internal", "parameter"],
)
def test_entity_declarations_are_rejected(declaration):
    with pytest.raises(UnsafeXMLError):
        read(f"<!DOCTYPE POWERMART [{declaration}]><POWERMART/>")


def test_entity_bomb_in_an_attribute_is_rejected_quickly():
    levels = "".join(f'<!ENTITY e{i} "{f"&e{i - 1};" * 10}">' for i in range(1, 12))
    text = f'<!DOCTYPE POWERMART [<!ENTITY e0 "aaaaaaaaaa">{levels}]><POWERMART A="&e11;"/>'
    started = time.monotonic()
    with pytest.raises((UnsafeXMLError, MalformedXMLError)):
        read(text)
    assert time.monotonic() - started < 2


@pytest.mark.parametrize("data", [b"", b"PK\x03\x04", b"<POWERMART><REPOSITORY>", b"a,b,c"])
def test_non_xml_content(data):
    with pytest.raises(MalformedXMLError):
        read(data)


def test_other_xml_root():
    with pytest.raises(NotPowerCenterError):
        read("<html/>")
