#!/usr/bin/env bash
set -e

echo "=============================================="
echo "🤖 Aziz — Qaraqalpaqsha AI Agent (Termux)"
echo "=============================================="

if command -v pkg >/dev/null 2>&1; then
  echo "📦 Termux paketleri tekserilip atır..."
  pkg update -y && pkg install -y python git
fi

echo "📚 Python kitapxanaları ornatılıp atır..."
python3 -m pip install --upgrade pip || true
python3 -m pip install -r requirements.txt

echo "🚀 Bot iske túsirilip atır..."
python3 bot.py
