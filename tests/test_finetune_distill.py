import json

from finetune import distill


def call(name, **arguments):
    return "<tool_call>\n" + json.dumps({"name": name, "arguments": arguments}) + "\n</tool_call>"


def test_answers_compare_by_meaning():
    a = distill.answer("<think>\nhm <tool_call>\n</think>\n\n" + call("f", city="New  York", n=3) + call("g"))
    assert a == distill.answer(call("g") + call("f", n=3.0, city="new york"))
    assert a != distill.answer(call("f", city="New York", n=4) + call("g"))
    assert distill.answer("No tool fits.") == "none"
    assert distill.answer("<think>\nstill going") is None
    assert distill.answer("<tool_call>\n{broken\n</tool_call>") is None


def test_agreement_needs_three_votes():
    yes, no = call("f", a=1), "No tool fits."
    assert distill.agreed({"thinking": [yes, yes, yes, no]}) == distill.answer(yes)
    assert distill.agreed({"thinking": [yes, yes, no, no]}) is None


def row(i, tool):
    tools = [{"type": "function", "function": {"name": tool, "description": "", "parameters": {}}}]
    calls = [{"type": "function", "function": {"name": tool, "arguments": {"x": i}}}]
    messages = [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": "", "tool_calls": calls}]
    return {"id": f"r{i}", "source": "toolace", "kind": "call", "tools": json.dumps(tools), "messages": json.dumps(messages)}


def test_prompts_hide_the_answer_and_swapped_tools_expect_no_call():
    rows = [row(i, f"tool{i}") for i in range(20)]
    prompts = distill.build_prompts(rows[:15], rows[15:], swaps=12, seed=1)
    assert all(m["role"] == "user" for p in prompts for m in json.loads(p["messages"]))
    swapped = [p for p in prompts if p["kind"] == "swapped"]
    assert swapped and all(p["expected"] == "none" for p in swapped)
    for p in swapped:
        assert p["id"].split("/")[0][1:] != json.loads(p["tools"])[0]["function"]["name"][4:]
    assert [p["split"] for p in prompts] == sorted((p["split"] for p in prompts), reverse=True)
    first = next(p for p in prompts if p["kind"] == "call")
    i = int(first["id"].split("/")[0][1:])
    assert first["expected"] == distill.answer(call(f"tool{i}", x=i))


class NoLeaks:
    def reason(self, row):
        return None


def test_build_drops_thinking_and_keeps_only_agreed_answers():
    prompts = distill.build_prompts([row(i, f"tool{i}") for i in range(4)], [], swaps=0, seed=1)
    good = "<think>\nlet me see\n</think>\n\n"
    records = [
        {"id": "r0/call", "thinking": [good + call("tool0", x=0)] * 3 + ["no"]},
        {"id": "r1/call", "thinking": [good + call("tool1", x=9)] * 4},
        {"id": "r2/call", "thinking": [good + "No tool fits."] * 4},
        {"id": "r3/call", "thinking": [good + call("tool3", x=3)] * 2 + ["no"] * 2},
    ]
    loose, _ = distill.build(records, prompts, False, NoLeaks())
    strict, _ = distill.build(records, prompts, True, NoLeaks())
    assert {r["id"] for r in loose["train"]} == {"r0/call", "r1/call"}
    assert [r["id"] for r in strict["train"]] == ["r0/call"]
    reply = json.loads(strict["train"][0]["messages"])[-1]
    assert reply["content"] == "" and reply["tool_calls"][0]["function"] == {"name": "tool0", "arguments": {"x": 0}}
