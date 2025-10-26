#!/usr/bin/env python3
"""
merge-folder.py - Compress all markdown files from a folder into a single scanable file
Usage: python merge-folder.py <folder_path> <output_filename>
"""

import os
import argparse
from pathlib import Path
from typing import List, Dict, Any
import re
from datetime import datetime

def extract_title_from_content(content: str, filename: str) -> str:
    """Extract title from markdown content or use filename as fallback."""
    lines = content.strip().split('\n')
    
    # Look for H1 heading
    for line in lines:
        if line.startswith('# '):
            return line[2:].strip()
    
    # Look for title in frontmatter
    if lines and lines[0].strip() == '---':
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == '---':
                break
            if line.startswith('title:'):
                return line.split(':', 1)[1].strip().strip('"\'')
    
    # Fallback to filename
    return Path(filename).stem

def normalize_filename(filename: str) -> str:
    """Convert filename to a clean title."""
    # Remove .md extension
    name = filename.replace('.md', '')
    # Replace underscores and hyphens with spaces
    name = re.sub(r'[_\-]', ' ', name)
    # Capitalize words
    return ' '.join(word.capitalize() for word in name.split())

def process_markdown_file(filepath: Path) -> Dict[str, Any]:
    """Process a single markdown file and return its content with metadata."""
    try:
        with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()
    except Exception as e:
        print(f"Warning: Could not read {filepath}: {e}")
        return None
    
    # Extract title
    title = extract_title_from_content(content, filepath.name)
    
    # Count words
    word_count = len(content.split())
    
    # Extract headings for TOC
    headings = []
    for line_num, line in enumerate(content.split('\n'), 1):
        match = re.match(r'^(#{1,6})\s+(.+)$', line.strip())
        if match:
            level = len(match.group(1))
            heading_text = match.group(2).strip()
            headings.append({
                'level': level,
                'text': heading_text,
                'line': line_num
            })
    
    return {
        'filename': filepath.name,
        'title': title,
        'content': content,
        'word_count': word_count,
        'headings': headings,
        'relative_path': str(filepath.relative_to(filepath.parents[1]))
    }

def merge_folder(folder_path: str, output_filename: str):
    """Merge all markdown files from a folder into a single file."""
    folder = Path(folder_path)
    
    if not folder.exists():
        print(f"Error: Folder '{folder_path}' does not exist")
        return
    
    if not folder.is_dir():
        print(f"Error: '{folder_path}' is not a directory")
        return
    
    # Ensure output directory exists
    output_dir = Path(__file__).parent.parent / 'output'
    output_dir.mkdir(exist_ok=True)
    
    # Clear existing files that match this script's output pattern
    print(f"Clearing existing {output_filename} files in {output_dir}")
    base_name = output_filename.replace('.txt', '') if output_filename.endswith('.txt') else output_filename
    for file_path in output_dir.iterdir():
        if file_path.is_file() and file_path.name.startswith(f"{base_name}_") and file_path.name.endswith('.txt'):
            try:
                file_path.unlink()
                print(f"Deleted: {file_path.name}")
            except Exception as e:
                print(f"Warning: Could not delete {file_path.name}: {e}")
    
    # Find all markdown files
    md_files = list(folder.rglob('*.md'))
    
    if not md_files:
        print(f"No markdown files found in '{folder_path}'")
        return
    
    print(f"Found {len(md_files)} markdown files")
    
    # Process all files
    processed_files = []
    total_words = 0
    
    for md_file in sorted(md_files):
        print(f"Processing: {md_file.name}")
        processed = process_markdown_file(md_file)
        if processed:
            processed_files.append(processed)
            total_words += processed['word_count']
    
    # Create output content
    output_lines = []
    
    # Header
    output_lines.append(f"# Merged Content from {folder.name}")
    output_lines.append(f"")
    output_lines.append(f"**Generated:** {len(processed_files)} files, {total_words:,} words")
    output_lines.append(f"**Source Folder:** {folder_path}")
    output_lines.append(f"")
    output_lines.append("---")
    output_lines.append("")
    
    # Table of Contents
    output_lines.append("## Table of Contents")
    output_lines.append("")
    for i, file_data in enumerate(processed_files, 1):
        output_lines.append(f"{i}. [{file_data['title']}](#{file_data['title'].lower().replace(' ', '-')})")
    output_lines.append("")
    output_lines.append("---")
    output_lines.append("")
    
    # File contents
    for i, file_data in enumerate(processed_files, 1):
        # File header
        output_lines.append(f"## {i}. {file_data['title']}")
        output_lines.append(f"")
        output_lines.append(f"**File:** `{file_data['filename']}`")
        output_lines.append(f"**Words:** {file_data['word_count']:,}")
        output_lines.append(f"**Path:** {file_data['relative_path']}")
        output_lines.append(f"")
        
        # File content
        output_lines.append("```markdown")
        output_lines.append(file_data['content'])
        output_lines.append("```")
        output_lines.append("")
        output_lines.append("---")
        output_lines.append("")
    
    # Generate timestamped filename
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    # Write output file to output directory with timestamp
    if output_filename.endswith('.txt'):
        base_name = output_filename[:-4]  # Remove .txt extension
        timestamped_filename = f"{base_name}_{timestamp_str}.txt"
    else:
        timestamped_filename = f"{output_filename}_{timestamp_str}.txt"
    
    output_path = output_dir / timestamped_filename
    
    try:
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(output_lines))
        print(f"Successfully created: {output_path}")
        print(f"Total files processed: {len(processed_files)}")
        print(f"Total words: {total_words:,}")
    except Exception as e:
        print(f"Error writing output file: {e}")

def main():
    parser = argparse.ArgumentParser(
        description="Merge all markdown files from a folder into a single scanable file",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python merge-folder.py ./manuscripts manuscript.txt
  python merge-folder.py ./timeline timeline.txt
  python merge-folder.py ./creator-guidance guidance.txt
        """
    )
    
    parser.add_argument('folder_path', 
                       help='Path to the folder containing markdown files')
    parser.add_argument('output_filename', 
                       help='Name of the output file (will add .txt extension if not provided)')
    
    args = parser.parse_args()
    
    merge_folder(args.folder_path, args.output_filename)

if __name__ == "__main__":
    main()
