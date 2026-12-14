from openai import OpenAI
from dotenv import load_dotenv
import asyncio
import os
import hashlib
import json
import time
from threading import RLock
from contextvars import ContextVar
from config import API_KEY, BASE_URL, MODEL

load_dotenv()

MODEL_TIMEOUT_SECONDS = float(os.getenv("MEOW_MODEL_TIMEOUT_SECONDS", "60"))
if MODEL_TIMEOUT_SECONDS <= 0:
    raise RuntimeError("MEOW_MODEL_TIMEOUT_SECONDS must be positive")

client = OpenAI(
    api_key=API_KEY or "not-configured",
    base_url=BASE_URL,
    timeout=MODEL_TIMEOUT_SECONDS,
    max_retries=6,
)

_usage_lock = RLock()
usage_totals = {
    "calls": 0,
    "input_tokens": 0,
    "output_tokens": 0,
    "duration_ms": 0,
    "estimated_calls": 0,
}
_response_cache = {}
RESPONSE_CACHE_SIZE = int(os.getenv("MEOW_RESPONSE_CACHE_SIZE", "64"))
RESPONSE_CACHE_TTL_SECONDS = float(os.getenv("MEOW_RESPONSE_CACHE_TTL_SECONDS", "30"))
usage_callback = None
request_budget_callback = None
request_budget_release_callback = None
active_session_id = ContextVar("meow_active_session_id", default=None)
eval_deadline = ContextVar("meow_llm_eval_deadline", default=None)
if RESPONSE_CACHE_SIZE < 0 or RESPONSE_CACHE_TTL_SECONDS < 0:
    raise RuntimeError("Response cache size and TTL must not be negative")


def get_usage():
    with _usage_lock:
        return dict(usage_totals)


def _record_usage(usage=None, started=None, input_estimate=0, output_estimate=0):
    duration = int((time.monotonic() - started) * 1000) if started is not None else 0
    estimated = usage is None
    input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else input_estimate
    output_tokens = int(getattr(usage, "completion_tokens", 0) or 0) if usage else output_estimate
    with _usage_lock:
        usage_totals["calls"] += 1
        usage_totals["input_tokens"] += input_tokens
        usage_totals["output_tokens"] += output_tokens
        usage_totals["duration_ms"] += duration
        usage_totals["estimated_calls"] += int(estimated)
        callback = usage_callback
    if callback:
        callback(input_tokens, output_tokens, duration, estimated)


def _cache_key(history, tools):
    payload = json.dumps({"history": history, "tools": tools}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class UsageBudgetExceeded(Exception):
    pass


def _request_options(history):
    options = {}
    if request_budget_callback:
        max_tokens = request_budget_callback(active_session_id.get(), history)
        if max_tokens is not None:
            options["max_tokens"] = max_tokens
    return options


def stream_with_tools(history,tools=None):
    started = time.monotonic()
    deadline = eval_deadline.get()
    options = {}
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("eval deadline exceeded before model request")
        options["timeout"] = remaining
    options.update(_request_options(history))
    session_id = active_session_id.get()
    reserved = "max_tokens" in options
    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=history,
            temperature=0.1,
            tools=tools,
            stream=True,
            **options,
        )
        print("[stream_with_tools] got response object, starting to iterate chunks")

        finish_reason = None
        tool_call_accumulator = {}
        content_so_far = ""
        usage = None

        for chunk in response:
            usage = getattr(chunk, "usage", None) or usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta

            if delta.content:
                content_so_far += delta.content
                yield delta.content

            if delta.tool_calls:
                for tc in delta.tool_calls:
                    index = tc.index
                    if index not in tool_call_accumulator:
                        tool_call_accumulator[index] = {"id": tc.id, "name": tc.function.name, "arguments": ""}
                    if tc.function.arguments:
                        tool_call_accumulator[index]["arguments"] += tc.function.arguments

            if chunk.choices[0].finish_reason:
                finish_reason = chunk.choices[0].finish_reason
        input_estimate = max(1, len(json.dumps(history, default=str)) // 4)
        output_estimate = max(
            1,
            (len(content_so_far) + sum(len(tc["arguments"]) for tc in tool_call_accumulator.values())) // 4,
        )
        _record_usage(usage or getattr(response, "usage", None), started, input_estimate, output_estimate)
    finally:
        if reserved and request_budget_release_callback:
            request_budget_release_callback(session_id)
    yield {"__final__": True, "tool_calls": tool_call_accumulator, "finish_reason": finish_reason, "content": content_so_far}

def get_response(history,tools=None,cache=False):
    started = time.monotonic()
    key = _cache_key({"model": MODEL, "base_url": BASE_URL, "history": history}, tools)
    if cache and RESPONSE_CACHE_SIZE and RESPONSE_CACHE_TTL_SECONDS:
        now = time.monotonic()
        with _usage_lock:
            cached = _response_cache.get(key)
            if cached and cached[0] > now:
                return cached[1]
            _response_cache.pop(key, None)
    options = _request_options(history)
    session_id = active_session_id.get()
    reserved = "max_tokens" in options
    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=history,
            temperature=0.1,
            tools=tools,
            **options,
        )
        text = response.choices[0].message.content
        input_estimate = max(1, len(json.dumps(history, default=str)) // 4)
        output_estimate = max(1, len(text or "") // 4)
        _record_usage(getattr(response, "usage", None), started, input_estimate, output_estimate)
    finally:
        if reserved and request_budget_release_callback:
            request_budget_release_callback(session_id)
    if cache and RESPONSE_CACHE_SIZE and RESPONSE_CACHE_TTL_SECONDS and text is not None:
        with _usage_lock:
            expired = [cache_key for cache_key, entry in _response_cache.items() if entry[0] <= time.monotonic()]
            for cache_key in expired:
                del _response_cache[cache_key]
            while len(_response_cache) >= RESPONSE_CACHE_SIZE:
                del _response_cache[next(iter(_response_cache))]
            _response_cache[key] = (time.monotonic() + RESPONSE_CACHE_TTL_SECONDS, text)
    return text

def stream_response(history,tools=None):
    response=client.chat.completions.create(
            model=MODEL,
            messages=history,
            temperature=0.1,
            stream=True,
            tools=tools
        )
    for chunk in response:
        if not chunk.choices:
            continue
        token = chunk.choices[0].delta.content
        if token:
            yield token