import asyncio
import base64
import io
import json
import os
import re
import tempfile
import urllib.request
from datetime import datetime, timedelta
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
    ('Invoice', [r'\binvoice\b', r'\binv\s*#', r'\binvoice\s+(?:no|num|number)\b', r'\bremit\s+to\b', r'\bnet\s+(?:15|30|45|60)\b']),
    ('Receipt', [r'\breceipt\b', r'\bpaid\s+in\s+full\b', r'\bchange\s+due\b', r'\bthank\s+you\s+for\s+shopping\b', r'\bcashier\b', r'\bstore\s*#', r'\bauth\s*code\b', r'\bsubtotal\b']),
    ('Utility Bill', [r'\butility\s+bill\b', r'\bkwh\b', r'\btherms?\b', r'\bmeter\s+read(?:ing)?\b', r'\bservice\s+period\b', r'\belectric\s+(?:service|bill|charges)\b', r'\bwater\s+(?:service|bill|sewer)\b', r'\bgas\s+(?:service|bill)\b', r'\btrash\s+service\b', r'\bwireless\s+bill\b']),
    ('Bank & Credit', [r'\bcredit\s+card\b', r'\bchecking\b', r'\bsavings\b', r'\bminimum\s+payment\b', r'\bcredit\s+limit\b', r'\bavailable\s+credit\b', r'\bnew\s+balance\b', r'\bprevious\s+balance\b', r'\bapr\b', r'\brouting\s+number\b']),
    ('Bill & Statement', [r'\bstatement\b', r'\bbilling\s+period\b', r'\baccount\s+summary\b', r'\bpayment\s+due\b', r'\bamount\s+due\b', r'\bbalance\s+due\b', r'\bbilling\s+statement\b']),
    ('Estimate & Quote', [r'\bestimate\b', r'\bquote\b', r'\bquotation\b', r'\bproposal\b', r'\bbid\b', r'\bwork\s+order\b']),
    ('Tax Document', [r'\b1099\b', r'\bw-?2\b', r'\b1040\b', r'\binternal\s+revenue\b', r'\bproperty\s+tax\b', r'\btax\s+bill\b', r'\btax\s+return\b', r'\bassessment\b', r'\bform\s+109[89]\b']),
    ('Insurance', [r'\binsurance\b', r'\bpolicy\s*#', r'\bpolicy\s+number\b', r'\bclaim\s*#', r'\bcoverage\b', r'\bdeclaration\b', r'\bdeductible\b', r'\bpremium\b']),
    ('Permit & Inspection', [r'\bpermit\b', r'\binspection\b', r'\bbuilding\s+department\b', r'\bcode\s+compliance\b', r'\bzoning\b', r'\bcertificate\s+of\s+occupancy\b']),
    ('Property & Mortgage', [r'\bmortgage\b', r'\bescrow\b', r'\bhoa\b', r'\bhomeowners\s+association\b', r'\bclosing\s+disclosure\b', r'\bappraisal\b', r'\bproperty\s+management\b', r'\brent\s+receipt\b']),
    ('Medical', [r'\bpatient\b', r'\bmedical\b', r'\bclinic\b', r'\bhospital\b', r'\bdiagnosis\b', r'\bprescription\b', r'\bpharmacy\b', r'\bexplanation\s+of\s+benefits\b', r'\bcopay\b']),
    ('Contract & Legal', [r'\bagreement\b', r'\bcontract\b', r'\blease\b', r'\bdeed\b', r'\bnotary\b', r'\bterms\s+and\s+conditions\b', r'\bwaiver\b', r'\blien\b']),
    ('Warranty & Manual', [r'\bwarranty\b', r'\bmanual\b', r'\bowner.?s\s+guide\b', r'\bserial\s+number\b', r'\bmodel\s+number\b']),
    ('Notice & Letter', [r'\bnotice\b', r'\bdear\s+', r'\bimportant\s+information\b', r'\baction\s+required\b', r'\bofficial\b']),
]

KNOWN_VENDORS = [
    (r'\b(?:the\s+)?home\s+depot\b', 'The Home Depot'),
    (r'\blowe.?s\b', "Lowe's"),
    (r'\bmenards\b', 'Menards'),
    (r'\bace\s+hardware\b', 'Ace Hardware'),
    (r'\bharbor\s+freight\b', 'Harbor Freight'),
    (r'\bsherwin[\-\s]?williams\b', 'Sherwin-Williams'),
    (r'\bbenjamin\s+moore\b', 'Benjamin Moore'),
    (r'\btractor\s+supply\b', 'Tractor Supply'),
    (r'\b84\s+lumber\b', '84 Lumber'),
    (r'\bferguson\b', 'Ferguson'),
    (r'\bcostco\b', 'Costco'),
    (r'\bsam.?s\s+club\b', "Sam's Club"),
    (r'\bwal[\-\s]?mart\b', 'Walmart'),
    (r'\bamazon(?:\.com)?\b', 'Amazon'),
    (r'\btarget\b', 'Target'),
    (r'\bbest\s+buy\b', 'Best Buy'),
    (r'\bikea\b', 'IKEA'),
    (r'\bwayfair\b', 'Wayfair'),
    (r'\bstate\s+farm\b', 'State Farm'),
    (r'\bgeico\b', 'GEICO'),
    (r'\bprogressive\b', 'Progressive'),
    (r'\ballstate\b', 'Allstate'),
    (r'\busaa\b', 'USAA'),
    (r'\bliberty\s+mutual\b', 'Liberty Mutual'),
    (r'\bfarmers\s+insurance\b', 'Farmers Insurance'),
    (r'\btravelers\b', 'Travelers'),
    (r'\bnationwide\b', 'Nationwide'),
    (r'\bchase\b', 'Chase'),
    (r'\bwells\s+fargo\b', 'Wells Fargo'),
    (r'\bbank\s+of\s+america\b', 'Bank of America'),
    (r'\bcitibank\b|\bciti\s+cards?\b', 'Citibank'),
    (r'\bcapital\s+one\b', 'Capital One'),
    (r'\bamerican\s+express\b|\bamex\b', 'American Express'),
    (r'\bdiscover\b', 'Discover'),
    (r'\bu\.?s\.?\s+bank\b', 'US Bank'),
    (r'\bpnc\s+bank\b', 'PNC Bank'),
    (r'\bverizon\b', 'Verizon'),
    (r'\bat&t\b|\batt\.com\b', 'AT&T'),
    (r'\bt[\-\s]?mobile\b', 'T-Mobile'),
    (r'\bxfinity\b|\bcomcast\b', 'Comcast Xfinity'),
    (r'\bspectrum\b', 'Spectrum'),
    (r'\bcox\s+communications\b', 'Cox'),
    (r'\bduke\s+energy\b', 'Duke Energy'),
    (r'\bpg&e\b|\bpacific\s+gas\b', 'PG&E'),
    (r'\bcon\s*edison\b', 'Con Edison'),
    (r'\bdominion\s+energy\b', 'Dominion Energy'),
    (r'\bexelon\b|\bcomed\b', 'ComEd'),
    (r'\binternal\s+revenue\s+service\b|\birs\b', 'IRS'),
    (r'\bu\.?s\.?\s+postal\s+service\b|\busps\b', 'USPS'),
    (r'\bfedex\b', 'FedEx'),
    (r'\bups\s+store\b|\bunited\s+parcel\b', 'UPS'),
    (r'\bkaiser\s+permanente\b', 'Kaiser Permanente'),
    (r'\bblue\s*cross\b', 'Blue Cross Blue Shield'),
    (r'\bunited\s*healthcare\b', 'UnitedHealthcare'),
    (r'\baetna\b', 'Aetna'),
    (r'\bcigna\b', 'Cigna'),
    (r'\bcvs\s+pharmacy\b|\bcvs\b', 'CVS'),
    (r'\bwalgreens\b', 'Walgreens'),
    (r'\bautozone\b', 'AutoZone'),
    (r'\bo.?reilly\s+auto\b', "O'Reilly Auto Parts"),
    (r'\badvance\s+auto\b', 'Advance Auto Parts'),
]

COMPANY_SUFFIX_RE = re.compile(
    r'\b(llc|l\.l\.c\.|inc\.?|incorporated|corp\.?|corporation|co\.|company|ltd\.?|limited|'
    r'bank|credit\s+union|insurance|electric|power|water|gas|energy|utilities|telecom|wireless|'
    r'supply|hardware|lumber|plumbing|heating|hvac|cooling|roofing|construction|builders|contracting|'
    r'contractors|remodeling|renovation|painting|flooring|landscaping|concrete|masonry|electrical|'
    r'clinic|hospital|medical|health|pharmacy|dental|county|city\s+of|state\s+of|department\s+of|'
    r'treasury|municipality|services|solutions|enterprises|group|associates|partners)\b',
    re.IGNORECASE
)

DOMAIN_RE = re.compile(r'(?:https?://|www\.|@)([a-zA-Z0-9-]{3,})\.(?:com|org|gov|net|edu|us)\b', re.IGNORECASE)
GENERIC_EMAIL_DOMAINS = {'gmail', 'yahoo', 'outlook', 'hotmail', 'icloud', 'aol', 'live', 'msn', 'protonmail', 'me', 'mail', 'comcast', 'sbcglobal'}

NON_COMPANY_HEADERS = {
    'invoice', 'receipt', 'statement', 'billing statement', 'utility bill', 'bill',
    'estimate', 'quote', 'proposal', 'work order', 'order', 'confirmation',
    'bill to', 'ship to', 'sold to', 'remit to', 'pay to', 'customer', 'client',
    'account', 'account summary', 'billing summary', 'service address', 'payment',
    'payment due', 'amount due', 'total', 'subtotal', 'date', 'page', 'thank you',
    'confidential', 'copy', 'original', 'duplicate', 'paid', 'unpaid', 'past due',
    'notice', 'important notice', 'tax invoice', 'sales receipt', 'customer copy',
    'merchant copy', 'packing slip', 'delivery note', 'summary', 'details', 'description',
}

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


def _validate_ymd(y: int, mo: int, d: int) -> Optional[str]:
    if not (1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return None
    try:
        datetime(y, mo, d)
        return f'{y:04d}-{mo:02d}-{d:02d}'
    except ValueError:
        return None


def _find_all_dates_in_text(text: str) -> List[Tuple[int, str]]:
    """Return list of (char_offset, YYYY-MM-DD) for all valid dates found in text, sorted by position."""
    if not text:
        return []
    found: List[Tuple[int, str]] = []
    seen_spans: List[Tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in seen_spans)

    # 1. YYYY-MM-DD or YYYY/MM/DD or YYYY.MM.DD
    for m in re.finditer(r'\b((?:19|20)\d{2})[\/\-\.](\d{1,2})[\/\-\.](\d{1,2})\b', text):
        if _overlaps(m.start(), m.end()):
            continue
        iso = _validate_ymd(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if iso:
            seen_spans.append((m.start(), m.end()))
            found.append((m.start(), iso))

    # 2. Month DD, YYYY (e.g. Jan 15, 2026 or December 15 2026)
    for m in re.finditer(
        r'\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|'
        r'aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
        r'\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})\b',
        text, re.IGNORECASE
    ):
        if _overlaps(m.start(), m.end()):
            continue
        mo = MONTH_MAP.get(m.group(1).lower()[:3])
        iso = _validate_ymd(int(m.group(3)), mo or 0, int(m.group(2)))
        if iso:
            seen_spans.append((m.start(), m.end()))
            found.append((m.start(), iso))

    # 3. DD Month YYYY (e.g. 15 Jan 2026)
    for m in re.finditer(
        r'\b(\d{1,2})\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|'
        r'aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
        r'\.?,?\s+((?:19|20)\d{2})\b',
        text, re.IGNORECASE
    ):
        if _overlaps(m.start(), m.end()):
            continue
        mo = MONTH_MAP.get(m.group(2).lower()[:3])
        iso = _validate_ymd(int(m.group(3)), mo or 0, int(m.group(1)))
        if iso:
            seen_spans.append((m.start(), m.end()))
            found.append((m.start(), iso))

    # 4. MM/DD/YYYY or MM-DD-YYYY or MM.DD.YYYY or MM/DD/YY
    for m in re.finditer(r'\b(\d{1,2})[\/\-\.](\d{1,2})[\/\-\.]((?:19|20)\d{2}|\d{2})\b', text):
        if _overlaps(m.start(), m.end()):
            continue
        mo, d, y_raw = int(m.group(1)), int(m.group(2)), m.group(3)
        y = int(y_raw) if len(y_raw) == 4 else (2000 + int(y_raw) if int(y_raw) < 70 else 1900 + int(y_raw))
        iso = _validate_ymd(y, mo, d)
        if iso:
            seen_spans.append((m.start(), m.end()))
            found.append((m.start(), iso))

    found.sort(key=lambda x: x[0])
    return found


def extract_date_from_text(text: str) -> Optional[str]:
    """Extract the first valid date in text (in reading order)."""
    dates = _find_all_dates_in_text(text)
    return dates[0][1] if dates else None


def extract_document_date_from_text(text: str, due_date: str = '') -> Optional[str]:
    """Extract the primary document date (statement/invoice/receipt date), avoiding due dates & DOBs."""
    if not text:
        return None

    # 1. Explicitly labeled document dates (same line OR next line)
    doc_date_label_re = re.compile(
        r'(?:statement\s+date|invoice\s+date|bill(?:ing)?\s+date|order\s+date|receipt\s+date|'
        r'transaction\s+date|purchase\s+date|service\s+date|issue\s+date|date\s+issued|'
        r'date\s+of\s+service|check\s+date|closing\s+date|dated|(?<!due\s)(?<!pay\s)(?<!birth\s)\bdate)\s*[:\-#]?\s*([^\n]{0,45})',
        re.IGNORECASE
    )
    lines = text.splitlines()
    for idx, ln in enumerate(lines):
        low = ln.lower()
        # Skip lines explicitly about due date, expiration, or birth date
        if any(skip in low for skip in ('due date', 'payment due', 'pay by', 'due by', 'expir', 'dob', 'birth')):
            continue
        m = doc_date_label_re.search(ln)
        if m:
            d = extract_date_from_text(m.group(1))
            if d:
                return d
            # Check next line if label was a column header (e.g., "STATEMENT DATE\n12/01/2026")
            if idx + 1 < len(lines):
                d_next = extract_date_from_text(lines[idx + 1])
                if d_next and d_next != due_date:
                    return d_next

    # 2. First date in reading order that is NOT on a due/expiration/birth line
    for ln in lines:
        low = ln.lower()
        if any(skip in low for skip in ('due date', 'payment due', 'pay by', 'due by', 'due on', 'expir', 'dob', 'birth')):
            continue
        d = extract_date_from_text(ln)
        if d and (not due_date or d != due_date):
            return d

    # 3. Last resort: any date in text
    return extract_date_from_text(text)


def _parse_money_token(raw: str) -> Optional[float]:
    try:
        val = float(raw.replace(',', '').strip())
        if 0.0 < val < 10_000_000.0:
            return val
    except Exception:
        pass
    return None


def extract_amount_from_text(text: str) -> str:
    """Extract primary total/amount due dollar figure using tiered label priority + next-line support."""
    if not text:
        return ''

    money_pat = r'(?:[\$S]\s*)?(\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+\.\d{2})'
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    # Tier 1: Highest-confidence payment/total labels (same line or next line)
    tier1_re = re.compile(
        r'\b(?:total\s+amount\s+due|current\s+amount\s+due|total\s+balance\s+due|amount\s+due|'
        r'total\s+due|balance\s+due|pay\s+this\s+amount|please\s+pay|grand\s+total|'
        r'invoice\s+total|sale\s+total|net\s+total|total\s+charged|amount\s+paid|total\s+paid)\b',
        re.IGNORECASE
    )
    # Tier 2: General totals (excluding subtotal, tax, savings, previous balance, credit limit)
    tier2_re = re.compile(
        r'\b(?:new\s+balance|statement\s+balance|total\s+charges|total\s+amount|order\s+total|total)\b',
        re.IGNORECASE
    )
    tier2_exclude_re = re.compile(
        r'\b(?:sub[\-\s]?total|sales?\s+tax|total\s+tax|tax\s+total|total\s+savings|total\s+discount|'
        r'total\s+payments?|previous\s+balance|prior\s+balance|credit\s+limit|available\s+credit|'
        r'minimum\s+payment|min\.?\s+payment|total\s+items|total\s+qty|total\s+units|total\s+hours)\b',
        re.IGNORECASE
    )
    tier3_re = re.compile(r'\bsub[\-\s]?total\b', re.IGNORECASE)

    def _scan_tier(pattern, exclude_pattern=None) -> List[float]:
        found_vals: List[float] = []
        for idx, ln in enumerate(lines):
            if exclude_pattern and exclude_pattern.search(ln):
                continue
            m = pattern.search(ln)
            if not m:
                continue
            # Look after the label on the same line first
            after = ln[m.end():]
            m_amt = re.search(money_pat, after)
            if m_amt:
                val = _parse_money_token(m_amt.group(1))
                if val is not None:
                    found_vals.append(val)
                    continue
            # Also check if dollar amount appears right before the label on the same line
            before = ln[:m.start()]
            m_before = re.search(r'\$\s*(\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+\.\d{2})', before)
            if m_before:
                val = _parse_money_token(m_before.group(1))
                if val is not None:
                    found_vals.append(val)
                    continue
            # Check next line (table header style: "AMOUNT DUE\n$284.50")
            if idx + 1 < len(lines):
                next_ln = lines[idx + 1]
                m_next = re.match(r'^[\$S]?\s*(\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+\.\d{2})\b', next_ln)
                if m_next:
                    val = _parse_money_token(m_next.group(1))
                    if val is not None:
                        found_vals.append(val)
        return found_vals

    t1 = _scan_tier(tier1_re)
    if t1:
        # Prefer the last Tier 1 match (bottom summary box)
        return f'{t1[-1]:.2f}'

    t2 = _scan_tier(tier2_re, exclude_pattern=tier2_exclude_re)
    if t2:
        return f'{t2[-1]:.2f}'

    t3 = _scan_tier(tier3_re)
    if t3:
        return f'{t3[-1]:.2f}'

    # Tier 4 Fallback: largest explicit $ amount excluding credit limits / coverage limits
    fallback_exclude = re.compile(
        r'\b(?:credit\s+limit|available\s+credit|coverage|deductible|liability|policy\s+limit|annual\s+limit)\b',
        re.IGNORECASE
    )
    dollar_re = re.compile(r'\$\s*(\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+\.\d{2})')
    d_vals: List[float] = []
    for ln in lines:
        if fallback_exclude.search(ln):
            continue
        for raw in dollar_re.findall(ln):
            val = _parse_money_token(raw)
            if val is not None:
                d_vals.append(val)
    if d_vals:
        return f'{max(d_vals):.2f}'
    return ''


def extract_due_date_from_text(text: str, doc_date: str = '') -> str:
    """Extract payment due date (YYYY-MM-DD) from same-line labels, next-line headers, or Net-N terms."""
    if not text:
        return ''
    lines = text.splitlines()
    due_label_re = re.compile(
        r'\b(?:payment\s+due\s+date|payment\s+due|due\s+date|pay\s+by|due\s+by|due\s+on|'
        r'please\s+pay\s+(?:on\s+or\s+)?by|please\s+pay\s+before|autopay\s+date|draft\s+date)\b',
        re.IGNORECASE
    )
    for idx, ln in enumerate(lines):
        m = due_label_re.search(ln)
        if not m:
            continue
        # Same line after label
        found = extract_date_from_text(ln[m.end():])
        if found:
            return found
        # Same line anywhere
        found_any = extract_date_from_text(ln)
        if found_any:
            return found_any
        # Next line (e.g., "PAYMENT DUE DATE\n12/15/2026")
        if idx + 1 < len(lines):
            found_next = extract_date_from_text(lines[idx + 1])
            if found_next:
                return found_next

    # Payment terms calculation (e.g. "Net 30", "Due within 15 days") when document date is known
    if doc_date:
        terms_m = re.search(
            r'\b(?:net\s+(\d{1,3})|due\s+(?:within|in)\s+(\d{1,3})\s+days?)\b',
            text, re.IGNORECASE
        )
        if terms_m:
            try:
                days = int(terms_m.group(1) or terms_m.group(2))
                if 1 <= days <= 180:
                    base_dt = datetime.strptime(doc_date, '%Y-%m-%d')
                    return (base_dt + timedelta(days=days)).strftime('%Y-%m-%d')
            except Exception:
                pass
    return ''


def _is_noise_line(line: str) -> bool:
    s = line.strip()
    if len(s) < 3:
        return True
    if re.fullmatch(r'[\d\s\-\/\.\(\)\#\$\%,:]+', s):
        return True
    if re.match(r'^(page\s+\d+|tel|phone|fax|p\.?o\.?\s*box|\d{3}[\-\.\s]\d{3}[\-\.\s]\d{4})', s, re.IGNORECASE):
        return True
    # City, ST ZIP line (e.g. "Austin, TX 78701")
    if re.match(r'^[A-Za-z\s\.]+,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?$', s):
        return True
    return False


def _is_address_or_label_line(line: str) -> bool:
    s = line.strip()
    low = s.lower()
    if re.match(r'^\d+\s+[A-Za-z]', s):  # street address like "123 Main St"
        return True
    if re.match(r'^(?:bill\s+to|ship\s+to|sold\s+to|remit\s+to|pay\s+to|service\s+address|billing\s+address|'
                r'account\s*(?:#|no|num|number|summary)?|customer\s*(?:id|#|no|name)?|member\s*(?:id|#)?|'
                r'phone|tel|fax|email|website|www\.|http|date|statement\s+date|invoice\s+date|due\s+date|'
                r'payment\s+due|amount\s+due|balance\s+due|total\s+due|credit\s+limit|available\s+credit|'
                r'previous\s+balance|new\s+balance|minimum\s+payment|sub[\-\s]?total|sales?\s+tax|total\b|'
                r'thank\s+you|please\s+retain|keep\s+this\s+receipt|have\s+a\s+nice\s+day)\b', low):
        return True
    if '@' in s or 'http://' in low or 'https://' in low or 'www.' in low:
        return True
    return False


def _clean_company_candidate(raw: str) -> str:
    s = raw.strip()
    # Strip trailing invoice/order/account/phone/date/store junk on the same line
    s = re.split(
        r'\s+(?:invoice|receipt|statement|account|acct|order|store\s*#|tel|phone|fax|www\.|http|\(\d{3}\)|\d{3}[\-\.]\d{3}[\-\.]\d{4})',
        s, maxsplit=1, flags=re.IGNORECASE
    )[0].strip(' -:|•,')
    # Strip leading "From:" / "Vendor:" / "Merchant:"
    s = re.sub(r'^(?:from|vendor|merchant|company|payee|billed\s+by)\s*[:\-]\s*', '', s, flags=re.IGNORECASE).strip()
    return s


def _is_generic_header_phrase(s: str) -> bool:
    norm = re.sub(r'[^a-z\s]', '', s.lower()).strip()
    norm = re.sub(r'\s+', ' ', norm)
    return norm in NON_COMPANY_HEADERS or len(norm) < 2


def parse_document_metadata(file_path: Path, text: str, lines_meta: List[Dict]) -> Dict[str, str]:
    # Prefer proofread text lines (more accurate spelling) while keeping lines_meta for visual font-height hints
    text_lines = [ln.strip() for ln in (text or '').splitlines() if ln.strip()]
    meta_lines = [item['text'].strip() for item in (lines_meta or []) if item.get('text', '').strip()]
    lines = text_lines if text_lines else meta_lines
    top_lines = lines[:12]
    top_text = '\n'.join(lines[:6]).lower()
    full_lower = (text or '').lower()

    # --- 1. Detect Company ---
    company = ''

    # Priority 1: Known major household/renovation/utility/bank/insurance/retail vendors
    top_blob = '\n'.join(top_lines)
    for pat, canonical in KNOWN_VENDORS:
        if re.search(pat, top_blob, re.IGNORECASE):
            company = canonical
            break
    if not company:
        for pat, canonical in KNOWN_VENDORS:
            if re.search(pat, text or '', re.IGNORECASE):
                company = canonical
                break

    # Priority 2: Top lines containing a business/org suffix (LLC, Inc, Electric, Plumbing, Roofing, etc.)
    if not company:
        for ln in top_lines:
            if _is_noise_line(ln) or _is_address_or_label_line(ln):
                continue
            if COMPANY_SUFFIX_RE.search(ln):
                cand = _clean_company_candidate(ln)
                if cand and not _is_generic_header_phrase(cand):
                    company = cand
                    break

    # Priority 3: Website or business email domain (skip generic gmail/yahoo/outlook)
    if not company:
        for dom in DOMAIN_RE.finditer(text or ''):
            raw_dom = dom.group(1).lower()
            if raw_dom in GENERIC_EMAIL_DOMAINS:
                continue
            cand = raw_dom.replace('-', ' ').title()
            if len(cand) >= 3:
                company = cand
                break

    # Priority 4: Tallest / topmost meaningful non-header, non-address line in top region
    if not company and lines_meta:
        top_candidates = [
            m for m in lines_meta[:8]
            if not _is_noise_line(m['text'])
            and not _is_address_or_label_line(m['text'])
            and not _is_generic_header_phrase(_clean_company_candidate(m['text']))
        ]
        if top_candidates:
            best = max(top_candidates[:5], key=lambda item: (item.get('height', 0), -item.get('y', 0)))
            company = _clean_company_candidate(best['text'])

    if not company:
        for ln in top_lines[:5]:
            cand = _clean_company_candidate(ln)
            if cand and not _is_noise_line(cand) and not _is_address_or_label_line(cand) and not _is_generic_header_phrase(cand):
                company = cand
                break

    company = sanitize_filename(company, max_len=45, fallback='Unsorted Company')

    # --- 2. Detect Header / Document Category (Weighted Scoring) ---
    header = ''
    best_cat = ''
    best_score = 0
    for category, patterns in HEADER_KEYWORDS:
        score = 0
        for pat in patterns:
            if re.search(pat, top_text, re.IGNORECASE):
                score += 3  # Strong signal when keyword appears in top header region
            elif re.search(pat, full_lower, re.IGNORECASE):
                score += 1
        if score > best_score:
            best_score = score
            best_cat = category
    if best_cat:
        header = best_cat

    if not header:
        for ln in top_lines[:8]:
            if ln.lower() != company.lower() and not _is_noise_line(ln) and not _is_address_or_label_line(ln) and len(ln) <= 40:
                if ln.isupper() or ln.istitle():
                    header = ln.title()
                    break

    header = sanitize_filename(header, max_len=35, fallback='General Document')

    # --- 3. Detect Dollar Amount, Due Date, and Document Date ---
    amount_str = extract_amount_from_text(text)
    due_date_str = extract_due_date_from_text(text)
    date_str = extract_document_date_from_text(text, due_date=due_date_str)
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

    # Re-check due date using Net-N terms now that we have the document date
    if not due_date_str and date_str:
        due_date_str = extract_due_date_from_text(text, doc_date=date_str)

    # --- 4. Detect Title / Subject ---
    title = ''
    # Priority 1: Explicit Subject / RE / Project / Job / Service / Work Description
    subj_match = re.search(
        r'(?:^|\n)\s*(?:re|subject|regarding|title|project|job\s+name|work\s+description|description|service)\s*[:\-]\s*(.+)',
        text or '', re.IGNORECASE
    )
    if subj_match:
        cand_subj = subj_match.group(1).strip()
        if cand_subj and not _is_noise_line(cand_subj):
            title = cand_subj

    # Priority 2: Reference identifier (Invoice #12345, Order #, Policy #, Permit #, Claim #, Estimate #)
    ref_match = re.search(
        r'\b((?:invoice|inv|order|receipt|estimate|quote|policy|claim|permit|confirmation|work\s+order)\s*(?:#|no\.?|num\.?|number)\s*[A-Za-z0-9\-]{2,20})',
        text or '', re.IGNORECASE
    )
    ref_label = re.sub(r'\s+', ' ', ref_match.group(1)).strip() if ref_match else ''

    if title and ref_label and ref_label.lower() not in title.lower() and len(ref_label) + len(title) <= 50:
        title = f'{ref_label} - {title}'
    elif not title and ref_label:
        title = ref_label

    # Priority 3: First clean descriptive line in top 14 lines
    if not title:
        for ln in lines[:14]:
            if _is_noise_line(ln) or _is_address_or_label_line(ln):
                continue
            low_ln = ln.lower()
            if low_ln == company.lower() or low_ln == header.lower() or _is_generic_header_phrase(ln):
                continue
            if company.lower() in low_ln and (len(ln) <= len(company) + 16 or 'store' in low_ln or 'branch' in low_ln):
                continue
            # Skip bare price-item lines like "2x4x8 STUD LUMBER 45.00" when we're on a receipt
            if header == 'Receipt' and re.search(r'\d+\.\d{2}\s*$', ln):
                continue
            title = ln
            break

    # Priority 4: Clean synthesized title (avoid ugly tmp/phone_scan/IMG_ camera stems)
    if not title:
        stem = file_path.stem
        is_generic_stem = bool(re.match(r'^(?:tmp|phone_scan|img|dsc|pxl|screenshot|capture|scan|photo|image|document)[_\-\d]*', stem, re.IGNORECASE))
        if not is_generic_stem and len(stem) >= 3:
            title = stem
        elif header != 'General Document' and amount_str:
            title = f'{header} - ${amount_str}'
        elif header != 'General Document':
            title = f'{header} ({date_str})'
        else:
            title = stem or 'Document'

    title = sanitize_filename(title, max_len=55, fallback=sanitize_filename(file_path.stem, max_len=40, fallback='Document'))

    return {
        'company': company,
        'header': header,
        'title': title,
        'date': date_str,
        'year': date_str[:4],
        'date_source': date_source,
        'amount': amount_str,
        'due_date': due_date_str,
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
            '"amount": "Total dollar amount as plain number like 1425.00 if visible, else empty string", '
            '"due_date": "YYYY-MM-DD payment due date if visible, else empty string", '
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
            'amount': str(parsed.get('amount') or '').replace('$', '').replace(',', '').strip() or extract_amount_from_text(str(parsed.get('ocr_text') or '')),
            'due_date': str(parsed.get('due_date') or '').strip() or extract_due_date_from_text(str(parsed.get('ocr_text') or '')),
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


def _order_quad_points(pts):
    rect = np.zeros((4, 2), dtype='float32')
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]   # top-left
    rect[2] = pts[np.argmax(s)]   # bottom-right
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]  # top-right
    rect[3] = pts[np.argmax(diff)]  # bottom-left
    return rect


def autocrop_document_dataurl(data_url: str) -> Dict[str, object]:
    """Detect paper 4-corner boundary, perspective-flatten, and brighten like CamScanner."""
    raw_b64 = data_url.split(',', 1)[1] if ',' in data_url else data_url
    img_bytes = base64.b64decode(raw_b64)
    with Image.open(io.BytesIO(img_bytes)) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode != 'RGB':
            im = im.convert('RGB')
        orig_arr = np.array(im) if HAS_CV2 else None

    cropped_quad = False
    if HAS_CV2 and orig_arr is not None:
        h, w = orig_arr.shape[:2]
        ratio = h / 700.0 if h > 700 else 1.0
        small_w = max(1, int(w / ratio))
        small_h = max(1, int(h / ratio))
        small = cv2.resize(orig_arr, (small_w, small_h))

        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        edged = cv2.Canny(blurred, 40, 150)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
        edged = cv2.dilate(edged, kernel, iterations=1)

        contours, _ = cv2.findContours(edged, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        contours = sorted(contours, key=cv2.contourArea, reverse=True)[:8]

        doc_quad = None
        min_area = (small_w * small_h) * 0.18
        for c in contours:
            area = cv2.contourArea(c)
            if area < min_area:
                continue
            peri = cv2.arcLength(c, True)
            approx = cv2.approxPolyDP(c, 0.02 * peri, True)
            if len(approx) == 4:
                doc_quad = approx.reshape(4, 2).astype('float32') * ratio
                break

        if doc_quad is not None:
            rect = _order_quad_points(doc_quad)
            (tl, tr, br, bl) = rect
            width_a = float(np.linalg.norm(br - bl))
            width_b = float(np.linalg.norm(tr - tl))
            max_w = max(int(width_a), int(width_b), 200)
            height_a = float(np.linalg.norm(tr - br))
            height_b = float(np.linalg.norm(tl - bl))
            max_h = max(int(height_a), int(height_b), 200)

            dst = np.array([
                [0, 0],
                [max_w - 1, 0],
                [max_w - 1, max_h - 1],
                [0, max_h - 1]
            ], dtype='float32')
            M = cv2.getPerspectiveTransform(rect, dst)
            warped = cv2.warpPerspective(orig_arr, M, (max_w, max_h))
            cropped_quad = True
        else:
            warped = orig_arr

        # Gentle scan-brightening (LAB CLAHE + mild sharpening)
        lab = cv2.cvtColor(warped, cv2.COLOR_RGB2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        l_ch = clahe.apply(l_ch)
        bright = cv2.cvtColor(cv2.merge((l_ch, a_ch, b_ch)), cv2.COLOR_LAB2RGB)
        blur = cv2.GaussianBlur(bright, (0, 0), sigmaX=1.0)
        sharp = cv2.addWeighted(bright, 1.25, blur, -0.25, 0)
        out_im = Image.fromarray(sharp, mode='RGB')
    else:
        with Image.open(io.BytesIO(img_bytes)) as im2:
            out_im = ImageOps.autocontrast(ImageOps.exif_transpose(im2).convert('RGB'))

    out_buf = io.BytesIO()
    out_im.save(out_buf, format='JPEG', quality=90)
    out_b64 = 'data:image/jpeg;base64,' + base64.b64encode(out_buf.getvalue()).decode('ascii')
    return {'success': True, 'dataUrl': out_b64, 'cropped': cropped_quad}


def build_multipage_pdf_dataurl(page_dataurls: List[str]) -> Dict[str, object]:
    """Combine 1 or more image dataURLs into a real multi-page PDF dataURL."""
    pil_pages = []
    for durl in page_dataurls:
        if not durl or not isinstance(durl, str):
            continue
        raw_b64 = durl.split(',', 1)[1] if ',' in durl else durl
        try:
            raw_bytes = base64.b64decode(raw_b64)
            im = Image.open(io.BytesIO(raw_bytes))
            im = ImageOps.exif_transpose(im)
            if im.mode != 'RGB':
                im = im.convert('RGB')
            # Normalize huge camera dimensions slightly so PDF stays crisp & compact
            max_side = 2200
            w, h = im.size
            if max(w, h) > max_side:
                scale = max_side / float(max(w, h))
                im = im.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
            pil_pages.append(im)
        except Exception:
            continue

    if not pil_pages:
        return {'success': False, 'error': 'No valid image pages provided for PDF.'}

    pdf_buf = io.BytesIO()
    pil_pages[0].save(
        pdf_buf,
        format='PDF',
        resolution=150.0,
        save_all=True,
        append_images=pil_pages[1:]
    )
    pdf_b64 = 'data:application/pdf;base64,' + base64.b64encode(pdf_buf.getvalue()).decode('ascii')
    return {'success': True, 'dataUrl': pdf_b64, 'pageCount': len(pil_pages), 'sizeBytes': len(pdf_buf.getvalue())}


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
