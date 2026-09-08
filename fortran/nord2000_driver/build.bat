@echo off
cd /d "%~dp0"
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvarsall.bat" x64
set "PATH=C:\Program Files (x86)\Intel\oneAPI\compiler\2025.2\bin;%PATH%"
set "LIB=C:\Program Files (x86)\Intel\oneAPI\compiler\2025.2\lib;%LIB%"
set "INCLUDE=C:\Program Files (x86)\Intel\oneAPI\compiler\2025.2\include;%INCLUDE%"
set CMAKE=C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe
"%CMAKE%" -G "NMake Makefiles" -B build -DCMAKE_Fortran_COMPILER=ifx -DCMAKE_BUILD_TYPE=Debug .
if errorlevel 1 exit /b 1
"%CMAKE%" --build build
