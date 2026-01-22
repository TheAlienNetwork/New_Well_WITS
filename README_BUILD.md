# Building Neural Drill WITS Simulator v1.00

## Prerequisites
- Python 3.8 or higher
- All required packages (install with: `pip install -r requirements.txt`)

## Building the Executable

### Option 1: Using the build script (Windows)
Double-click `build.bat` or run:
```
build.bat
```

### Option 2: Using PyInstaller directly
```bash
pyinstaller --name=NeuralDrill_WITS_Simulator_v1.00 --onefile --windowed --noconsole --version-file=version_info.txt --distpath=release --clean wits.py
```

### Option 3: Using Python build script
```bash
python build_exe.py
```

## Output
The executable will be created in the `release` folder:
- `NeuralDrill_WITS_Simulator_v1.00.exe`

## Version Information
- Version: 1.00.0.0
- Product Name: Neural Drill WITS Simulator
- Company: Neural Drill

## Notes
- The first build may take several minutes
- The executable will be self-contained (all dependencies included)
- File size will be approximately 50-100 MB due to included libraries
