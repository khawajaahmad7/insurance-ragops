from common.query import expand_short_query


def test_typo_travel_is_expanded():
    expanded = expand_short_query("ravel")
    assert "travel insurance" in expanded.lower()
    assert expanded != "ravel"


def test_domain_words_expand():
    assert "motor insurance" in expand_short_query("motor").lower()
    assert "home insurance" in expand_short_query("home").lower()
    assert "claim procedures" in expand_short_query("claims").lower()
    assert "motor, home and travel" in expand_short_query("insurance").lower()


def test_specific_questions_are_unchanged():
    question = "Does motor insurance cover damage caused by flooding?"
    assert expand_short_query(question) == question
    assert expand_short_query("What is insurance?") == "What is insurance?"


def test_unknown_short_word_unchanged():
    assert expand_short_query("gender") == "gender"
