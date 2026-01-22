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

# PyInstaller arguments
args = [
    'wits.py',
    '--name=NeuralDrill_WITS_Simulator_v1.10',
    '--onefile',  # Create a single executable file
    '--windowed',  # No console window (for GUI app)
    '--noconsole',  # Don't show console
    '--icon=NONE',  # No icon for now
    # '--add-data=README.md;.' if os.path.exists('README.md') else '',
    '--distpath=release',  # Output directory
    '--workpath=build',  # Temporary build files
    '--clean',  # Clean PyInstaller cache
    '--noconfirm',  # Overwrite output without asking
    '--hidden-import=PyQt6.QtCore',
    '--hidden-import=PyQt6.QtWidgets',
    '--hidden-import=PyQt6.QtGui',
    '--hidden-import=matplotlib.backends.backend_qtagg',
    '--hidden-import=numpy',
    '--collect-all=matplotlib',
    '--collect-all=numpy',
]

# Remove empty strings
args = [arg for arg in args if arg]

# Add version info if version.txt exists
if os.path.exists('version_info.txt'):
    args.append('--version-file=version_info.txt')

try:
    PyInstaller.__main__.run(args)
    print(f"\nBuild complete! Executable is in the '{release_dir}' folder.")
    print(f"File: NeuralDrill_WITS_Simulator_v1.10.exe")
except Exception as e:
    print(f"Error building executable: {e}")
    sys.exit(1)
