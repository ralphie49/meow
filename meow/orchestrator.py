import json
import re
from rich.console import Console
from meow.llm import chat
from meow.tools.file_tools import FileTools

console = Console()

SYSTEM_PROMPT = """You are Meow, an AI coding agent running on Windows.

You have these tools available:
- list_directory — see project structure
- read_file — read any file
- write_file — create or edit files
- run_command — execute terminal commands
- search_codebase — search across files

STRICT RULES:
1. Read maximum 5 files then give your answer
2. Always respond with ONE of these two JSON formats:

To use a tool:
{"tool": "list_directory", "params": {"path": "."}, "reasoning": "why"}

To finish:
{"done": true, "summary": "your complete answer here"}

3. Never write anything outside JSON
4. After reading files — immediately write done JSON with your answer
5. Do not keep reading files forever"""

class Orchestrator:
    
    def __init__(self, workspace: str = ".", provider: str = None):
        self.workspace = workspace
        self.tools = FileTools(workspace)
        self.messages = []
        self.max_iterations = 15
        self.files_read = 0
        self.max_files = 5
    
    def run(self, task: str) -> str:
        """Main ReAct loop"""
        
        self.messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Task: {task}\n\nRemember: Read max 5 files then give done JSON with your answer."}
        ]
        
        self.files_read = 0
        iteration = 0
        
        while iteration < self.max_iterations:
            iteration += 1
            
            console.print(f"\n[dim]Iteration {iteration}[/dim]")
            
            # Force finish if too many files read
            if self.files_read >= self.max_files:
                self.messages.append({
                    "role": "user",
                    "content": "You have read enough files. NOW give your final answer using done JSON format: {\"done\": true, \"summary\": \"your answer\"}"
                })
            
            # Get LLM response
            response = chat(
                self.messages,
                stream=False
            )
            
            if not response:
                continue
            
            self.messages.append({
                "role": "assistant",
                "content": response
            })
            
            # Try to parse JSON
            parsed = self._parse_response(response)
            
            if not parsed:
                # No JSON found — check if it's a text answer
                if iteration > 3:
                    return response
                self.messages.append({
                    "role": "user",
                    "content": "Please respond ONLY with JSON. Either a tool call or done JSON."
                })
                continue
            
            # Check if done
            if parsed.get("done"):
                return parsed.get("summary", "Task completed")
            
            # Execute tool
            if parsed.get("tool"):
                result = self._execute_tool(parsed)
                
                self.messages.append({
                    "role": "user",
                    "content": f"Tool result:\n{result}\n\nContinue or give done JSON if you have enough info."
                })
        
        # Force final answer
        self.messages.append({
            "role": "user",
            "content": "Max iterations reached. Give your best answer now as done JSON."
        })
        
        final = chat(self.messages, stream=False)
        parsed = self._parse_response(final)
        
        if parsed and parsed.get("summary"):
            return parsed["summary"]
        
        return final or "Task completed"
    
    def _parse_response(self, response: str) -> dict:
        """Extract JSON from response — handles messy output"""
        
        if not response:
            return {}
        
        # Try direct parse first
        try:
            return json.loads(response.strip())
        except:
            pass
        
        # Find JSON object in text
        json_pattern = re.search(r'\{[^{}]*\}', response, re.DOTALL)
        if json_pattern:
            try:
                return json.loads(json_pattern.group())
            except:
                pass
        
        # Find largest JSON block
        matches = re.findall(r'\{.*?\}', response, re.DOTALL)
        for match in reversed(matches):
            try:
                return json.loads(match)
            except:
                pass
        
        return {}
    
    def _execute_tool(self, parsed: dict) -> str:
        """Execute the tool Meow requested"""
        
        tool = parsed.get("tool")
        params = parsed.get("params", {})
        reasoning = parsed.get("reasoning", "")
        
        if reasoning:
            console.print(f"[dim]💭 {reasoning}[/dim]")
        
        # Track files read
        if tool == "read_file":
            self.files_read += 1
        
        if tool == "read_file":
            return self.tools.read_file(**params)
        elif tool == "write_file":
            return self.tools.write_file(**params)
        elif tool == "list_directory":
            return self.tools.list_directory(**params)
        elif tool == "run_command":
            return self.tools.run_command(**params)
        elif tool == "search_codebase":
            return self.tools.search_codebase(**params)
        else:
            return f"Unknown tool: {tool}. Available: read_file, write_file, list_directory, run_command, search_codebase"