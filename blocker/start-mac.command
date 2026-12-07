#!/bin/bash
# Double-click to start the Trading Discipline blocker (macOS).
cd "$(dirname "$0")"
python3 guard.py "$@"
