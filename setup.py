from setuptools import setup, find_packages

setup(
    name="meow-agent",
    version="0.1.0",
    author="Vaishnavi",
    description="AI coding agent that learns from failures",
    packages=find_packages(),
    install_requires=[
        "openai>=1.0.0",
        "click>=8.0.0",
        "rich>=13.0.0",
        "chromadb>=0.4.0",
        "python-dotenv>=1.0.0",
    ],
    entry_points={
        "console_scripts": [
            "meow=meow.main:cli",
        ],
    },
    python_requires=">=3.10",
)