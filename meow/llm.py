from openai import OpenAI
from meow.config import API_KEY, BASE_URL, MODEL
from rich.console import Console

console = Console()

client = OpenAI(
    api_key=API_KEY,
    base_url=BASE_URL
)

def chat(
    messages: list,
    model: str = MODEL,
    temperature: float = 0.1,
    stream: bool = True
) -> str:
    """
    Core LLM call.
    Streams response token by token like Claude.
    """
    
    try:
        if stream:
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                stream=True
            )
            
            full_response = ""
            for chunk in response:
                if chunk.choices[0].delta.content:
                    content = chunk.choices[0].delta.content
                    full_response += content
                    print(content, end="", flush=True)
            
            print()  # newline after streaming
            return full_response
        
        else:
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                stream=False
            )
            return response.choices[0].message.content
    
    except Exception as e:
        console.print(f"[red]LLM Error: {e}[/red]")
        raise