from fastapi import FastAPI 
from pydantic import BaseModel 
from practice import get_response, stream_response
from fastapi.responses import StreamingResponse
app=FastAPI() 

SYSTEM_PROMPT="""You are Meow, an AI coding assistant. 
You help developers write, debug, and understand code.
Always use code blocks with language tags.
Be concise and direct."""

class ChatRequest(BaseModel): 
    message:str
    history:list=[]

@app.post("/api/chat") 

async def chat(request:ChatRequest): 
    messages = (
        [{"role": "system", "content": SYSTEM_PROMPT}]
        + request.history
        + [{"role": "user", "content": request.message}]
    )
    result=get_response(messages)

    return {"response":result,"history": messages + [{"role": "assistant", "content": result}]}

@app.post("/api/stream")

async def stream(request:ChatRequest):
    messages = (
        [{"role": "system", "content": SYSTEM_PROMPT}]
        + request.history
        + [{"role": "user", "content": request.message}]
    )
    return StreamingResponse(stream_response(messages),media_type="text/plain")

class CompleteRequest(BaseModel):
    prefix:str
    suffix:str
    language:str

@app.post("/api/complete")
async def complete(request:CompleteRequest):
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


if __name__=="__main__":
    import uvicorn
    uvicorn.run(app,host="0.0.0.0",port=8000)