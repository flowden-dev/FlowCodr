@echo off
setlocal
where py.exe >nul 2>&1
if errorlevel 1 goto usepython
for %%V in (3.12 3.13 3.11) do (
    py -%%V -c "import struct; assert struct.calcsize('P') == 8" >nul 2>&1
    if not errorlevel 1 (
        py -%%V "%~dp0scripts\run_checks.py"
        goto done
    )
)
:usepython
python "%~dp0scripts\run_checks.py"
:done
if errorlevel 1 (
    echo.
    echo A check failed. See the list above.
    pause
    exit /b 1
)
echo.
echo All checks passed.
pause
