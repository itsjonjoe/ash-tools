#!/usr/bin/env python3
"""
build.py - Master build script that runs all ash-tools scripts
"""

import os
import sys
import subprocess
import argparse
from pathlib import Path

def run_script(script_path: Path, args: list = None, description: str = ""):
    """Run a Python script and handle errors."""
    print(f"\n{'='*60}")
    print(f"Running: {script_path.name}")
    if description:
        print(f"Description: {description}")
    print(f"{'='*60}")
    
    try:
        # Use virtual environment Python if available
        venv_python = Path(__file__).parent / 'venv' / 'bin' / 'python'
        if venv_python.exists():
            cmd = [str(venv_python), str(script_path)]
        else:
            cmd = [sys.executable, str(script_path)]
        
        if args:
            cmd.extend(args)
        
        result = subprocess.run(cmd, check=True, capture_output=False)
        print(f"✅ {script_path.name} completed successfully")
        return True
    except subprocess.CalledProcessError as e:
        print(f"❌ {script_path.name} failed with exit code {e.returncode}")
        return False
    except Exception as e:
        print(f"❌ Error running {script_path.name}: {e}")
        return False

def main():
    parser = argparse.ArgumentParser(
        description="Master build script for ash-tools",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python build.py                    # Run all scripts
  python build.py --canon-only      # Run only build-canon.py
  python build.py --merge-only      # Run only merge-folder.py
  python build.py --glossary-only   # Run only build_glossary.py
  python build.py --skip-canon      # Skip build-canon.py
        """
    )
    
    parser.add_argument('--canon-only', action='store_true',
                       help='Run only build-canon.py')
    parser.add_argument('--merge-only', action='store_true',
                       help='Run only merge-folder.py')
    parser.add_argument('--glossary-only', action='store_true',
                       help='Run only build_glossary.py')
    parser.add_argument('--skip-canon', action='store_true',
                       help='Skip build-canon.py')
    parser.add_argument('--skip-merge', action='store_true',
                       help='Skip merge-folder.py')
    parser.add_argument('--skip-glossary', action='store_true',
                       help='Skip build_glossary.py')
    
    args = parser.parse_args()
    
    # Get script directory
    script_dir = Path(__file__).parent / 'scripts'
    
    # Define scripts to run
    scripts = []
    
    if args.canon_only:
        scripts.append(('build-canon.py', [], 'Build canon from Obsidian vault'))
    elif args.merge_only:
        scripts.append(('merge-folder.py', ['/Users/jonjoe/Projects/ash-and-hollow/Creators Guidance', 'creators-guidance'], 'Merge Creators Guidance files'))
        scripts.append(('merge-folder.py', ['/Users/jonjoe/Projects/ash-and-hollow/Manuscripts', 'manuscripts'], 'Merge Manuscripts files'))
    elif args.glossary_only:
        print("⚠️  build_glossary.py is currently missing")
    else:
        # Run all scripts unless specifically skipped
        if not args.skip_canon:
            scripts.append(('build-canon.py', [], 'Build canon from Obsidian vault'))
        if not args.skip_merge:
            # Run merge-folder for each folder type
            scripts.append(('merge-folder.py', ['/Users/jonjoe/Projects/ash-and-hollow/Creators Guidance', 'creators-guidance'], 'Merge Creators Guidance files'))
            scripts.append(('merge-folder.py', ['/Users/jonjoe/Projects/ash-and-hollow/Manuscripts', 'manuscripts'], 'Merge Manuscripts files'))
        if not args.skip_glossary:
            # Note: build_glossary.py is currently missing
            print("⚠️  Skipping build_glossary.py (file not found)")
    
    if not scripts:
        print("No scripts to run. Use --help for options.")
        return
    
    print("🚀 Starting ash-tools build process...")
    print(f"Scripts to run: {len(scripts)}")
    
    # Track results
    results = []
    
    for script_name, script_args, description in scripts:
        script_path = script_dir / script_name
        
        if not script_path.exists():
            print(f"❌ Script not found: {script_path}")
            results.append(False)
            continue
        
        success = run_script(script_path, script_args, description)
        results.append(success)
    
    # Summary
    print(f"\n{'='*60}")
    print("BUILD SUMMARY")
    print(f"{'='*60}")
    
    successful = sum(results)
    total = len(results)
    
    for i, (script_name, _, _) in enumerate(scripts):
        status = "✅ SUCCESS" if results[i] else "❌ FAILED"
        print(f"{script_name}: {status}")
    
    print(f"\nOverall: {successful}/{total} scripts completed successfully")
    
    if successful == total:
        print("🎉 All scripts completed successfully!")
        return 0
    else:
        print("⚠️  Some scripts failed. Check the output above.")
        return 1

if __name__ == "__main__":
    sys.exit(main())
