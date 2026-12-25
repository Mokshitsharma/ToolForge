from finetune import acebench


def test_question_text_becomes_turns():
    text = "user: I want dinner ideas.\nsystem: Which cuisine?\nuser: Asian, please.\n"
    assert [(t["role"], t["content"]) for t in acebench.turns(text)] == [
        ("user", "I want dinner ideas."), ("assistant", "Which cuisine?"), ("user", "Asian, please."),
    ]  # fmt: skip
    assert acebench.turns("plain question") == [{"role": "user", "content": "plain question"}]


def test_replies_are_scored():
    one = '<tool_call>\n{"name": "f", "arguments": {"a": 1}}\n</tool_call>'
    assert acebench.calls("<think>x</think>" + one) == [{"f": {"a": 1}}]
    assert acebench.calls("Which city?") == []
    assert acebench.calls("<tool_call>{oops</tool_call>") is None
    refuse = {"category": "special_irrelevant"}
    assert acebench.correct(refuse, [], None) and not acebench.correct(refuse, [{"f": {}}], None)
    asked = {"category": "normal_atom_bool", "answer": {"f": {"a": 1}}, "tools": [], "question": ""}
    assert not acebench.correct(asked, [], None)
    assert acebench.correct(asked, [{"f": {"a": 1}}], lambda tools, made, want, *_: {"valid": made == [want]})
