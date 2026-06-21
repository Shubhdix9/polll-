# config.py — Room 76
"""
Configuration loader for Room 76.
Reads from .env file and exposes validated constants.
"""

import os
import logging
import shutil
from pathlib import Path
from dotenv import load_dotenv
from typing import Dict, Any, Optional

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ── Global config values (populated by setup_config) ──────────────────────────
CLIENT_ID: Optional[str] = None
CLIENT_SECRET: Optional[str] = None
REDIRECT_URI: str = "http://localhost:8000/oauth/callback"
LLAMA_HOST: str = "http://localhost:11434/v1"
FLASK_SECRET_KEY: Optional[str] = None
SECRET_TOKEN: Optional[str] = None
VERIFICATION_TOKEN: Optional[str] = None


def load_env_file(env_path: str = ".env") -> bool:
    """Load environment variables from a .env file."""
    if os.path.exists(env_path):
        load_dotenv(env_path, override=True)
        logger.info(f"Loaded environment from {env_path}")
        return True
    logger.warning(f".env file not found at {env_path}")
    return False


def create_env_from_example() -> bool:
    """Create .env from .env.example if .env doesn't exist."""
    env_path = Path(".env")
    example_path = Path(".env.example")

    if not env_path.exists() and example_path.exists():
        try:
            shutil.copy(example_path, env_path)
            logger.info("Created .env from .env.example")
            load_dotenv()
            return True
        except Exception as e:
            logger.error(f"Failed to create .env: {e}")
            return False
    return False


def validate_config() -> Dict[str, Any]:
    """
    Validate required configuration values.
    Returns dict with 'valid', 'missing', and 'warnings' keys.
    """
    required_vars = {
        "CLIENT_ID": "Zoom API Client ID",
        "CLIENT_SECRET": "Zoom API Client Secret",
    }
    optional_vars = {
        "REDIRECT_URI": "OAuth Redirect URI",
        "LLAMA_HOST": "Ollama LLaMA Host URL",
        "FLASK_SECRET_KEY": "Flask Session Secret Key",
    }

    missing = []
    warnings = []

    for var, description in required_vars.items():
        if not os.getenv(var):
            missing.append(f"{var} ({description})")

    for var, description in optional_vars.items():
        if not os.getenv(var):
            warnings.append(f"{var} ({description}) — will use default")

    return {
        "valid": len(missing) == 0,
        "missing": missing,
        "warnings": warnings,
    }


def setup_config() -> None:
    """
    Initialize global config values from environment.
    Call this once at app startup.
    """
    global CLIENT_ID, CLIENT_SECRET, REDIRECT_URI
    global LLAMA_HOST, FLASK_SECRET_KEY, SECRET_TOKEN, VERIFICATION_TOKEN

    # Try loading .env; if missing, try creating from example
    if not load_env_file(".env"):
        create_env_from_example()

    CLIENT_ID = os.getenv("CLIENT_ID", "")
    CLIENT_SECRET = os.getenv("CLIENT_SECRET", "")
    REDIRECT_URI = os.getenv("REDIRECT_URI", "http://localhost:8000/oauth/callback")
    LLAMA_HOST = os.getenv("LLAMA_HOST", "http://localhost:11434/v1")
    FLASK_SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "")
    SECRET_TOKEN = os.getenv("SECRET_TOKEN", "")
    VERIFICATION_TOKEN = os.getenv("VERIFICATION_TOKEN", "")

    result = validate_config()
    if result["valid"]:
        logger.info("✅ Configuration loaded successfully")
    else:
        logger.warning(f"⚠️  Missing config: {', '.join(result['missing'])}")

    for w in result.get("warnings", []):
        logger.debug(f"  • {w}")


# ── Auto-setup on import ───────────────────────────────────────────────────────
setup_config()
