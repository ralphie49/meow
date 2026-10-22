from fastapi import FastAPI, HTTPException 
from pydantic import BaseModel 
from llm_client import get_response, stream_response
from fastapi.responses import StreamingResponse
from orchestrator import Orchestrator
app=FastAPI() 
import json
import os
import uuid
from pathlib import Path
import config
import time
import threading
from starlette.middleware.trustedhost import TrustedHostMiddleware

ALLOWED_HOSTS = ["127.0.0.1", "localhost"] + [
    h.strip() for h in os.environ.get("MEOW_ALLOWED_HOSTS", "").split(",") if h.strip()
]
# A web page can make the browser send requests to 127.0.0.1 under its own hostname (DNS rebinding).
# Refusing any other Host header stops that: the extension always talks to 127.0.0.1.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


def clean_history(history: list) -> list:
    """The client may only send plain user/assistant text. A 'system' message, a fake tool result or
    fake tool_calls could change what the server believes happened, so anything else is refused."""
    cleaned = []
    for item in history:
        if (not isinstance(item, dict) or item.get("role") not in ("user", "assistant")
                or not isinstance(item.get("content"), str) or set(item) - {"role", "content"}):
            raise HTTPException(status_code=400,
                                detail="history may only contain {role: user|assistant, content: text} messages")
        cleaned.append({"role": item["role"], "content": item["content"]})
    return cleaned

def resolve_workspace(requested: str) -> Path:
    candidate = Path(requested).resolve()
    if not candidate.is_dir():
        raise HTTPException(status_code=400, detail="Workspace is not a directory")
    if candidate == Path.home() or candidate == Path(candidate.anchor):
        raise HTTPException(status_code=400, detail="Refusing home folder or drive root as workspace")
    root = config.WORKSPACE_ROOT
    if root is not None and candidate != root and root not in candidate.parents:
        raise HTTPException(status_code=400, detail=f"Workspace outside allowed root ({root})")
    return candidate

SYSTEM_PROMPT="""You are Meow, an AI coding assistant. 
You help developers write, debug, and understand code.
Always use code blocks with language tags.
Be concise and direct."""

CONFIRMATION_TTL_SECONDS = 600
pending_confirmations = {}
_pending_lock = threading.Lock()


def _purge_expired():
    now = time.monotonic()
    with _pending_lock:
        expired = [cid for cid, p in pending_confirmations.items()
                   if now - p["created"] > CONFIRMATION_TTL_SECONDS]
        for cid in expired:
            del pending_confirmations[cid]

def ndjson(event: dict) -> str:
    return json.dumps(event) + "\n"

def stream_with_confirmation_marker(generator, workspace):
    try:
        for piece in generator:
            if isinstance(piece, str):
                yield ndjson({"type": "token", "text": piece})
            else:
                _purge_expired()
                confirmation_id = str(uuid.uuid4())
                with _pending_lock:
                    pending_confirmations[confirmation_id] = {
                        "mess": piece["mess"],
                        "command": piece["command"],
                        "kind": piece.get("kind", "run_command"),
                        "tool_call_id": piece["tool_call_id"],
                        "it": piece["it"],
                        "base": piece.get("base"),
                        "workspace": workspace,
                        "created": time.monotonic(),
                    }
                event = {
                    "type": "confirmation",
                    "confirmation_id": confirmation_id,
                    "kind": piece.get("kind", "run_command"),
                    "command": piece["command"],
                }
                if piece.get("diff") is not None:
                    event["diff"] = piece["diff"]
                if piece.get("warning"):
                    event["warning"] = piece["warning"]
                yield ndjson(event)
    except Exception as e:
        yield ndjson({"type": "error", "message": str(e)})


class ChatRequest(BaseModel): 
    message:str
    history:list=[]

@app.post("/api/chat") 

def chat(request:ChatRequest): 
    messages = (
        [{"role": "system", "content": SYSTEM_PROMPT}]
        + clean_history(request.history)
        + [{"role": "user", "content": request.message}]
    )
    result=get_response(messages)

    return {"response":result,"history": messages + [{"role": "assistant", "content": result}]}

class AgentRequest(BaseModel):
    task:str
    workspace:str
    history:list=[]

@app.post("/api/agent")

async def agent(request: AgentRequest):
    workspace = resolve_workspace(request.workspace)
    history = clean_history(request.history)
    orch = Orchestrator(workspace=workspace)
    return StreamingResponse(
        stream_with_confirmation_marker(orch.run(request.task, history), str(workspace)),
        media_type="application/x-ndjson")


@app.post("/api/stream")

async def stream(request:ChatRequest):
    messages = (
        [{"role": "system", "content": SYSTEM_PROMPT}]
        + clean_history(request.history)
        + [{"role": "user", "content": request.message}]
    )
    return StreamingResponse(stream_response(messages),media_type="text/plain")

class CompleteRequest(BaseModel):
    prefix:str
    suffix:str
    language:str

@app.post("/api/complete")

def complete(request:CompleteRequest):
    prompt = f"""You are a code completion engine. 
    Look at the code before and after [FILL] and generate ONLY what belongs at [FILL].
    Return raw code only. No explanation. No markdown. No backticks. No commentary.
    Language: {request.language}
    Code:
    {request.prefix}[FILL]{request.suffix}
    Complete [FILL] with raw code only:"""
    message=[]
    message.append({"role":"user","content":prompt})
    result=get_response(message)
    return {"completion": result}

class ApproveRequest(BaseModel):
    confirmation_id: str
    approved: bool

@app.post("/api/approve")

async def approve(request: ApproveRequest):
    _purge_expired()
    with _pending_lock:
        pending = pending_confirmations.pop(request.confirmation_id, None)
    if not pending:
        raise HTTPException(status_code=404, detail="No such pending confirmation, it may have expired.")
    orch = Orchestrator(workspace=pending["workspace"])
    return StreamingResponse(
        stream_with_confirmation_marker(
            orch.continue_run(pending["mess"], request.approved, pending["command"], pending["tool_call_id"], it=pending["it"], kind=pending["kind"], base=pending.get("base")),
            pending["workspace"]
        ),
        media_type="application/x-ndjson"
    )

if __name__=="__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)