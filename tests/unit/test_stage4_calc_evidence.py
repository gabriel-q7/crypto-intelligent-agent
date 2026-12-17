"""Etapa 24: variação calculada pela ferramenta é evidência do ativo (erro real achado num trace de produção).

Trace 01a28137-bc57-75f2-98e4-68c6fc267825, "Qual foi a variação do ETH nos últimos 14 dias?": os pontos do histórico
ocupavam as 3 vagas da seleção, o cálculo ficava de fora e a resposta certa (-18,09%) era dada como contradita.
"""

import pytest

from app.verification.claims import extract_claims
from app.verification.evidence import build_evidence, select_evidence
from app.verification.nli import numeric_check

# Preços do trace (2026-12-02 a 2026-12-16).
ETH_PRICES = [1667.76, 1596.84, 1554.57, 1358.93, 1411.46, 1466.98, 1438.08, 1464.14, 1472.22, 1445.86, 1462.42, 1476.99,
              1455.0, 1386.79, 1366.0]


def history(symbol, prices):
    return {"ok": True, "tool": "get_price_history", "data": {"symbol": symbol, "coin_id": f"{symbol.lower()}-x", "points": [
        {"date": f"2026-12-{day:02d}", "price_usd": price} for day, price in enumerate(prices, start=2)]}}


def calculation(old, new, percent):
    return {"ok": True, "tool": "calculate_percent_change",
            "data": {"old": old, "new": new, "absolute_change": round(new - old, 2), "percent_change": percent}}


def check(answer, *observations):
    (claim,) = extract_claims(answer)
    return numeric_check(claim, select_evidence(claim, build_evidence(list(observations))))


ETH = history("ETH", ETH_PRICES)
ETH_CHANGE = calculation(1667.76, 1366.0, -18.09)


@pytest.mark.parametrize("answer", [
    "A variação percentual do ETH nos últimos 14 dias foi de **-18.09%**.",
    "A variação percentual calculada entre o preço inicial de US$ 1.667,76 e o preço final de US$ 1.366,00 foi de **-18.09%**.",
])
def test_calculated_change_supports_the_answer(answer):
    assert check(answer, ETH, ETH_CHANGE).label == "entailment"


def test_wrong_change_is_still_a_contradiction():
    assert check("A variação percentual do ETH nos últimos 14 dias foi de -35,00%.", ETH, ETH_CHANGE).label == "contradiction"


def test_change_of_another_asset_does_not_support_the_claim():
    btc = history("BTC", [50000.0, 40000.0])
    result = check("A variação percentual do ETH nos últimos 14 dias foi de -20,00%.", ETH, btc,
                   calculation(50000.0, 40000.0, -20.0))
    assert result.label == "contradiction"


def test_calculation_over_values_that_no_tool_returned_is_not_evidence():
    result = check("A variação percentual do ETH nos últimos 14 dias foi de +50,00%.", ETH, calculation(1000.0, 1500.0, 50.0))
    assert result.label == "contradiction"
