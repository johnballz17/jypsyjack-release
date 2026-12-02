import csv
import json
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

from ocr_engine import ALL_SUPPORTED_EXTS, analyze_paper_file, sanitize_filename


FOLDER_PATTERNS = {
    'Company / Header': ('company', 'header'),
    'Company / Year': ('company', 'year'),
    'Company / Header / Year': ('company', 'header', 'year'),
    'Year / Company / Header': ('year', 'company', 'header'),
    'Header / Company': ('header', 'company'),
    'Company Only': ('company',),
}


def compute_destination_path(
    output_root: Path,
    meta: Dict[str, str],
    pattern_name: str = 'Company / Header',
    ext: str = '.jpg'
) -> Path:
    fields = FOLDER_PATTERNS.get(pattern_name, ('company', 'header'))
    subparts = []
    for f in fields:
        val = meta.get(f, '') or ('Unknown' if f != 'year' else datetime.now().strftime('%Y'))
        subparts.append(sanitize_filename(val, max_len=45, fallback='Unsorted'))

    dest_dir = output_root.joinpath(*subparts)

    date_part = sanitize_filename(meta.get('date', ''), max_len=12, fallback=datetime.now().strftime('%Y-%m-%d'))
    header_part = sanitize_filename(meta.get('header', ''), max_len=30, fallback='Document')
    title_part = sanitize_filename(meta.get('title', ''), max_len=50, fallback='Paper')

    if title_part.lower() == header_part.lower():
        base_name = f'{date_part}_{title_part}'
    else:
        base_name = f'{date_part}_{header_part}_{title_part}'

    base_name = sanitize_filename(base_name, max_len=110, fallback=f'{date_part}_Document')
    ext = ext.lower() if ext.startswith('.') else f'.{ext.lower()}'
    return dest_dir / f'{base_name}{ext}'


def resolve_unique_path(dest_path: Path) -> Path:
    if not dest_path.exists():
        return dest_path
    stem = dest_path.stem
    suffix = dest_path.suffix
    parent = dest_path.parent
    counter = 2
    while True:
        cand = parent / f'{stem}_{counter}{suffix}'
        if not cand.exists():
            return cand
        counter += 1


class PaperworkOrganizer:
    def __init__(self, config_path: Optional[Path] = None):
        base_dir = Path(__file__).resolve().parent
        self.config_path = config_path or (base_dir / 'organizer_config.json')
        self.config = self.load_config()
        self.last_batch_ops: List[Dict[str, str]] = []
        self._watch_stop_event = threading.Event()
        self._watch_thread: Optional[threading.Thread] = None
        self._seen_files: Dict[str, float] = {}

    def default_config(self) -> Dict:
        base_dir = Path(__file__).resolve().parent
        return {
            'inbox_dir': str(base_dir / 'Inbox'),
            'output_dir': str(base_dir / 'Organized'),
            'pattern': 'Company / Header',
            'move_files': False,
            'poll_seconds': 3,
        }

    def load_config(self) -> Dict:
        cfg = self.default_config()
        if self.config_path.exists():
            try:
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    cfg.update(saved)
            except Exception:
                pass
        return cfg

    def save_config(self) -> None:
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, indent=2)
        except Exception:
            pass

    def ensure_folders(self) -> None:
        Path(self.config['inbox_dir']).mkdir(parents=True, exist_ok=True)
        Path(self.config['output_dir']).mkdir(parents=True, exist_ok=True)

    def list_inbox_files(self) -> List[Path]:
        inbox = Path(self.config['inbox_dir'])
        if not inbox.exists():
            return []
        files = []
        for entry in sorted(inbox.iterdir()):
            if entry.is_file() and entry.suffix.lower() in ALL_SUPPORTED_EXTS:
                files.append(entry)
        return files

    def scan_inbox(self, progress_cb: Optional[Callable[[int, int, str], None]] = None) -> List[Dict[str, str]]:
        self.ensure_folders()
        files = self.list_inbox_files()
        output_root = Path(self.config['output_dir'])
        pattern = self.config.get('pattern', 'Company / Header')
        results = []
        total = len(files)
        for idx, fpath in enumerate(files, start=1):
            if progress_cb:
                progress_cb(idx, total, fpath.name)
            meta = analyze_paper_file(fpath)
            dest = compute_destination_path(output_root, meta, pattern, fpath.suffix)
            meta['dest_path'] = str(dest)
            meta['status'] = 'Ready'
            results.append(meta)
        return results

    def organize_items(
        self,
        items: List[Dict[str, str]],
        move_files: Optional[bool] = None,
        progress_cb: Optional[Callable[[int, int, str], None]] = None
    ) -> List[Dict[str, str]]:
        self.ensure_folders()
        do_move = self.config.get('move_files', False) if move_files is None else bool(move_files)
        output_root = Path(self.config['output_dir'])
        pattern = self.config.get('pattern', 'Company / Header')

        batch_ops: List[Dict[str, str]] = []
        processed: List[Dict[str, str]] = []
        total = len(items)

        for idx, item in enumerate(items, start=1):
            src = Path(item['source_path'])
            if progress_cb:
                progress_cb(idx, total, src.name)
            if not src.exists():
                item['status'] = 'Missing'
                processed.append(item)
                continue

            dest_raw = compute_destination_path(output_root, item, pattern, src.suffix)
            dest = resolve_unique_path(dest_raw)
            dest.parent.mkdir(parents=True, exist_ok=True)

            if do_move:
                shutil.move(str(src), str(dest))
                op_type = 'move'
            else:
                shutil.copy2(str(src), str(dest))
                op_type = 'copy'

            item['dest_path'] = str(dest)
            item['organized_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            item['status'] = 'Moved' if do_move else 'Copied'
            batch_ops.append({'op': op_type, 'src': str(src), 'dest': str(dest)})
            processed.append(item)

        if batch_ops:
            self.last_batch_ops = batch_ops
            self._append_to_index(processed)

        return processed

    def undo_last_batch(self) -> int:
        if not self.last_batch_ops:
            return 0
        undone = 0
        for op in reversed(self.last_batch_ops):
            dest = Path(op['dest'])
            src = Path(op['src'])
            if not dest.exists():
                continue
            try:
                if op['op'] == 'move':
                    src.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dest), str(src))
                    undone += 1
                else:
                    dest.unlink()
                    undone += 1
            except Exception:
                pass
        self.last_batch_ops = []
        return undone

    def _index_paths(self):
        out = Path(self.config['output_dir'])
        return out / 'paperwork_index.json', out / 'paperwork_index.csv'

    def load_index(self) -> List[Dict[str, str]]:
        json_path, _ = self._index_paths()
        if not json_path.exists():
            return []
        try:
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _append_to_index(self, new_items: List[Dict[str, str]]) -> None:
        json_path, csv_path = self._index_paths()
        existing = self.load_index()
        for it in new_items:
            if it.get('status') in ('Moved', 'Copied'):
                existing.append({
                    'organized_at': it.get('organized_at', ''),
                    'company': it.get('company', ''),
                    'header': it.get('header', ''),
                    'title': it.get('title', ''),
                    'date': it.get('date', ''),
                    'original_file': it.get('filename', ''),
                    'dest_path': it.get('dest_path', ''),
                    'ocr_text': it.get('ocr_text', '')[:1500],
                })
        json_path.parent.mkdir(parents=True, exist_ok=True)
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(existing, f, indent=2, ensure_ascii=False)

        fieldnames = ['organized_at', 'company', 'header', 'title', 'date', 'original_file', 'dest_path', 'ocr_text']
        with open(csv_path, 'w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for row in existing:
                writer.writerow({k: row.get(k, '') for k in fieldnames})

    def start_watching(self, on_processed: Callable[[List[Dict[str, str]]], None]) -> None:
        if self._watch_thread and self._watch_thread.is_alive():
            return
        self._watch_stop_event.clear()
        self.ensure_folders()

        def _loop():
            while not self._watch_stop_event.is_set():
                try:
                    files = self.list_inbox_files()
                    ready_files = []
                    for fpath in files:
                        key = str(fpath)
                        mtime = fpath.stat().st_mtime
                        if self._seen_files.get(key) != mtime:
                            self._seen_files[key] = mtime
                            ready_files.append(fpath)
                    if ready_files:
                        # Small settle delay in case phone/USB transfer is still writing the image
                        time.sleep(0.6)
                        output_root = Path(self.config['output_dir'])
                        pattern = self.config.get('pattern', 'Company / Header')
                        items = []
                        for fpath in ready_files:
                            if not fpath.exists():
                                continue
                            meta = analyze_paper_file(fpath)
                            meta['dest_path'] = str(compute_destination_path(output_root, meta, pattern, fpath.suffix))
                            items.append(meta)
                        if items:
                            done = self.organize_items(items)
                            if on_processed:
                                on_processed(done)
                except Exception:
                    pass
                self._watch_stop_event.wait(max(1, int(self.config.get('poll_seconds', 3))))

        self._watch_thread = threading.Thread(target=_loop, daemon=True)
        self._watch_thread.start()

    def stop_watching(self) -> None:
        self._watch_stop_event.set()
