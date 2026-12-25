from core.impact import CONTROL, VALUE, Field, Link, TableNames, spread


def f(text):
    return Field(*text.split("."))


def link(source, target, kind=VALUE, mapping=1):
    return Link(f(source), f(target), mapping, mapping * 10, kind, "complete")


def run(links, *seeds, downstream=True, **options):
    calls = []

    def neighbours(fields):
        calls.append(fields)
        near = 0 if downstream else 1
        return [item for item in links if item[near] in fields]

    impact = spread([f(s) for s in seeds], neighbours, downstream=downstream, **options)
    return impact, calls


def rows(impact):
    return [(str(r.field), r.distance, r.in_value) for r in impact.reached]


CHAIN = [
    link("S.A", "STG.A", mapping=1),
    link("STG.A", "DIM.A", mapping=2),
    link("STG.A", "DIM.B", CONTROL, mapping=2),
    link("DIM.B", "MART.X", mapping=3),
    link("OTHER.A", "MART.Y", mapping=4),
]


def test_downstream_chain():
    impact, calls = run(CHAIN, "S.A")
    # ما يلي حقلاً لا يتأثر إلا بالتحكم يبقى تحكماً، ولو كان رابطه قيمة
    assert rows(impact) == [
        ("STG.A", 1, True),
        ("DIM.A", 2, True),
        ("DIM.B", 2, False),
        ("MART.X", 3, False),
    ]
    assert impact.mappings == {1, 2, 3}
    assert len(calls) == 4  # استدعاء واحد لكل طبقة


def test_upstream_chain():
    impact, _ = run(CHAIN, "MART.X", downstream=False)
    assert rows(impact) == [("DIM.B", 1, True), ("STG.A", 2, False), ("S.A", 3, False)]


def test_value_path_wins_over_a_shorter_control_path():
    links = [link("S.A", "T.X", CONTROL), link("S.A", "M.A"), link("M.A", "T.X")]
    impact, _ = run(links, "S.A")
    assert rows(impact) == [("M.A", 1, True), ("T.X", 1, True)]
    assert len(impact.reached[1].links) == 2


def test_cycle_ends_and_seed_does_not_affect_itself():
    impact, _ = run([link("A.X", "B.X"), link("B.X", "A.X"), link("A.X", "A.X")], "A.X")
    assert rows(impact) == [("B.X", 1, True)]
    assert len(impact.links) == 3


def test_constants_are_final():
    constant = Field("", "'CRM'", "constant")
    links = [Link(constant, f("T.X"), 1, 1, VALUE, "complete")]
    impact, calls = run(links, "T.X", downstream=False)
    assert [r.field for r in impact.reached] == [constant]
    assert len(calls) == 1


def test_limit_is_reported():
    links = [link("S.A", f"T.C{n}") for n in range(5)]
    impact, _ = run(links, "S.A", limit=3)
    assert impact.truncated
    assert len(impact.reached) == 3
    assert len(impact.links) == 3
    assert not run(links, "S.A", limit=5)[0].truncated


def test_table_names_join_schema_only_when_the_plain_name_exists():
    names = TableNames(["dim_x", "DWH.DIM_X", "A.LOG", "B.LOG", '"Q"', "", " "])
    assert list(names) == ["A.LOG", "B.LOG", "DIM_X", "Q"]
    assert names.written("Dim_X") == ["dim_x", "DWH.DIM_X"]
    assert names.written("a.log") == ["A.LOG"]
    assert "LOG" not in names
    assert "stg.dim_x" in names
    assert names.matching("log") == ["A.LOG", "B.LOG"]
    assert names.matching("dwh") == ["DIM_X"]
