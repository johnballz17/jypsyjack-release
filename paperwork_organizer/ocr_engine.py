import asyncio
import base64
import io
import json
import os
import re
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageOps, ExifTags

try:
    import cv2
    import numpy as np
    HAS_CV2 = True
except Exception:
    HAS_CV2 = False

try:
    from pypdf import PdfReader
    HAS_PYPDF = True
except Exception:
    HAS_PYPDF = False

try:
    from rapidocr_onnxruntime import RapidOCR
    HAS_RAPIDOCR = True
except Exception:
    HAS_RAPIDOCR = False

try:
    from spellchecker import SpellChecker
    HAS_SPELLCHECKER = True
except Exception:
    HAS_SPELLCHECKER = False

_RAPID_OCR_ENGINE = None
_SPELL_ENGINE = None


def _get_spell_checker():
    global _SPELL_ENGINE
    if not HAS_SPELLCHECKER:
        return None
    if _SPELL_ENGINE is None:
        _SPELL_ENGINE = SpellChecker(distance=2)
    return _SPELL_ENGINE


def _get_rapid_ocr():
    global _RAPID_OCR_ENGINE
    if not HAS_RAPIDOCR:
        return None
    if _RAPID_OCR_ENGINE is None:
        _RAPID_OCR_ENGINE = RapidOCR()
    return _RAPID_OCR_ENGINE

import winrt.windows.media.ocr as win_ocr
import winrt.windows.graphics.imaging as win_imaging
import winrt.windows.storage.streams as win_streams


SUPPORTED_IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.bmp', '.webp', '.tif', '.tiff'}
SUPPORTED_DOC_EXTS = {'.pdf'}
ALL_SUPPORTED_EXTS = SUPPORTED_IMAGE_EXTS | SUPPORTED_DOC_EXTS


HEADER_KEYWORDS = [
    ('Invoice', [r'\binvoice\b', r'\binv\s*#', r'\bamount\s+due\b']),
    ('Receipt', [r'\breceipt\b', r'\bpaid\s+in\s+full\b', r'\bsubtotal\b', r'\bchange\s+due\b', r'\bthank\s+you\s+for\s+shopping\b']),
    ('Bill & Statement', [r'\bstatement\b', r'\bbilling\s+period\b', r'\baccount\s+summary\b', r'\bpayment\s+due\b', r'\bminimum\s+payment\b', r'\butility\s+bill\b']),
    ('Estimate & Quote', [r'\bestimate\b', r'\bquote\b', r'\bproposal\b', r'\bbid\b']),
    ('Tax Document', [r'\b1099\b', r'\bw-?2\b', r'\b1040\b', r'\binternal\s+revenue\b', r'\bproperty\s+tax\b', r'\btax\s+bill\b', r'\btax\s+return\b', r'\bassessment\b']),
    ('Insurance', [r'\binsurance\b', r'\bpolicy\s*#', r'\bpolicy\s+number\b', r'\bclaim\s*#', r'\bcoverage\b', r'\bdeclaration\b']),
    ('Permit & Inspection', [r'\bpermit\b', r'\binspection\b', r'\bbuilding\s+department\b', r'\bcode\s+compliance\b', r'\bzoning\b']),
    ('Medical', [r'\bpatient\b', r'\bmedical\b', r'\bclinic\b', r'\bhospital\b', r'\bdiagnosis\b', r'\bprescription\b', r'\bpharmacy\b', r'\bexplanation\s+of\s+benefits\b']),
    ('Contract & Legal', [r'\bagreement\b', r'\bcontract\b', r'\blease\b', r'\bdeed\b', r'\btitle\b', r'\bnotary\b', r'\bterms\s+and\s+conditions\b']),
    ('Warranty & Manual', [r'\bwarranty\b', r'\bmanual\b', r'\bowner.?s\s+guide\b', r'\bserial\s+number\b']),
    ('Notice & Letter', [r'\bnotice\b', r'\bdear\s+', r'\bimportant\s+information\b', r'\baction\s+required\b', r'\bofficial\b']),
]

COMPANY_SUFFIX_RE = re.compile(
    r'\b(llc|l\.l\.c\.|inc\.?|incorporated|corp\.?|corporation|co\.|company|ltd\.?|limited|'
    r'bank|credit\s+union|insurance|electric|power|water|gas|energy|utilities|telecom|wireless|'
    r'supply|hardware|lumber|plumbing|heating|roofing|construction|builders|contracting|'
    r'clinic|hospital|medical|health|pharmacy|county|city\s+of|state\s+of|department\s+of|'
    r'irs|treasury|depot|lowe.?s|menards|ace\s+hardware|walmart|costco|amazon|fedex|ups|usps)\b',
    re.IGNORECASE
)

DOMAIN_RE = re.compile(r'(?:https?://)?(?:www\.)?([a-zA-Z0-9-]{3,})\.(?:com|org|gov|net|edu|us)\b', re.IGNORECASE)

MONTH_MAP = {
    'jan': 1, 'january': 1,
    'feb': 2, 'february': 2,
    'mar': 3, 'march': 3,
    'apr': 4, 'april': 4,
    'may': 5,
    'jun': 6, 'june': 6,
    'jul': 7, 'july': 7,
    'aug': 8, 'august': 8,
    'sep': 9, 'sept': 9, 'september': 9,
    'oct': 10, 'october': 10,
    'nov': 11, 'november': 11,
    'dec': 12, 'december': 12,
}


def sanitize_filename(name: str, max_len: int = 55, fallback: str = 'Unknown') -> str:
    if not name:
        return fallback
    cleaned = re.sub(r'[<>:"/\\|?*\r\n\t]+', ' ', str(name))
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(' ._-')
    if not cleaned:
        return fallback
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(' ._-')
    return cleaned or fallback


def get_exif_date(image_path: Path) -> Optional[str]:
    try:
        with Image.open(image_path) as img:
            exif = img.getexif()
            if not exif:
                return None
            for tag_id, val in exif.items():
                tag_name = ExifTags.TAGS.get(tag_id, '')
                if tag_name in ('DateTimeOriginal', 'DateTimeDigitized', 'DateTime') and isinstance(val, str):
                    m = re.match(r'(\d{4})[:\-](\d{2})[:\-](\d{2})', val.strip())
                    if m:
                        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                        if 1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
                            return f'{y:04d}-{mo:02d}-{d:02d}'
    except Exception:
        pass
    return None


def _prepare_image_for_ocr(image_path: Path) -> Tuple[bytes, int, int]:
    """Auto-orient phone EXIF, gently boost contrast for dark/shadowed paper photos, return GRAY8 bytes + size."""
    with Image.open(image_path) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode not in ('RGB', 'L'):
            im = im.convert('RGB')

        # Cap extreme phone dimensions slightly so OCR stays fast and crisp
        max_side = 2600
        w, h = im.size
        if max(w, h) > max_side:
            scale = max_side / float(max(w, h))
            im = im.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

        if HAS_CV2:
            arr = np.array(im)
            if arr.ndim == 3:
                gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
            else:
                gray = arr
            # Gentle CLAHE contrast enhancement helps shadowed phone photos of paper
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            enhanced = clahe.apply(gray)
            out_img = Image.fromarray(enhanced, mode='L')
        else:
            out_img = ImageOps.autocontrast(im.convert('L'))

        w, h = out_img.size
        return out_img.tobytes(), w, h


async def _run_winrt_ocr_async(gray_bytes: bytes, width: int, height: int) -> Tuple[str, List[Dict]]:
    engine = win_ocr.OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError('Windows OCR Engine is not available for the current user language.')

    writer = win_streams.DataWriter()
    writer.write_bytes(gray_bytes)
    ibuf = writer.detach_buffer()
    bitmap = win_imaging.SoftwareBitmap.create_copy_from_buffer(
        ibuf,
        win_imaging.BitmapPixelFormat.GRAY8,
        width,
        height,
    )
    result = await engine.recognize_async(bitmap)

    lines_meta = []
    for line in result.lines:
        txt = (line.text or '').strip()
        if not txt:
            continue
        top_y = 999999.0
        max_h = 0.0
        for w in line.words:
            rect = w.bounding_rect
            if rect.y < top_y:
                top_y = rect.y
            if rect.height > max_h:
                max_h = rect.height
        lines_meta.append({
            'text': txt,
            'y': top_y if top_y < 999999.0 else 0.0,
            'height': max_h
        })

    lines_meta.sort(key=lambda item: item['y'])
    full_text = '\n'.join(item['text'] for item in lines_meta)
    return full_text, lines_meta


def _prepare_handwriting_rgb_for_rapidocr(image_path: Path):
    """Prepare EXIF-oriented, gently contrast-boosted & denoised image for RapidOCR handwriting recognition."""
    with Image.open(image_path) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode != 'RGB':
            im = im.convert('RGB')

        w, h = im.size
        if max(w, h) < 1400:
            scale = min(2.0, 1400 / float(max(w, h)))
            im = im.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
        elif max(w, h) > 2600:
            scale = 2600 / float(max(w, h))
            im = im.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

        if HAS_CV2:
            arr = np.array(im)
            # Gentle LAB lightness CLAHE keeps pen ink colors & strokes intact without breaking thin loops
            lab = cv2.cvtColor(arr, cv2.COLOR_RGB2LAB)
            l_chan, a_chan, b_chan = cv2.split(lab)
            clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
            l_enh = clahe.apply(l_chan)
            merged = cv2.merge((l_enh, a_chan, b_chan))
            rgb_enh = cv2.cvtColor(merged, cv2.COLOR_LAB2RGB)
            # Mild unsharp mask to crisp up slightly blurry phone photos of handwriting
            blur = cv2.GaussianBlur(rgb_enh, (0, 0), sigmaX=1.2)
            sharp = cv2.addWeighted(rgb_enh, 1.35, blur, -0.35, 0)
            return sharp
        return np.array(im) if HAS_CV2 else im


def _run_rapidocr(image_path: Path, enhanced: bool = True) -> Tuple[str, List[Dict], float]:
    engine = _get_rapid_ocr()
    if engine is None:
        return '', [], 0.0
    inp = _prepare_handwriting_rgb_for_rapidocr(image_path) if enhanced else str(image_path)
    res, _ = engine(inp)
    if not res:
        return '', [], 0.0

    lines_meta = []
    scores = []
    for box, txt, score in res:
        clean_txt = (txt or '').strip()
        if not clean_txt:
            continue
        ys = [pt[1] for pt in box] if box else [0.0]
        top_y = float(min(ys))
        height = float(max(ys) - min(ys)) if len(ys) >= 2 else 16.0
        lines_meta.append({
            'text': clean_txt,
            'y': top_y,
            'height': height,
            'score': float(score or 0.0),
        })
        scores.append(float(score or 0.0))

    lines_meta.sort(key=lambda item: item['y'])
    full_text = '\n'.join(item['text'] for item in lines_meta)
    avg_score = (sum(scores) / len(scores)) if scores else 0.0
    return full_text, lines_meta, avg_score


def extract_text_from_file(file_path: Path, mode: str = 'auto') -> Tuple[str, List[Dict]]:
    ext = file_path.suffix.lower()
    if ext == '.pdf':
        if not HAS_PYPDF:
            return '', []
        try:
            reader = PdfReader(str(file_path))
            chunks = []
            for page in reader.pages[:5]:
                chunks.append(page.extract_text() or '')
            text = '\n'.join(chunks).strip()
            lines_meta = [
                {'text': ln.strip(), 'y': float(i * 20), 'height': 14.0}
                for i, ln in enumerate(text.splitlines())
                if ln.strip()
            ]
            return text, lines_meta
        except Exception:
            return '', []

    if ext in SUPPORTED_IMAGE_EXTS:
        # Handwriting mode: use RapidOCR neural network (PP-OCRv4) on both enhanced & raw, pick best confidence
        if mode == 'handwriting' and HAS_RAPIDOCR:
            enh_text, enh_lines, enh_score = _run_rapidocr(file_path, enhanced=True)
            raw_text, raw_lines, raw_score = _run_rapidocr(file_path, enhanced=False)
            if (len(enh_text) * max(enh_score, 0.1)) >= (len(raw_text) * max(raw_score, 0.1)):
                if enh_text.strip():
                    return enh_text, enh_lines
            if raw_text.strip():
                return raw_text, raw_lines

        # Standard Auto mode: run Windows OCR first; if sparse or low-quality, upgrade with RapidOCR neural network
        gray_bytes, w, h = _prepare_image_for_ocr(file_path)
        text, lines_meta = asyncio.run(_run_winrt_ocr_async(gray_bytes, w, h))

        if HAS_RAPIDOCR:
            # Count readable alphanumeric characters vs gibberish symbols
            alnum_ratio = (sum(c.isalnum() or c.isspace() for c in text) / max(1, len(text))) if text else 0.0
            if len(text.strip()) < 30 or alnum_ratio < 0.85:
                r_text, r_lines, r_score = _run_rapidocr(file_path, enhanced=True)
                if r_text.strip() and (len(r_text.strip()) >= len(text.strip()) * 0.7 or r_score >= 0.75):
                    return r_text, r_lines

        return text, lines_meta

    return '', []


def extract_date_from_text(text: str) -> Optional[str]:
    if not text:
        return None

    # 1. YYYY-MM-DD or YYYY/MM/DD
    m = re.search(r'\b((?:19|20)\d{2})[\/\-](\d{1,2})[\/\-](\d{1,2})\b', text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f'{y:04d}-{mo:02d}-{d:02d}'

    # 2. Month DD, YYYY (e.g. Jan 15, 2026 or January 15 2026)
    m = re.search(
        r'\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|'
        r'aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
        r'\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})\b',
        text, re.IGNORECASE
    )
    if m:
        mo = MONTH_MAP.get(m.group(1).lower()[:3])
        d = int(m.group(2))
        y = int(m.group(3))
        if mo and 1 <= d <= 31:
            return f'{y:04d}-{mo:02d}-{d:02d}'

    # 3. DD Month YYYY (e.g. 15 Jan 2026)
    m = re.search(
        r'\b(\d{1,2})\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|'
        r'aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
        r'\.?,?\s+((?:19|20)\d{2})\b',
        text, re.IGNORECASE
    )
    if m:
        d = int(m.group(1))
        mo = MONTH_MAP.get(m.group(2).lower()[:3])
        y = int(m.group(3))
        if mo and 1 <= d <= 31:
            return f'{y:04d}-{mo:02d}-{d:02d}'

    # 4. MM/DD/YYYY or MM-DD-YYYY or MM/DD/YY
    m = re.search(r'\b(\d{1,2})[\/\-](\d{1,2})[\/\-]((?:19|20)\d{2}|\d{2})\b', text)
    if m:
        mo, d, y_raw = int(m.group(1)), int(m.group(2)), m.group(3)
        y = int(y_raw) if len(y_raw) == 4 else (2000 + int(y_raw) if int(y_raw) < 70 else 1900 + int(y_raw))
        if 1 <= mo <= 12 and 1 <= d <= 31 and 1990 <= y <= 2100:
            return f'{y:04d}-{mo:02d}-{d:02d}'

    return None


def _is_noise_line(line: str) -> bool:
    s = line.strip()
    if len(s) < 3:
        return True
    if re.fullmatch(r'[\d\s\-\/\.\(\)\#\$\%,:]+', s):
        return True
    if re.match(r'^(page\s+\d+|tel|phone|fax|p\.?o\.?\s*box|\d{3}[\-\.\s]\d{3}[\-\.\s]\d{4})', s, re.IGNORECASE):
        return True
    return False


def parse_document_metadata(file_path: Path, text: str, lines_meta: List[Dict]) -> Dict[str, str]:
    lines = [item['text'].strip() for item in lines_meta if item.get('text', '').strip()]
    if not lines and text:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    top_lines = lines[:10]

    # --- 1. Detect Company ---
    company = ''
    # First priority: top lines containing company suffix / known org keyword
    for ln in top_lines:
        if not _is_noise_line(ln) and COMPANY_SUFFIX_RE.search(ln):
            company = ln
            break

    # Second priority: domain name (e.g. www.statefarm.com -> Statefarm)
    if not company:
        dom = DOMAIN_RE.search(text or '')
        if dom:
            cand = dom.group(1).replace('-', ' ').title()
            if len(cand) >= 3:
                company = cand

    # Third priority: largest / topmost meaningful line
    if not company and lines_meta:
        top_candidates = [m for m in lines_meta[:6] if not _is_noise_line(m['text'])]
        if top_candidates:
            # Prefer topmost or tallest font in top region
            best = max(top_candidates[:4], key=lambda item: (item.get('height', 0), -item.get('y', 0)))
            company = best['text']

    company = sanitize_filename(company, max_len=45, fallback='Unsorted Company')

    # --- 2. Detect Header / Document Category ---
    header = ''
    full_lower = (text or '').lower()
    for category, patterns in HEADER_KEYWORDS:
        if any(re.search(pat, full_lower, re.IGNORECASE) for pat in patterns):
            header = category
            break

    if not header:
        # Look for an ALL-CAPS heading line in top 8 lines that isn't the company
        for ln in top_lines:
            if ln.lower() != company.lower() and not _is_noise_line(ln) and len(ln) <= 40:
                if ln.isupper() or ln.istitle():
                    header = ln.title()
                    break

    header = sanitize_filename(header, max_len=35, fallback='General Document')

    # --- 3. Detect Title / Subject ---
    title = ''
    # Explicit RE: / Subject: / Title: / Reference:
    subj_match = re.search(r'(?:^|\n)\s*(?:re|subject|regarding|title|project|description)\s*[:\-]\s*(.+)', text or '', re.IGNORECASE)
    if subj_match:
        title = subj_match.group(1).strip()

    if not title:
        for ln in top_lines:
            if _is_noise_line(ln):
                continue
            if ln.lower() == company.lower() or ln.lower() == header.lower():
                continue
            if re.match(r'^\d+\s+[A-Za-z]', ln):  # street address like "123 Main St"
                continue
            title = ln
            break

    if not title:
        title = file_path.stem

    title = sanitize_filename(title, max_len=55, fallback=sanitize_filename(file_path.stem, max_len=40, fallback='Document'))

    # --- 4. Detect Date ---
    date_str = extract_date_from_text(text)
    date_source = 'OCR'
    if not date_str and file_path.suffix.lower() in SUPPORTED_IMAGE_EXTS:
        date_str = get_exif_date(file_path)
        date_source = 'EXIF'
    if not date_str:
        try:
            mtime = os.path.getmtime(file_path)
            date_str = datetime.fromtimestamp(mtime).strftime('%Y-%m-%d')
            date_source = 'FileDate'
        except Exception:
            date_str = datetime.now().strftime('%Y-%m-%d')
            date_source = 'Today'

    return {
        'company': company,
        'header': header,
        'title': title,
        'date': date_str,
        'year': date_str[:4],
        'date_source': date_source,
        'ocr_text': (text or '').strip()
    }


def run_gemini_vision_ocr(image_path: Path, api_key: str, mode: str = 'handwriting') -> Optional[Dict[str, str]]:
    """Use Gemini 2.5 Flash Vision API for near-human accuracy on handwritten notes & complex papers."""
    key = (api_key or os.environ.get('GEMINI_API_KEY') or '').strip()
    if not key or image_path.suffix.lower() not in SUPPORTED_IMAGE_EXTS:
        return None
    try:
        with Image.open(image_path) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode != 'RGB':
                im = im.convert('RGB')
            max_side = 2048
            w, h = im.size
            if max(w, h) > max_side:
                scale = max_side / float(max(w, h))
                im = im.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format='JPEG', quality=88)
            b64_img = base64.b64encode(buf.getvalue()).decode('ascii')

        prompt = (
            "You are an expert document & handwriting transcriber and proofreader. "
            "Step 1: Carefully read EVERY word in this image — including handwritten notebook pages, cursive, arrows (→), "
            "punctuation, and line breaks. Do NOT skip any lines. "
            "Step 2: Automatically proofread and fix spelling errors and OCR typos (e.g. 'hault' -> 'halt') while keeping the author's wording, arrows (→), and line breaks intact. "
            "Return ONLY valid JSON with these exact keys:\n"
            '{"company": "Company/Author or Handwritten Notes", '
            '"header": "Category like Handwritten Notes, Invoice, Receipt, Letter, Story Draft, etc.", '
            '"title": "Short clean title (e.g. first heading or subject)", '
            '"date": "YYYY-MM-DD if a date is visible on the page, else empty string", '
            '"ocr_text": "Complete proofread transcription preserving line breaks"}'
        )

        payload = {
            'contents': [{
                'parts': [
                    {'text': prompt},
                    {'inline_data': {'mime_type': 'image/jpeg', 'data': b64_img}}
                ]
            }],
            'generationConfig': {
                'temperature': 0.1,
                'responseMimeType': 'application/json'
            }
        }

        url = f'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}'
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST'
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = json.loads(resp.read().decode('utf-8'))

        cand_text = (
            raw.get('candidates', [{}])[0]
            .get('content', {})
            .get('parts', [{}])[0]
            .get('text', '')
        ).strip()
        if not cand_text:
            return None

        # Strip optional markdown code fences if present
        cand_text = re.sub(r'^```(?:json)?\s*|\s*```$', '', cand_text, flags=re.IGNORECASE | re.DOTALL).strip()
        parsed = json.loads(cand_text)
        if not isinstance(parsed, dict):
            return None

        date_val = str(parsed.get('date') or '').strip()
        date_source = 'AI Vision'
        if not re.match(r'^\d{4}-\d{2}-\d{2}$', date_val):
            date_val = get_exif_date(image_path) or datetime.fromtimestamp(os.path.getmtime(image_path)).strftime('%Y-%m-%d')
            date_source = 'FileDate'

        return {
            'company': sanitize_filename(parsed.get('company') or 'Handwritten Notes', max_len=45, fallback='Handwritten Notes'),
            'header': sanitize_filename(parsed.get('header') or 'Handwritten Notes', max_len=35, fallback='Handwritten Notes'),
            'title': sanitize_filename(parsed.get('title') or image_path.stem, max_len=55, fallback='Handwritten Note'),
            'date': date_val,
            'year': date_val[:4],
            'date_source': date_source,
            'ocr_text': str(parsed.get('ocr_text') or '').strip(),
            'ocr_mode': 'gemini_vision'
        }
    except Exception:
        return None


_OCR_COMMON_FIXES = [
    (r'\bHhe\b', 'The'),
    (r'\bhhe\b', 'the'),
    (r'\bHhat\b', 'That'),
    (r'\bhhat\b', 'that'),
    (r'\bHhis\b', 'This'),
    (r'\bhhis\b', 'this'),
    (r'\bTt\'s\b', "It's"),
    (r'\bdoesnt\b', "doesn't"),
    (r'\bDoesnt\b', "Doesn't"),
    (r'\bgiuing\b', 'giving'),
    (r'\bdeserued\b', 'deserved'),
    (r'\bdoun\b', 'down'),
    (r'\bhault\b', 'halt'),
    (r'\bclapboacd\b', 'clapboard'),
    (r'\bCanlas\b', 'Canvas'),
    (r'\bCanuas\b', 'Canvas'),
    (r'\btoweot\b', 'tower'),
    (r'\btowert\b', 'tower'),
    (r'\boarel4\b', 'barely'),
    (r'\boarelu\b', 'barely'),
    (r'\bSmau\b', 'Small'),
    (r'\btoln\b', 'town'),
    (r'\bdoubledecher\b', 'double-decker'),
]


def _match_case(original: str, replacement: str) -> str:
    if not original or not replacement:
        return replacement
    if original.isupper() and len(original) > 1:
        return replacement.upper()
    if original[0].isupper():
        return replacement[0].upper() + replacement[1:]
    return replacement


def _try_split_glued_word(word: str, spell) -> Optional[str]:
    lw = word.lower()
    if len(lw) < 5 or not lw.isalpha():
        return None
    # Try 2-way split into known dictionary words
    for i in range(2, len(lw) - 1):
        left, right = lw[:i], lw[i:]
        if left in spell and right in spell:
            return f'{_match_case(word[:i], left)} {right}'
    # Try 3-way split for short glued phrases like "toahault" or "doesntuseenough"
    if len(lw) >= 7:
        for i in range(2, len(lw) - 3):
            p1 = lw[:i]
            if p1 not in spell:
                continue
            for j in range(i + 1, len(lw) - 1):
                p2, p3 = lw[i:j], lw[j:]
                if p2 in spell and p3 in spell:
                    return f'{_match_case(word[:i], p1)} {p2} {p3}'
    return None


def proofread_ocr_text(text: str, api_key: str = '') -> str:
    """Auto-proofread OCR text for spelling errors and merged words (AI if key provided, else offline SpellChecker)."""
    if not text or not text.strip():
        return text or ''

    # 1. Optional AI proofread when Gemini key is available
    key = (api_key or os.environ.get('GEMINI_API_KEY') or '').strip()
    if key:
        try:
            prompt = (
                "Proofread this OCR-extracted text. Fix spelling errors, OCR letter confusions, and accidentally glued words, "
                "while preserving the exact meaning, arrows (→), and line breaks. Return ONLY the cleaned text with no commentary:\n\n"
                + text
            )
            payload = {
                'contents': [{'parts': [{'text': prompt}]}],
                'generationConfig': {'temperature': 0.1}
            }
            url = f'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}'
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode('utf-8'),
                headers={'Content-Type': 'application/json'},
                method='POST'
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = json.loads(resp.read().decode('utf-8'))
            cleaned = (
                raw.get('candidates', [{}])[0]
                .get('content', {})
                .get('parts', [{}])[0]
                .get('text', '')
            ).strip()
            if cleaned:
                return cleaned
        except Exception:
            pass

    # 2. Offline Proofread Pipeline
    s = text
    # Separate stuck punctuation & arrows
    s = re.sub(r'([a-zA-Z])(:|→)([a-zA-Z])', r'\1\2 \3', s)
    s = re.sub(r'([a-zA-Z])(→)', r'\1 \2', s)
    s = re.sub(r'(→)([a-zA-Z])', r'\1 \2', s)
    # Split obvious camelCase OCR merges like "trainWhined" or "hisGuy"
    s = re.sub(r'([a-z])([A-Z])', r'\1 \2', s)
    # Common handwriting OCR substitutions
    for pat, repl in _OCR_COMMON_FIXES:
        s = re.sub(pat, repl, s)

    spell = _get_spell_checker()
    if spell is None:
        return s

    out_lines = []
    for line in s.splitlines():
        tokens = re.findall(r"[A-Za-z']+|\d+(?:[\/\-.,]\d+)*|[^\w\s]|\s+", line)
        fixed_tokens = []
        for tok in tokens:
            if not tok.isalpha() or len(tok) <= 2:
                fixed_tokens.append(tok)
                continue
            lw = tok.lower()
            if lw in spell:
                fixed_tokens.append(tok)
                continue
            # First try splitting glued words
            split_res = _try_split_glued_word(tok, spell)
            if split_res:
                fixed_tokens.append(split_res)
                continue
            # Otherwise spell-correct
            corr = spell.correction(lw)
            if corr and corr != lw:
                fixed_tokens.append(_match_case(tok, corr))
            else:
                fixed_tokens.append(tok)
        out_lines.append(''.join(fixed_tokens))

    return '\n'.join(out_lines)


def analyze_paper_file(file_path: Path, mode: str = 'auto', api_key: str = '') -> Dict[str, str]:
    effective_key = (api_key or os.environ.get('GEMINI_API_KEY') or '').strip()
    if effective_key and file_path.suffix.lower() in SUPPORTED_IMAGE_EXTS:
        ai_res = run_gemini_vision_ocr(file_path, effective_key, mode=mode)
        if ai_res and ai_res.get('ocr_text'):
            ai_res['source_path'] = str(file_path)
            ai_res['filename'] = file_path.name
            return ai_res

    text, lines_meta = extract_text_from_file(file_path, mode=mode)
    proofread_text = proofread_ocr_text(text, api_key=effective_key)
    meta = parse_document_metadata(file_path, proofread_text or text, lines_meta)
    meta['ocr_text'] = (proofread_text or text or '').strip()
    if mode == 'handwriting':
        if meta.get('header') == 'General Document':
            meta['header'] = 'Handwritten Notes'
        if meta.get('company') == 'Unsorted Company':
            meta['company'] = 'Handwritten Notes'
    meta['ocr_mode'] = mode
    meta['source_path'] = str(file_path)
    meta['filename'] = file_path.name
    return meta
