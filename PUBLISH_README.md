# HouseSimulator — Publish Release Package

This folder (`publish_release/`) is a clean, self-contained copy of the live website and backend OCR server with all recent updates included (no `.exe` builds, backups, caches, or local save files).

## Summary of All Updates Included

1. **Custom Button Menu (Projects & Tasks Settings)**
   - Moveable (drag `⋮⋮` or `▲`/`▼`), hideable (with collapsible **Hide Controls Sub-Menu**), and inline-renameable controls across Folder, Sub-Folder, Nested Task, and Top Controls.
   - Unified default control order: **Folder/Task → Edit → Delete → Copy → Move → Link**.
   - **2 Core 4 Presets**: `☑️ Core 4: Hide (Checked)` and `👁️ Core 4: Show (Unchecked)` (also auto-hiding the `▲`/`▼`/`👁️` card buttons).
   - **Reset to Default** unchecks everything and unhides all controls; all checked/unchecked, hidden/unhidden, order, and font-size states save automatically.
   - Horizontally stretchable settings window (left/right edge handles + corner resize) and direct text/control sizing from **12px to 36px** (20px+ presets).

2. **Main Project Switcher (`▾ PROJECTS & TASKS`) & Decluttered Sidebar**
   - Click **`▾ PROJECTS & TASKS`** to switch entire Main Projects (e.g. **🏠 House Renovation**, **📄 Paperwork & Admin**, or create/rename/delete custom Main Projects).
   - Tucked **Move Window**, **Undo/Redo**, **Theme**, **Width**, **Text Size**, and **Folder Colors** neatly inside the Switch Main Project dropdown; simplified Expand/Collapse All to compact **`▼` / `▲`** arrows.
   - Removed inline blue color circles, mini `🎨` buttons, purple `🎨 THEME` buttons, and `+X Hidden` badges.

3. **Renovations Tab Cleanup, `🎛️ BTNCRTLS`, Inline Editing & Collapsible LOG**
   - Added floating, moveable, stretchable **`🎛️ BTNCRTLS`** menu with individual ON/OFF toggles and **Switch All ON / Switch All OFF** presets (saved automatically).
   - Removed purple `↳ Sub-task of:` badges, `+$ ARV` tag, and blue room tags; simplified Subtask Group headers to `⋮⋮ Drag`, `▼`, and `•••`.
   - Double-click inline editing on Hero Header, Task Titles, and Nested Notes (with single-click expand debounce so double-click edits cleanly).
   - Collapsible **LOG** panel that shrinks to a slim vertical **`LOG`** tab on the right edge.

4. **Web-Based Document Management Software (`📄 Documents (DMS)` Tab)**
   - **Multi-Source Capture**: Drag & drop phone/camera photos & PDFs, **📁 Import Whole Folder**, **🖥️ PC Screen Snapshot**, **📋 Clipboard Paste (`Win+Shift+S` → `Ctrl+V`)**, **📷 Webcam Capture**, and **📱 Phone Wi-Fi Scanner** (`mobile-scan.html` via QR code).
   - **📱 Phone Wi-Fi Rapid-Fire Queue Scanner (`mobile-scan.html`)**: Snap multiple documents back-to-back into an on-phone queue with background Auto-Crop, OCR, Auto-Proofreading, and selectable UI themes (Midnight Blue, Emerald, Sunset, Paper Light, Cyber Violet).
   - **Smart OCR & Upgraded Metadata Extraction**: Offline **Windows OCR + RapidOCR** + **Auto-Proofread Spelling** (`pyspellchecker`) + optional **✨ AI Vision Handwriting OCR** (Gemini 2.5 Flash via `🔑 AI Handwriting Key`), with upgraded Step 4 extraction for **Company** (known vendors + suffixes + domains), **Header/Category** (weighted scoring + Utility Bill / Bank & Credit / Property & Mortgage), **Title** (Subject/Project + Invoice/Policy #), **Document Date vs. Due Date** (next-line headers + Net-N payment terms), and **Dollar Amount** (tiered total priority + next-line values).
   - **Pro DMS Tools**: **✂️ Auto-Crop** (CamScanner perspective flatten), **📕 Multi-Page PDF Copy**, **🎨 Rotate/Highlight/Redact Editor**, **📊 Dashboard KPI Bar**, **☑️ Bulk Select & Auto-Filing Rules**, **👯 Duplicate Detector**, **⭐ Pin/Star & Quick Tag Pills**, **🧾 Printable Tax & Expense Report**, **🗑️ Trash / Recycle Bin**, **⊞ List / Grid Gallery View**, **💰 1-Click Log to Finance Ledger**, **📂 1-Click File into Paperwork & Admin**, and responsive button wrapping across all toolbars.
   - Full expandable document image/PDF preview directly inside linked **Renovations** task cards with inline **Expand Full Image** and full-screen zoom/rotate lightbox.

---

## How to Publish Live

### Option A — Static Web Hosting (Netlify, Cloudflare Pages, Vercel, GitHub Pages)
- Upload the contents of `publish_release/` directly as the site root (`index.html` is the entry point).
- Everything works 100% client-side in the browser (IndexedDB stores uploaded documents & photos locally per user; `localStorage` stores all settings and project data).

### Option B — Full Python Web Server (with Built-In OCR & Proofreading)
1. Install Python dependencies on the server:
   ```bash
   pip install pillow opencv-python pypdf rapidocr-onnxruntime pyspellchecker
   ```
2. Run the server:
   ```bash
   python launcher.py --server --port 3000
   ```
   *(Or on Windows, double-click `start_house_simulator.bat` for port `8085`, or deploy with `Dockerfile` / `docker-compose.yml`.)*
