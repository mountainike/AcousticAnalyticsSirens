@echo off
setlocal

rem Always run from the folder this .bat file lives in, regardless of where
rem it's double-clicked from or what the current directory happens to be.
cd /d "%~dp0"

where conda >nul 2>nul
if errorlevel 1 (
    echo.
    echo ERROR: conda was not found on your PATH.
    echo Install Miniconda or Anaconda first, then run this again:
    echo     https://docs.conda.io/en/latest/miniconda.html
    echo.
    pause
    exit /b 1
)

rem Create the GEETest environment the first time this is run.
call conda env list | findstr /C:"GEETest" >nul
if errorlevel 1 (
    echo Setting up the GEETest environment for the first time - this can take a few minutes...
    call conda env create -f environment.yml
    if errorlevel 1 (
        echo.
        echo ERROR: Failed to create the conda environment. See the messages above.
        echo.
        pause
        exit /b 1
    )
)

call conda activate GEETest
if errorlevel 1 (
    echo.
    echo ERROR: Failed to activate the GEETest environment.
    echo If this keeps happening, open an "Anaconda Prompt" and run this file from there instead.
    echo.
    pause
    exit /b 1
)

python src\main.py

if errorlevel 1 (
    echo.
    echo The application exited with an error - see the messages above.
    echo.
    pause
)

endlocal
