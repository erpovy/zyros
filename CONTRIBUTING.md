# Contributing to Zyros

Start with a small reproducible example. For larger changes, open an issue describing the Windows task you want to improve. English and Turkish are both welcome.

## Set up

Follow [Run from source](README.md#run-from-source). From the repository root, run the suite with the same Python interpreter.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

For Windows packaging, install PyInstaller 6.22.3 in the virtual environment and Inno Setup 6. Run `.\scripts\build_release.ps1 -Versioned` from the root.

## Before opening a pull request

- Include a test for a changed behavior. Use synthetic files and stub external services.
- Keep language labels in `zyros/hud/language.js`. Test English and Turkish. Never translate user input, file names or tool arguments as interface text.
- For automation, describe what is read, what changes, when approval is requested and how to recover.
- Include a screenshot for interface changes after removing personal information. Exclude model files, credentials and local data.
- Describe what you tested and any Windows configurations you could not check.

Report vulnerabilities using the [security guide](SECURITY.md).
