"""Direct unit tests for maistro.classifier.keyword scoring arithmetic."""

from __future__ import annotations

from maistro.classifier.keyword import score_keywords
from maistro.types.config import TaskTypeConfig


def test_score_keywords_exact_weights_and_zero_threshold() -> None:
    cfg = {"code": TaskTypeConfig(name="code", keywords=[])}
    assert score_keywords("write a function", cfg) == {"code": 3.0}

    kw_cfg = {"code": TaskTypeConfig(name="code", keywords=["alpha", "gamma"])}
    assert score_keywords("alpha beta", kw_cfg) == {"code": 1.0}
    assert score_keywords("unrelated text", kw_cfg) == {}

    # Strong (+3.0) + Negative (-2.0) == +1.0
    assert score_keywords("write a function what is the", cfg) == {"code": 1.0}

    # Negative only (-2.0 <= 0) must be excluded (kills score != 0 and score > -1)
    assert score_keywords("what is the", cfg) == {}
