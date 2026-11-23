import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))

from rules import MethodItem, chunks, flatten, normalize, normalize_kind, quote_in_text  # noqa: E402

SOURCE = (
    "Центральным представлением ТСПМ является представление о социотехническом "
    "объекте (\nкомпании) как\nнадбиологическом\nорганизме\n, как следующей ступени "
    "эволюции живой природы. Ключевым понятием является\nгомеостаз\n(устойчивость "
    "состояния)\u00a0– это «сигнально-регуляторная связь». Эшби: «\nСистема "
    "означает не\nвещь, а перечень переменных\n»."
)


def test_quote_survives_html_line_breaks_and_styles():
    norm = normalize(SOURCE)
    assert quote_in_text("о социотехническом объекте (компании) как надбиологическом организме, как", norm)
    assert quote_in_text("Гомеостаз (устойчивость состояния) — это \"сигнально-регуляторная связь\"", norm)
    assert quote_in_text("Эшби: « Система означает не вещь, а перечень переменных».", norm)


def test_ellipsis_parts_must_appear_in_order():
    norm = normalize(SOURCE)
    assert quote_in_text("Центральным представлением ТСПМ … эволюции живой природы", norm)
    assert not quote_in_text("эволюции живой природы … Центральным представлением ТСПМ", norm)


def test_paraphrase_is_rejected():
    norm = normalize(SOURCE)
    assert not quote_in_text("компания как биологический организм", norm)
    assert not quote_in_text("…", norm)


def test_drop_cap_split_word_matches():
    norm = normalize("11.\nА\nлгоритм\nпоиска ресурсов\n– последовательность действий")
    assert quote_in_text("Алгоритм поиска ресурсов – последовательность действий", norm)
    assert not quote_in_text("Алгоритм поиска решений", norm)


def test_chunks_cover_text_with_overlap():
    text = flatten(" ".join(f"Предложение номер {i}." for i in range(3000)))
    parts = list(chunks(text, size=5000, overlap=500))
    assert len(parts) > 1
    assert all(len(p) <= 5000 for p in parts)
    assert parts[0].endswith(".") and parts[-1].endswith("номер 2999.")


def test_kind_downgraded_when_structure_missing():
    base = dict(name="n", statement="s", stance="endorses", quotes=["q"])
    assert normalize_kind(MethodItem(kind="rule", condition="если X", **base)).kind == "principle"
    assert normalize_kind(MethodItem(kind="rule", condition="если X", action="делать Y", **base)).kind == "rule"
    assert normalize_kind(MethodItem(kind="procedure", steps=["один"], **base)).kind == "principle"


def test_response_unwraps_arguments_layer():
    from rules import SupportCheck

    v = {"index": 0, "verdict": "supported", "stance_ok": True, "reason": "r"}
    assert SupportCheck.model_validate({"arguments": {"verdicts": [v]}}).verdicts[0].index == 0
    assert SupportCheck.model_validate({"arguments": json.dumps({"verdicts": [v]})}).verdicts[0].index == 0
    assert SupportCheck.model_validate({"verdicts": [v]}).verdicts[0].index == 0


def test_balance_errors_are_fatal():
    from rules import is_fatal

    assert is_fatal(Exception('DeepseekException - {"message":"Insufficient Balance"}'))
    assert not is_fatal(Exception("1 validation error for ChunkExtraction"))
