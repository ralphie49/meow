import os
from dotenv import load_dotenv

load_dotenv()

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