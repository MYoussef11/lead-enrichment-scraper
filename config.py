import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# --- Directories ---
# Base directory of the project
BASE_DIR = Path(__file__).resolve().parent

# Directory for storing outputs (scraped data, logs, etc.)
OUTPUT_DIR = BASE_DIR / "out"
OUTPUT_DIR.mkdir(exist_ok=True)

# Path to the client's lead file
LEAD_FILE_PATH = BASE_DIR / "data" / "client_leads.example.xlsx"

# --- Whova Scraper Configuration ---
# The target URL for the Whova event attendee page
WHOVA_EVENT_URL = "https://whova.com"

# Paths for storing authenticated browser sessions
LINKEDIN_STORAGE_STATE = OUTPUT_DIR / "linkedin_state.json"
WHOVA_STORAGE_STATE = OUTPUT_DIR / "whova_state.json"

# --- Credentials & API Keys ---
# Loaded securely from .env file
# LinkedIn credentials
LINKEDIN_EMAIL = os.getenv("LINKEDIN_EMAIL")
LINKEDIN_PASSWORD = os.getenv("LINKEDIN_PASSWORD")

# OpenAI API key for embeddings and other AI functionalities
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")

# ProtonMail credentials for email scraping
PROTONMAIL_USER = os.getenv("PROTONMAIL_USER")
PROTONMAIL_PASSWORD = os.getenv("PROTONMAIL_PASSWORD")
PROTONMAIL_BRIDGE_HOST = os.getenv("PROTONMAIL_BRIDGE_HOST", "127.0.0.1") # Default to localhost
PROTONMAIL_BRIDGE_PORT = int(os.getenv("PROTONMAIL_BRIDGE_PORT", 1025)) # Default to 1025

# --- AI / Model Configuration ---
OPENAI_COMPLETION_MODEL = os.getenv("OPENAI_COMPLETION_MODEL", "gpt-4o")
EMBEDDING_MODEL_NAME = os.getenv("EMBEDDING_MODEL_NAME", "all-MiniLM-L6-v2")

# --- Logging Configuration ---
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOG_FILE_PATH = OUTPUT_DIR / os.getenv("LOG_FILE_NAME", "lead_scraper.log")
