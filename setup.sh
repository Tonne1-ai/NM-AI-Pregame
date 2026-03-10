#!/bin/bash
# Quick start script for NM i AI Grocery Bot

echo "=== NM i AI Grocery Bot Setup ==="
echo ""

# Check if Python 3 is installed
if ! command -v python3 &> /dev/null; then
    echo "Error: Python 3 is not installed"
    exit 1
fi

echo "✓ Python 3 found"

# Install dependencies
echo ""
echo "Installing dependencies..."
pip3 install -r requirements.txt

echo ""
echo "=== Setup Complete! ==="
echo ""
echo "Next steps:"
echo "1. Go to https://dev.ainm.no/challenge"
echo "2. Sign in with Google and create/join a team"
echo "3. Pick a difficulty (start with Easy) and click 'Play'"
echo "4. Copy the WebSocket URL"
echo "5. Run: python3 bot.py \"wss://game-dev.ainm.no/ws?token=YOUR_TOKEN\""
echo ""
