import click
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

console = Console()

MEOW_ART = """
    /\\_/\\  
   ( o.o ) 
    > ^ <  
"""

@click.group()
def cli():
    """🐱 Meow — AI coding agent that learns from failures"""
    pass

@cli.command()
@click.argument('task')
@click.option('--provider', default=None, 
              help='LLM provider (nvidia/openai)')
def run(task, provider):
    """Run Meow on a task in current directory"""
    
    console.print(Panel(
        MEOW_ART + f"\nWorking on: [bold cyan]{task}[/bold cyan]",
        title="🐱 Meow",
        style="cyan"
    ))
    
    from meow.orchestrator import Orchestrator
    
    orchestrator = Orchestrator(
        workspace=".",
        provider=provider
    )
    
    result = orchestrator.run(task)
    
    console.print(Panel(
        result,
        title="✅ Meow is done",
        style="green"
    ))

@cli.command()
def skills():
    """List all Meow skills"""
    skills_list = [
        ("/debug",    "Diagnose and fix bugs systematically"),
        ("/test",     "Generate comprehensive test suites"),
        ("/review",   "Code review and security audit"),
        ("/explain",  "Deep code explanation"),
        ("/refactor", "Refactoring suggestions"),
        ("/doc",      "Generate documentation"),
    ]
    
    console.print("\n[bold cyan]🐱 Meow Skills:[/bold cyan]\n")
    for skill, description in skills_list:
        console.print(f"  [cyan]{skill:<12}[/cyan] {description}")
    console.print()

@cli.command()
def stats():
    """Show Meow performance stats"""
    try:
        from meow.memory.vector_memory import VectorMemory
        memory = VectorMemory()
        stats = memory.get_stats()
        
        console.print(Panel(
            f"""
[cyan]Tasks completed:[/cyan]   {stats.get('total_tasks', 0)}
[cyan]Success rate:[/cyan]      {stats.get('success_rate', 0):.0%}
[cyan]Failures learned:[/cyan]  {stats.get('failures_learned', 0)}
[cyan]Patterns stored:[/cyan]   {stats.get('patterns', 0)}
            """,
            title="🐱 Meow Stats",
            style="cyan"
        ))
    except Exception as e:
        console.print("[yellow]No stats yet — run some tasks first![/yellow]")

@cli.command()
@click.option('--provider', required=True,
              type=click.Choice(['nvidia', 'openai']),
              help='LLM provider to use')
def config(provider):
    """Configure Meow settings"""
    import os
    
    # Update .env file
    env_path = os.path.join(os.getcwd(), '.env')
    
    with open(env_path, 'a') as f:
        f.write(f"\nPROVIDER={provider}\n")
    
    console.print(f"[green]✅ Provider set to {provider}[/green]")

if __name__ == '__main__':
    cli()