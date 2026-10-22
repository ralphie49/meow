from openai import OpenAI
from dotenv import load_dotenv
import asyncio
import os
from config import API_KEY, BASE_URL, MODEL

load_dotenv()

client=OpenAI(
        api_key=API_KEY,
        base_url=BASE_URL,
        max_retries=6
        )

def stream_with_tools(history,tools=None):

    response = client.chat.completions.create(
        model=MODEL,
        messages=history,
        temperature=0.1,
        tools=tools,
        stream=True,
    )
    print("[stream_with_tools] got response object, starting to iterate chunks")

    finish_reason = None
    tool_call_accumulator = {}
    content_so_far = ""

    for chunk in response:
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

    yield {"__final__": True, "tool_calls": tool_call_accumulator, "finish_reason": finish_reason, "content": content_so_far}

def get_response(history,tools=None):
    response=client.chat.completions.create(
        model=MODEL,
        messages=history,
        temperature=0.1,
        tools=tools
    )
    return response.choices[0].message.content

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