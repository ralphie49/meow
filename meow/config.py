import os
from dotenv import load_dotenv
from pathlib import Path
load_dotenv()
_root = os.getenv("MEOW_WORKSPACE_ROOT")
WORKSPACE_ROOT = Path(_root).resolve() if _root else None
PROVIDERS = {
    "nvidia": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "default_model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "api_key": os.getenv("NVIDIA_API_KEY")
    },

    "openai": {
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4",
        "api_key": os.getenv("OPENAI_API_KEY")
    }
}

# Active provider
PROVIDER = os.getenv("PROVIDER", "nvidia")
MODEL = os.getenv("MODEL", PROVIDERS[PROVIDER]["default_model"])
API_KEY = PROVIDERS[PROVIDER]["api_key"]
BASE_URL = PROVIDERS[PROVIDER]["base_url"]

if not API_KEY:
    print(f"No API key found for provider {PROVIDER}")


SANDBOX_MEMORY = os.getenv("MEOW_SANDBOX_MEMORY", "2g")
SANDBOX_CPUS = os.getenv("MEOW_SANDBOX_CPUS", "2")
SANDBOX_PIDS = os.getenv("MEOW_SANDBOX_PIDS", "512")
SANDBOX_NETWORK = os.getenv("MEOW_SANDBOX_NETWORK", "installs")
# Estimated tokens (about 4 characters each) the conversation may reach before old tool output is shortened
CONTEXT_TOKENS = int(os.getenv("MEOW_CONTEXT_TOKENS", "32000"))
