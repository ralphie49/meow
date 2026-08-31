import os
from os import path
import subprocess
from pathlib import Path
from rich.console import Console

console = Console()

class FileTools:
    
    def __init__(self, workspace: str = "."):
        self.workspace = Path(workspace).resolve()
    
    def read_file(self, filepath: str = None, path: str = None) -> str:
    # accept both parameter names
        filepath = filepath or path
        """Read any file"""
        try:
            full_path = self.workspace / filepath
            with open(full_path, 'r', encoding='utf-8') as f:
                content = f.read()
            console.print(f"[cyan]📖 Read: {filepath}[/cyan]")
            return content
        except Exception as e:
            return f"Error reading {filepath}: {e}"
    
    def write_file(self, filepath: str, content: str) -> str:
        """Write file — creates directories if needed"""
        try:
            full_path = self.workspace / filepath
            full_path.parent.mkdir(parents=True, exist_ok=True)
            with open(full_path, 'w', encoding='utf-8') as f:
                f.write(content)
            console.print(f"[green]✍️  Wrote: {filepath}[/green]")
            return f"Successfully wrote {filepath}"
        except Exception as e:
            return f"Error writing {filepath}: {e}"
    
    def list_directory(self, path: str = ".") -> str:
        """List all files"""
        try:
            full_path = self.workspace / path
            files = []
            for root, dirs, filenames in os.walk(full_path):
                # skip hidden and venv folders
                dirs[:] = [
                    d for d in dirs 
                    if not d.startswith('.')
                    and d != 'venv'
                    and d != 'node_modules'
                    and d != '__pycache__'
                ]
                for f in filenames:
                    rel_path = os.path.relpath(
                        os.path.join(root, f), 
                        self.workspace
                    )
                    files.append(rel_path)
            
            result = "\n".join(files)
            console.print(f"[cyan]📁 Listed {len(files)} files[/cyan]")
            return result
        except Exception as e:
            return f"Error listing directory: {e}"
    
    def run_command(self, command: str) -> str:
        """Run terminal command safely"""
        try:
            console.print(f"[yellow]⚙️  Running: {command}[/yellow]")
            
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=30,
                cwd=self.workspace
            )
            
            output = result.stdout
            if result.stderr:
                output += f"\nSTDERR: {result.stderr}"
            
            if result.returncode == 0:
                console.print(f"[green]✅ Command succeeded[/green]")
            else:
                console.print(f"[red]❌ Command failed (exit {result.returncode})[/red]")
            
            return output or "Command completed with no output"
            
        except subprocess.TimeoutExpired:
            return "Command timed out after 30 seconds"
        except Exception as e:
            return f"Error running command: {e}"
    
    def search_codebase(self, query: str) -> str:
        """Search for text across all files"""
        results = []
        
        for root, dirs, files in os.walk(self.workspace):
            dirs[:] = [
                d for d in dirs
                if not d.startswith('.')
                and d != 'venv'
                and d != 'node_modules'
            ]
            for filename in files:
                filepath = os.path.join(root, filename)
                try:
                    with open(filepath, 'r', 
                             encoding='utf-8',
                             errors='ignore') as f:
                        content = f.read()
                        if query.lower() in content.lower():
                            rel_path = os.path.relpath(
                                filepath, 
                                self.workspace
                            )
                            results.append(rel_path)
                except:
                    pass
        
        if results:
            console.print(f"[cyan]🔍 Found in {len(results)} files[/cyan]")
            return "\n".join(results)
        return "No results found"