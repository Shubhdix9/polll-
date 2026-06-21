#!/bin/bash
# start.sh — Room 76 Quick Start Script
# Usage: ./start.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo ""
echo "  ╦═╗╔═╗╔═╗╔╦╗  ╦ ╦╔═╗"
echo "  ╠╦╝║ ║║ ║║║║  ╚╦╝╚═╗"
echo "  ╩╚═╚═╝╚═╝╩ ╩   ╩ ╚═╝"
echo "  AI-Powered Zoom Poll Automator"
echo ""

# Check Python 3
if ! command -v python3 &>/dev/null; then
    echo "❌ Python 3 is required. Install from https://python.org/"
    exit 1
fi

# Create virtual environment if it doesn't exist
if [ ! -d "venv" ]; then
    echo "📦 Creating virtual environment..."
    python3 -m venv venv
fi

# Activate venv
source venv/bin/activate

# Install core deps if flask isn't installed
if ! python3 -c "import flask" &>/dev/null 2>&1; then
    echo "📥 Installing core dependencies..."
    pip install flask flask-sock python-dotenv requests rich numpy sounddevice soundfile --quiet
fi

# Create .env from example if missing
if [ ! -f ".env" ]; then
    if [ -f ".env.example" ]; then
        cp .env.example .env
        echo "📋 Created .env from .env.example — add your Zoom credentials at http://localhost:8000/config"
    fi
fi

# Create needed dirs
mkdir -p logs meetings

# Kill anything on port 8000
lsof -ti:8000 | xargs kill -9 2>/dev/null || true

echo "🚀 Starting Room 76 on http://localhost:8000"
echo "   Press Ctrl+C to stop"
echo ""

python3 app.py "$@"
