#!/usr/bin/env bash
# One-command local install and start (macOS / Linux):  bash run.sh
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt
python -m streamlit run app.py
