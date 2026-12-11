from types import SimpleNamespace

import prompt as prompt_lib


def _chunks():
    return [
        SimpleNamespace(
            text="Third-party property damage is limited to PKR 2,000,000 per accident.",
            title="Motor Insurance Policy Wording",
            page=2,
            section="Section 2: Coverages",
            source="data/sample/motor_insurance_policy.md",
        ),
        SimpleNamespace(
            text="The insurer must be notified within 3 days.",
            title="Motor Insurance Policy Wording",
            page=4,
            section="Section 4: Claim Procedure",
            source="data/sample/motor_insurance_policy.md",
        ),
    ]


def test_context_blocks_are_numbered_and_formatted():
    blocks = prompt_lib.build_context_blocks(_chunks())
    assert [b.index for b in blocks] == [1, 2]
    formatted = prompt_lib.format_context(blocks)
    assert "[1]" in formatted and "[2]" in formatted
    assert "Page 2" in formatted
    assert "Section: Section 4: Claim Procedure" in formatted


def test_empty_context_is_skipped():
    blocks = prompt_lib.build_context_blocks([SimpleNamespace(text="  ", title="x", page=None, section="", source="")])
    assert blocks == []


def test_build_messages_contains_question_and_abstain_instruction():
    blocks = prompt_lib.build_context_blocks(_chunks())
    system, user = prompt_lib.build_messages("What is the third-party limit?", blocks)
    assert prompt_lib.ABSTAIN_TOKEN in system
    assert "What is the third-party limit?" in user
    assert prompt_lib.ABSTAIN_TOKEN in user


def test_parse_citations_deduplicates_and_validates():
    answer = "Cover is PKR 2,000,000 [1] and notice is 3 days [2][1]. Ignore [9]."
    assert prompt_lib.parse_citation_indices(answer, 2) == [1, 2]
    assert prompt_lib.parse_citation_indices("No citations here", 2) == []
    assert prompt_lib.parse_citation_indices("See [1, 2]", 2) == [1, 2]
    assert prompt_lib.parse_citation_indices("See 【1】 and [2]", 2) == [1, 2]


def test_abstention_detection():
    assert prompt_lib.is_abstention(prompt_lib.ABSTAIN_TOKEN)
    assert prompt_lib.is_abstention("The context does not contain enough information to answer.")
    assert prompt_lib.is_abstention("")
    assert not prompt_lib.is_abstention("The third-party limit is PKR 2,000,000 [1].")


def test_partial_cited_answer_is_not_abstention():
    answer = (
        "Motor cover includes flood damage [1]. The excerpts do not contain "
        "enough information about home exclusions."
    )
    assert not prompt_lib.is_abstention(answer)


def test_clean_answer_removes_token():
    cleaned = prompt_lib.clean_answer(f"{prompt_lib.ABSTAIN_TOKEN}")
    assert cleaned == ""
    assert prompt_lib.clean_answer("Answer [1]") == "Answer [1]"
