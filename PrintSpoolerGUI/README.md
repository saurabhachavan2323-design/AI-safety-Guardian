# Print Spooler & Document Queue Manager — Dark GUI

A Windows desktop GUI built with Python Tkinter and a C backend. The C process owns the job table, spool buffer, disk allocation, scheduling, LRU metadata, and deadlock demonstration. Python sends line commands to the backend and renders returned records in the GUI.

## Features
- Dashboard with queued, printing, completed, spool-memory, disk, and printer status.
- Submit print jobs with document name, sender, size (1–100 KB), and priority (1–5).
- View jobs and cancel queued jobs.
- Run SJF and priority scheduling; view wait and turnaround times.
- Run the printer/paper-tray deadlock detection and recovery demo.
- View the 100 KB spool map; access a job to update LRU; evict the least-recently-used completed job.
- View/search/delete spooled files, and view the contiguous disk allocation map.

> This is an educational simulation. It does not send documents to a physical printer or manage the real Windows Print Spooler service.

## Requirements (Windows)
- Python 3.10 or newer with Tkinter (the standard Windows Python installer includes Tkinter).
- GCC C compiler. A simple option is MSYS2 MinGW-w64 GCC.
- Visual Studio Code (optional but recommended).

## Setup in VS Code
1. Extract the project folder somewhere easy to find, for example `C:\Users\YourName\Documents\PrintSpoolerGUI`.
2. Open VS Code → **File → Open Folder** → select `PrintSpoolerGUI`.
3. Install Python support in VS Code if you want Python syntax highlighting. No pip packages are required.
4. Install GCC if needed. For MSYS2, open the **MSYS2 UCRT64** terminal and install the toolchain with `pacman -S --needed mingw-w64-ucrt-x86_64-gcc`. Depending on the terminal chosen, add the corresponding compiler `bin` folder to Windows PATH. For UCRT64 it is typically `C:\msys64\ucrt64\bin`; for MINGW64 it is `C:\msys64\mingw64\bin`.
5. Close and reopen VS Code after updating PATH. Open **Terminal → New Terminal** and run `gcc --version` and `python --version` to verify both are found.
6. In VS Code, double-click `build.bat` in File Explorer to open it, or run `cmd /c build.bat` in the terminal. A successful build creates `spooler_backend.exe`.
7. Run `run.bat`, or run `python gui.py` after the executable has been built.

## Quick terminal commands
```bat
cmd /c build.bat
python gui.py
```

## Important implementation notes
- The GUI talks to one persistent C process using a simple pipe-delimited text protocol. Each request is one line and each response ends with `END`.
- Document and sender names may contain spaces, but do not use the `|` character or line breaks.
- Job state is kept in memory and resets when the GUI is closed.
- The simulated printer's queue is scheduled in one batch. SJF and priority scheduling mark all selected queued jobs as completed and calculate average waiting and turnaround time.
- Deleting a spooled file is allowed only after its job is no longer queued or printing, matching the original project's rule.

## Troubleshooting
- **`gcc` not found:** install GCC and add the correct compiler `bin` directory to PATH, then reopen VS Code.
- **`python` not found:** install Python and select **Add python.exe to PATH** in the installer; alternatively use `py gui.py` from the terminal.
- **GUI says backend not found:** run `build.bat` first. Keep `gui.py` and `spooler_backend.exe` in the same folder.
- **Tkinter missing:** reinstall Python using the official Windows installer and ensure Tcl/Tk support is included.
