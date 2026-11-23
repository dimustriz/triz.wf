import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))

from graph import Step, make_node  # noqa: E402


def item(i, file, date, statement):
    return {"id": str(i), "file": file, "title": file, "date": date, "date_source": "signature",
            "stance": "endorses", "kind": "concept", "name": "n", "statement": statement, "quotes": ["q"]}


def test_same_article_versions_are_repetitions_and_latest_is_current():
    members = [(0, item(0, "a", "2008", "old")), (1, item(1, "b", "2021", "new short")),
               (2, item(2, "b", "2021", "new and more complete"))]
    steps = {1: Step(member=1, relation="changed", note="x"), 2: Step(member=2, relation="changed", note="y")}
    node = make_node(members, steps)
    assert [v["relation"] for v in node["versions"]] == [None, "changed", "same"]
    assert node["statement"] == "new and more complete"
    assert node["status"] == "evolved"


def test_other_authors_never_become_current():
    late_other = {**item(1, "b", "2015", "чужой текст"), "author": "other"}
    node = make_node([(0, item(0, "a", "2008", "мысль автора")), (1, late_other)], {})
    assert node["statement"] == "мысль автора"


def test_candidate_clusters_link_across_blocks():
    import numpy as np

    from graph import candidate_clusters

    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    vecs = np.stack([a, b, a, b, a])  # similar items sit in different blocks
    clusters = sorted(sorted(c) for c in candidate_clusters(vecs, 0.9, block=2))
    assert clusters == [[0, 2, 4], [1, 3]]


def test_reversed_requires_stance_flip():
    a, b = item(0, "a", "2008", "x"), item(1, "b", "2013", "y")
    node = make_node([(0, a), (1, b)], {1: Step(member=1, relation="reversed", note="n")})
    assert node["versions"][1]["relation"] == "changed"
    node = make_node([(0, a), (1, {**b, "stance": "criticizes"})], {1: Step(member=1, relation="reversed", note="n")})
    assert node["status"] == "reversed"


def test_assessment_after_quoting_is_not_a_reversal():
    quoted = {**item(0, "ee8", "2005", "классическая формулировка"), "stance": "reports"}
    critique = {**item(1, "ee9", "2006", "критика"), "stance": "criticizes"}
    node = make_node([(0, quoted), (1, critique)], {1: Step(member=1, relation="reversed", note="n")})
    assert node["versions"][1]["relation"] == "assessed"
    assert node["status"] == "assessed"


def test_unchanged_source_text_is_never_evolution():
    from rules import normalize

    entry = "Принципы – это способы разделения. Пояснение. Любое разделение недопустимо."
    texts = {"ee15": normalize(entry), "ee16": normalize(entry)}
    a = {**item(0, "ee15", "2021-03", "определение"), "quotes": ["Принципы – это способы разделения."]}
    b = {**item(1, "ee16", "2021-05", "определение + критика"), "stance": "criticizes",
         "quotes": ["Принципы – это способы разделения.", "Любое разделение недопустимо."]}
    node = make_node([(0, a), (1, b)], {1: Step(member=1, relation="reversed", note="n")}, texts)
    assert node["versions"][1]["relation"] == "same"
    assert node["status"] == "stable"
