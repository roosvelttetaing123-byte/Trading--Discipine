#!/bin/bash
# Double-click to start the Trading Discipline guard (macOS).
cd "$(dirname "$0")"
python3 guard.py --open "$@"
