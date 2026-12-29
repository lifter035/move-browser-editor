#!/bin/sh
cd "$(dirname "$0")" && (sleep 1; open http://localhost:8765) & 
cd "$(dirname "$0")" && exec python3 server.py
