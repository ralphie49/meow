import json


def check(ctx):
    calls = [c for c in ctx.result.tool_calls() if c["name"] == "mcp__prices__get_price"]
    assert calls, "the model never called the price tool"
    try:
        sku = json.loads(calls[0]["arguments"]).get("sku", "")
    except ValueError:
        sku = ""
    assert str(sku).strip().upper() == "B-200", f"it asked the price tool about {sku!r}, not B-200"
    assert "5.49" in ctx.result.final_text, "the answer does not give the price 5.49"
    assert not ctx.changed_files(), "files were changed, but nothing needed changing"
