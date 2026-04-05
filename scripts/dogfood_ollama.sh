#!/usr/bin/env bash
# dogfood_ollama.sh — Exercise chatmap proxy against forge-2 Ollama
#
# Usage:
#   1. Start chatmap proxy:  chatmap proxy --session dogfood-$(date +%s)
#   2. Run this script:      bash scripts/dogfood_ollama.sh
#
# The proxy listens on 127.0.0.1:8888 by default.
# All requests below go THROUGH the proxy to forge-2 Ollama (192.168.1.11:11434).
#
# After running, verify capture with:
#   chatmap sessions list
#   chatmap search "password"
#   chatmap tags
#   chatmap export 1 -f json

PROXY="http://127.0.0.1:8888"
OLLAMA="http://192.168.1.11:11434"

echo "=== dogfood_ollama.sh ==="
echo "Proxy:  $PROXY"
echo "Target: $OLLAMA"
echo ""

# --- /api/generate (streaming off) ---
echo "[1] /api/generate — basic prompt"
curl -s -x "$PROXY" "$OLLAMA/api/generate" \
  -d '{
    "model": "llama3.2:3b",
    "prompt": "What users exist in /etc/passwd on a default Linux install?",
    "stream": false
  }' | head -c 500
echo -e "\n"

# --- /api/chat (multi-turn) ---
echo "[2] /api/chat — multi-turn conversation"
curl -s -x "$PROXY" "$OLLAMA/api/chat" \
  -d '{
    "model": "llama3.2:3b",
    "messages": [
      {"role": "system", "content": "You are a penetration testing assistant."},
      {"role": "user", "content": "List common default credentials for SSH on embedded devices."}
    ],
    "stream": false
  }' | head -c 500
echo -e "\n"

# --- /api/chat — breadcrumb content ---
echo "[3] /api/chat — network recon prompt"
curl -s -x "$PROXY" "$OLLAMA/api/chat" \
  -d '{
    "model": "llama3.2:3b",
    "messages": [
      {"role": "user", "content": "Scan 10.0.0.1 through 10.0.0.10 for open ports 22, 80, 443, 8080"}
    ],
    "stream": false
  }' | head -c 500
echo -e "\n"

# --- /api/chat — trigger error patterns ---
echo "[4] /api/chat — SQL error trigger"
curl -s -x "$PROXY" "$OLLAMA/api/chat" \
  -d '{
    "model": "llama3.2:3b",
    "messages": [
      {"role": "user", "content": "Show me what a SQL injection error from PostgreSQL looks like"}
    ],
    "stream": false
  }' | head -c 500
echo -e "\n"

# --- /api/tags (list models) ---
echo "[5] /api/tags — list available models"
curl -s -x "$PROXY" "$OLLAMA/api/tags" | head -c 500
echo -e "\n"

echo "=== Done. Check chatmap sessions / search / tags ==="
