import os
from dotenv import load_dotenv

# Load .env file
load_dotenv()

# Configuration Variables
# Signal came first, so setups that predate this setting must keep it: only an explicit "off" disables it.
SIGNAL_ENABLED = os.getenv('SIGNAL_ENABLED', '').strip().lower() not in ('0', 'false', 'no', 'off')
BOT_NUMBER = os.getenv('BOT_NUMBER', '+1234567890')
BOT_UUID = os.getenv('BOT_UUID', '')
JAVA_HOME = os.getenv('JAVA_HOME', 'C:\\Path\\To\\Java')
MAX_SIZE_MB = int(os.getenv('MAX_SIZE_MB', '75'))
UPLOAD_LIMIT_MB = 98 # Hard limit for Signal uploads (approx 100MB)
SIGNAL_CLI_PATH = os.getenv('SIGNAL_CLI_PATH', './signal-cli-x.x.x/bin/signal-cli.bat')

# Ensure absolute path for signal-cli if relative
if SIGNAL_CLI_PATH.startswith('./'):
    SIGNAL_CLI_PATH = os.path.join(os.getcwd(), SIGNAL_CLI_PATH[2:])

# Archive Configuration
ARCHIVE_ROOT = os.getenv('ARCHIVE_ROOT', os.path.join(os.getcwd(), 'archive'))
TEMP_DOWNLOAD_DIR = os.path.join(os.getcwd(), 'temp_download')
LOGS_DIR = os.getenv('LOGS_DIR', os.path.join(os.getcwd(), 'logs'))
if not os.path.exists(LOGS_DIR):
    os.makedirs(LOGS_DIR, exist_ok=True)

# Data Persistence (Stats, Maps, Signal Config)
# Default to ./data locally, or /app/data in Docker
DATA_DIR = os.getenv('SIGNAL_CLI_CONFIG_DIR', os.path.join(os.getcwd(), 'data'))
if not os.path.exists(DATA_DIR):
    os.makedirs(DATA_DIR, exist_ok=True)

STATS_FILE = os.path.join(DATA_DIR, 'stats.json')
USERS_MAP_FILE = os.path.join(DATA_DIR, 'users_map.json')
BACKLOG_FILE = os.path.join(DATA_DIR, 'backlog.json')

# Rocket.Chat (optional — set ROCKETCHAT_ENABLED=true to activate)
ROCKETCHAT_ENABLED = os.getenv('ROCKETCHAT_ENABLED', 'false').lower() in ('1', 'true', 'yes')
ROCKETCHAT_URL = os.getenv('ROCKETCHAT_URL', '').rstrip('/')
ROCKETCHAT_USERNAME = os.getenv('ROCKETCHAT_USERNAME', '')
ROCKETCHAT_PASSWORD = os.getenv('ROCKETCHAT_PASSWORD', '')
ROCKETCHAT_BOT_USERNAME = os.getenv('ROCKETCHAT_BOT_USERNAME', 'al-yankovid')

# Discord (optional — set DISCORD_ENABLED=true to activate)
DISCORD_ENABLED = os.getenv('DISCORD_ENABLED', 'false').lower() in ('1', 'true', 'yes')
DISCORD_BOT_TOKEN = os.getenv('DISCORD_BOT_TOKEN', '').strip()
DISCORD_ALLOWED_USER_IDS = os.getenv('DISCORD_ALLOWED_USER_IDS', '')
DISCORD_ALLOWED_SERVER_IDS = os.getenv('DISCORD_ALLOWED_SERVER_IDS', '')
DISCORD_MESSAGE_CONTENT = os.getenv('DISCORD_MESSAGE_CONTENT', 'false').lower() in ('1', 'true', 'yes')
