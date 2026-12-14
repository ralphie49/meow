import os
from dotenv import load_dotenv
from pathlib import Path
load_dotenv()
_root = os.getenv("MEOW_WORKSPACE_ROOT")
WORKSPACE_ROOT = Path(_root).resolve() if _root else None
WORKSPACE_HOST_PATH = os.getenv("MEOW_WORKSPACE_HOST_PATH")


def positive_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive integer") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be a positive integer")
    return value


def optional_nonnegative_float(name: str):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a non-negative number") from exc
    if value < 0:
        raise RuntimeError(f"{name} must be a non-negative number")
    return value


def optional_nonnegative_int(name: str):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a non-negative integer") from exc
    if value < 0:
        raise RuntimeError(f"{name} must be a non-negative integer")
    return value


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
PROVIDER = os.getenv("PROVIDER", "nvidia").strip().lower()
if PROVIDER not in PROVIDERS:
    supported = ", ".join(sorted(PROVIDERS))
    raise RuntimeError(
        f"Unsupported PROVIDER '{PROVIDER}'. Supported providers: {supported}"
    )
MODEL = os.getenv("MODEL", PROVIDERS[PROVIDER]["default_model"]).strip()
API_KEY = PROVIDERS[PROVIDER]["api_key"]
BASE_URL = PROVIDERS[PROVIDER]["base_url"]


SANDBOX_MEMORY = os.getenv("MEOW_SANDBOX_MEMORY", "2g")
SANDBOX_CPUS = os.getenv("MEOW_SANDBOX_CPUS", "2")
SANDBOX_PIDS = os.getenv("MEOW_SANDBOX_PIDS", "512")
SANDBOX_NETWORK = os.getenv("MEOW_SANDBOX_NETWORK", "installs")
# Estimated tokens (about 4 characters each) the conversation may reach before old tool output is shortened
CONTEXT_TOKENS = positive_int("MEOW_CONTEXT_TOKENS", 32000)
INPUT_COST_PER_MILLION = optional_nonnegative_float("MEOW_INPUT_COST_PER_MILLION")
OUTPUT_COST_PER_MILLION = optional_nonnegative_float("MEOW_OUTPUT_COST_PER_MILLION")
SESSION_TOKEN_BUDGET = optional_nonnegative_int("MEOW_SESSION_TOKEN_BUDGET")
MAX_COMPLETION_TOKENS = positive_int("MEOW_MAX_COMPLETION_TOKENS", 8192)
