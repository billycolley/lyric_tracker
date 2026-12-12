#!/usr/bin/env bash
# Start Lyric Tracker from the project folder.
cd "$(dirname "$0")" && exec .venv/bin/python -m lyric_tracker "$@"
