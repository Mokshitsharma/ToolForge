from finetune import near_miss


def tool(name, required=(), **properties):
    return {"type": "function", "function": {"name": name, "description": "", "parameters": {
        "type": "object", "properties": properties, "required": list(required)}}}  # fmt: skip


CITY = {"type": "string", "description": "The city"}
UNITS = {"type": "string", "description": "Units to report"}


def test_only_questions_about_a_required_detail_are_kept():
    tools = [tool("weather", ["city"], city=CITY, units=UNITS)]
    assert near_miss.asks_for_required(tools, "Which city do you mean?")
    assert not near_miss.asks_for_required(tools, "Which units do you want?")
    assert not near_miss.asks_for_required(tools, "Which city, and in which units?")
    assert not near_miss.asks_for_required(tools, "Could you say more?")
    with_default = [tool("weather", ["city"], city={"type": "string", "description": "The city. Default: Paris"})]
    assert not near_miss.asks_for_required(with_default, "Which city do you mean?")


def call_row(question, **arguments):
    call = {"type": "function", "function": {"name": "weather", "arguments": arguments}}
    messages = [{"role": "user", "content": question}, {"role": "assistant", "content": "", "tool_calls": [call]}]
    return {"source": "toolace", "group": question, "kind": "call", "tools": [tool("weather", ["city"], city=CITY, units=UNITS)], "messages": messages}


def test_flip_requires_an_argument_the_user_never_gave():
    row = call_row("Weather in Pune?", city="Pune")
    changed = near_miss.flip(row)
    assert changed["tools"][0]["function"]["parameters"]["required"] == ["city", "units"]
    assert "units" in changed["messages"][-1]["content"] and "tool_calls" not in changed["messages"][-1]
    assert row["tools"][0]["function"]["parameters"]["required"] == ["city"]  # the original is untouched
    assert near_miss.flip(call_row("Weather in Pune, any units?", city="Pune")) is None
    assert near_miss.flip(call_row("Weather in Pune?", city="Pune", units="C")) is None


def test_build_replaces_the_old_refusals():
    old = [{"id": f"t{i}/{k}", "source": "distilled", "kind": "call" if k == "call" else "no_call", "tools": "[]", "messages": "[]"}
           for i in range(5) for k in ("call", "swapped", "no_call")]  # fmt: skip
    new = {k: {"train": [{"id": f"{k}{i}", "source": "x", "kind": "no_call", "tools": [], "messages": []} for i in range(4)]}
           for k in ("ask", "refuse", "flip")}  # fmt: skip
    ids = [r["id"] for r in near_miss.build(new, old, {"ask": 9, "refuse": 2, "flip": 0, "swapped": 3})]
    assert len(ids) == 5 + 3 + 4 + 2 and not any(i.endswith("/no_call") for i in ids)


def test_right_judges_calls_by_name_and_the_rest_by_not_calling():
    call = '<tool_call>\n{"name": "weather", "arguments": {"city": "Pune"}}\n</tool_call>'
    assert near_miss.right({"kind": "tool_call", "expected": "weather"}, call)
    assert not near_miss.right({"kind": "tool_call", "expected": "news"}, call)
    assert not near_miss.right({"kind": "tool_call", "expected": "news"}, "I can't do that.")
    assert not near_miss.right({"kind": "request_for_info", "expected": "none"}, call)
    assert near_miss.right({"kind": "ask", "expected": "none"}, "Which city?")
    assert not near_miss.right({"kind": "ask", "expected": "none"}, "<tool_call>\n{broken\n</tool_call>")
