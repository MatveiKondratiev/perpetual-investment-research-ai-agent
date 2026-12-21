$ErrorActionPreference = 'Stop'

& '.venv\Scripts\python.exe' -m pytest
& '.venv\Scripts\ruff.exe' check src tests
