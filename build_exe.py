"""
Build script for creating executable with PyInstaller
"""
import PyInstaller.__main__
import os
import sys

# Create release directory if it doesn't exist
release_dir = "release"
if not os.path.exists(release_dir):
    os.makedirs(release_dir)

# PyInstaller arguments (wits-ScarSpace.py = full EDM parser + 3D view + WITSML)
args = [
    'wits-ScarSpace.py',
    '--name=NeuralDrill_WITS_Simulator_v1.30',
    '--onefile',  # Create a single executable file
    '--windowed',  # No console window (for GUI app)
    '--noconsole',  # Don't show console
    '--distpath=release',  # Output directory
    '--workpath=build',  # Temporary build files
    '--clean',  # Clean PyInstaller cache
    '--noconfirm',  # Overwrite output without asking
    '--hidden-import=PyQt6.QtCore',
    '--hidden-import=PyQt6.QtWidgets',
    '--hidden-import=PyQt6.QtGui',
    '--hidden-import=matplotlib.backends.backend_qtagg',
    '--hidden-import=mpl_toolkits.mplot3d',
    '--hidden-import=numpy',
    '--collect-all=matplotlib',
    '--collect-all=numpy',
]

# Remove empty strings
args = [arg for arg in args if arg]

# Add icon if .ico exists
script_dir = os.path.dirname(os.path.abspath(__file__))
icon_path = os.path.join(script_dir, "WITS Simulator logo.ico")
if os.path.exists(icon_path):
    args.append(f"--icon={icon_path}")

# Bundle splash logo so exe can show it when frozen
splash_logo = os.path.join(script_dir, "WITS Simulator logo.png")
if os.path.exists(splash_logo):
    args.append(f"--add-data={splash_logo};.")

# Bundle WITS channel template (Neural Drill / RNA channel parity)
wits_template = os.path.join(script_dir, "wits_file_template.json")
if os.path.exists(wits_template):
    args.append(f"--add-data={wits_template};.")

# Add version info if version_info.txt exists
if os.path.exists('version_info.txt'):
    args.append('--version-file=version_info.txt')

try:
    PyInstaller.__main__.run(args)
    print(f"\nBuild complete! Executable is in the '{release_dir}' folder.")
    print(f"File: NeuralDrill_WITS_Simulator_v1.30.exe")
except Exception as e:
    print(f"Error building executable: {e}")
    sys.exit(1)
