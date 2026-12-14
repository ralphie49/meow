from setuptools import setup

setup(
    name="meow-agent",
    version="0.2.0",
    author="Vaishnavi",
    description="AI coding agent that learns from failures",
    packages=[],
    package_dir={"": "meow"},
    py_modules=[
        "audit", "chunks", "code_search", "command_tools", "config", "context",
        "dependencies", "docs_only", "embeddings", "file_tools", "git_tools", "guardrails",
        "languages", "llm_client", "main", "mcp_client", "orchestrator", "policy",
        "sandbox", "scope", "toolchains", "session_store", "checkpoints",
    ],
    install_requires=[
        "openai>=1.0.0",
        "click>=8.0.0",
        "rich>=13.0.0",
        "python-dotenv>=1.0.0",
        "fastapi>=0.115.0",
        "pydantic>=2.0.0",
        "uvicorn[standard]>=0.30.0",
        "httpx>=0.27.0",
    ],
    entry_points={
        "console_scripts": ["meow=main:cli"],
    },
    python_requires=">=3.10",
)