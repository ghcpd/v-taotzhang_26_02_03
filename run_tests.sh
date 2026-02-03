#!/bin/bash
# Test runner for agent_core on Unix/Linux/macOS

set -e

echo "Installing dev dependencies..."
pip install -q -r requirements-dev.txt

echo ""
echo "Running tests with coverage..."
pytest tests/test_agent_core.py -v --cov=agent_core --cov-report=term-missing

echo ""
echo "Tests completed successfully!"
