#!/bin/bash
set -e

# Start shared audio subsystem
$HOME/audio_startup.sh

# Start noVNC with token-based routing
$HOME/novnc_startup.sh

echo "Computer Use Agent is ready!"
echo "Open http://localhost:8000 in your browser to begin"

# Run the app from /opt/.cua/ so child processes inherit $HOME as cwd
exec uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1 --app-dir /opt/.cua/
