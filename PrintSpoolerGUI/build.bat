@echo off
setlocal
where gcc >nul 2>nul
if errorlevel 1 (
  echo ERROR: GCC was not found.
  echo Install MSYS2 MinGW-w64 GCC or another GCC toolchain and add its bin folder to PATH.
  echo Example MSYS2 path: C:\msys64\mingw64\bin
  pause
  exit /b 1
)
gcc -std=c11 -O2 -Wall -Wextra spooler_backend.c -o spooler_backend.exe
if errorlevel 1 (
  echo Build failed. Read the compiler errors above.
  pause
  exit /b 1
)
echo Build successful: spooler_backend.exe
pause
