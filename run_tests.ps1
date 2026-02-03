@echo off
REM Test runner for agent_core on Windows PowerShell

echo Installing dev dependencies...
pip install -q -r requirements-dev.txt

echo.
echo Running tests with coverage...
pytest tests/test_agent_core.py -v --cov=agent_core --cov-report=term-missing

echo.
if %ERRORLEVEL% EQU 0 (
    echo Tests completed successfully!
) else (
    echo Tests failed with exit code %ERRORLEVEL%
    exit /b %ERRORLEVEL%
)
