from eval_common import (
    abstention_metrics,
    latency_stats,
    lexical_metrics,
    percentile,
)


def _item():
    return {
        "id": "Q1",
        "question": "What is the third-party property damage limit under motor insurance?",
        "reference_answer": "Third-party property damage is covered up to PKR 2,000,000 per accident.",
        "reference_contexts": ["Third-party property damage up to PKR 2,000,000 per accident."],
        "answerable": True,
        "expected_abstain": False,
    }


def _response(answer):
    return {
        "answer": answer,
        "contexts": [{"text": "Third-party property damage up to PKR 2,000,000 per accident."}],
        "abstained": False,
    }


def test_good_answer_scores_high():
    scores = lexical_metrics(
        _item(),
        _response("Third-party property damage is covered up to PKR 2,000,000 per accident."),
    )
    assert scores["faithfulness"] > 0.9
    assert scores["context_recall"] > 0.9
    assert scores["answer_correctness"] > 0.9


def test_unrelated_answer_scores_lower():
    good = lexical_metrics(_item(), _response("Third-party property damage is PKR 2,000,000."))
    bad = lexical_metrics(_item(), _response("The weather is sunny and warm today."))
    assert bad["answer_correctness"] < good["answer_correctness"]
    assert bad["context_precision"] <= good["context_precision"]


def test_percentile_and_latency_stats():
    values = [10, 20, 30, 40, 50]
    assert percentile(values, 0.5) == 30
    stats = latency_stats(values)
    assert stats["count"] == 5
    assert stats["avg_ms"] == 30
    assert stats["p95_ms"] >= stats["p50_ms"]


def test_abstention_metrics():
    results = [
        {"answerable": True, "abstained": False},
        {"answerable": True, "abstained": True},
        {"answerable": False, "abstained": True},
        {"answerable": False, "abstained": False},
    ]
    metrics = abstention_metrics(results)
    assert metrics["overall_accuracy"] == 0.5
    assert metrics["over_abstention_rate"] == 0.5
    assert metrics["false_answer_rate"] == 0.5
