"""The fine-tuning data script, offline: conversion, leak removal, balancing and splitting."""

from __future__ import annotations

import json

import pytest

from finetune import prepare_data as pd


def _tool(name: str, props: dict | None = None, required: list | None = None) -> dict:
    return {
        "name": name,
        "description": "d",
        "parameters": {"type": "dict", "properties": props or {}, "required": required or []},
        "required": None,
    }


def _toolace(tools: list[dict], *turns: tuple[str, str]) -> dict:
    return {
        "system": f"Here is a list of functions:\n{json.dumps(tools)}. \nPut it in the format of [func1(a=b)]",
        "conversations": [{"from": who, "value": text} for who, text in turns],
    }


CITY = _tool("Get Weather", {"city": {"type": "string"}, "days": {"type": "int"}}, ["city"])


def test_calls_with_spaces_nesting_and_json_words():
    names = {"Get Weather": "Get_Weather", "x.y": "x_y"}
    calls = pd.parse_calls("""[Get Weather(city="a, (b)", on=true), x.y(v=[1, {"k": null}], from='it\\'s')]""", names)
    assert [c["function"] for c in calls] == [
        {"name": "Get_Weather", "arguments": {"city": "a, (b)", "on": True}},
        {"name": "x_y", "arguments": {"v": [1, {"k": None}], "from": "it's"}},
    ]


def test_longest_matching_name_wins():
    calls = pd.parse_calls("[Get(v)(a=1)]", {"Get": "Get", "Get(v)": "Get_v"})
    assert calls[0]["function"]["name"] == "Get_v"


@pytest.mark.parametrize(
    "text",
    ["[]", "[Other(a=1)]", "[Get Weather(city=)]", "[Get Weather(city=open('x'))]", "[Get Weather(city={1, 2})]",
     "[Get Weather(city=\"a)]", "[Get Weather(city=1, city=2)]", "[Get Weather:<city-a>]", "[Get Weather(\"a\")]"],
)  # fmt: skip
def test_bad_calls_are_skipped(text):
    with pytest.raises(pd.Skip):
        pd.parse_calls(text, {"Get Weather": "Get_Weather"})


def test_schema_types_and_required_are_normalised():
    tool = pd.clean_tool(
        {"name": "f", "parameters": {"type": "dict", "properties": {
            "a": {"type": "str, optional", "default": "x"}, "b": {"type": "List[int]"}, "c": {"type": "Callable[[float], float]"},
        }}, "required": ["a", "ghost"]}
    )  # fmt: skip
    params = tool["function"]["parameters"]
    assert params["properties"] == {"a": {"default": "x", "type": "string"}, "b": {"type": "array"}, "c": {}}
    assert params["required"] == ["a"]


def test_property_called_type_survives():
    schema = pd.clean_schema({"type": "dict", "properties": {"type": {"type": "string"}, "items": {"type": "int"}}})
    assert schema["properties"] == {"type": {"type": "string"}, "items": {"type": "integer"}}


def test_multi_turn_gives_one_row_per_reply_in_one_group():
    rows = pd.convert_toolace(
        _toolace(
            [CITY],
            ("user", "Weather in Pune?"),
            ("assistant", '[Get Weather(city="Pune")]'),
            ("tool", '[{"name": "Get Weather", "results": {"c": 30}}]'),
            ("assistant", "It is 30 C."),
        )
    )
    assert [r["kind"] for r in rows] == ["call", "no_call"]
    assert {r["group"] for r in rows} == {"weather in pune"}
    assert rows[1]["messages"][2] == {"role": "tool", "content": '{"c": 30}'}
    assert len(rows[0]["messages"]) == 2  # later turns don't leak into the earlier row


@pytest.mark.parametrize(
    ("reply", "reason"),
    [("[Get Weather(days=1)]", "required"), ('[Get Weather(city="a", zip=1)]', "not in the tool's schema"),
     ('Sure: Get Weather(city="a")', "mixed")],
)  # fmt: skip
def test_unfaithful_rows_are_dropped(reply, reason):
    with pytest.raises(pd.Skip, match=reason):
        pd.convert_toolace(_toolace([CITY], ("user", "hi"), ("assistant", reply)))


def test_name_clash_after_cleaning_is_dropped():
    with pytest.raises(pd.Skip, match="share a name"):
        pd.clean_tools([_tool("a b"), _tool("a_b")])


def test_leak_filter():
    leaks = pd.LeakFilter(["geo.lookup"], ["What is the weather like in Paris over the next five days?"])

    def row(tool, question):
        return {"tools": [pd.clean_tool(_tool(tool))], "messages": [{"role": "user", "content": question}]}

    assert "tool name" in leaks.reason(row("Geo Lookup", "hi"))
    assert "is in" in leaks.reason(row("f", "what is the weather like in paris, over the next FIVE days"))
    assert "close" in leaks.reason(row("f", "What is the weather like in Rome over the next five days?"))
    assert leaks.reason(row("f", "Book a table for two in Paris tonight")) is None


def test_bfcl_files_nested_flat_and_function_docs(tmp_path):
    message = {"role": "user", "content": "q1"}
    lines = [
        {"question": [[message, {"role": "system", "content": "s"}]], "function": [{"name": "a"}]},
        {"question": [{"role": "user", "content": "q2"}]},
        {"name": "doc_fn", "description": ""},
    ]
    path = tmp_path / "t.json"
    path.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
    assert pd.read_bfcl([path]) == ({"a", "doc_fn"}, ["q1", "q2"])


def _rows(source: str, kind: str, count: int) -> list[dict]:
    return [{"id": f"{source}-{kind}-{i}", "group": f"g{i}", "source": source, "kind": kind} for i in range(count)]


def test_balance_keeps_calls_and_caps_refusals():
    rows = _rows("toolace", "call", 300) + _rows("toolace", "no_call", 20) + _rows("when2call", "no_call", 500)
    kept = pd.balance(rows, 0.25, seed=1)
    counts = {k: sum(r["kind"] == k for r in kept) for k in ("call", "no_call")}
    assert counts == {"call": 300, "no_call": 100}
    assert sum(r["source"] == "toolace" and r["kind"] == "no_call" for r in kept) == 20


def test_split_is_stable_and_keeps_groups_together():
    rows = _rows("toolace", "call", 400) + _rows("toolace", "no_call", 400)
    train, val = pd.split(rows, 0.1, seed=3)
    assert len(train) + len(val) == 800 and 40 < len(val) < 130
    assert not {r["group"] for r in train} & {r["group"] for r in val}
    assert pd.split(rows[::-1], 0.1, seed=3) == (train, val)


def test_when2call_keeps_refusals_and_drops_clarifying_questions():
    def row(reply):
        messages = [{"role": "user", "content": "Where is it playing?"}, {"role": "assistant", "content": reply}]
        return {"tools": [json.dumps(_tool("search"))], "messages": messages}

    assert pd.convert_when2call(row("I can't look that up."))[0]["kind"] == "no_call"
    with pytest.raises(pd.Skip, match="clarifying"):
        pd.convert_when2call(row("Which city are you in?"))
