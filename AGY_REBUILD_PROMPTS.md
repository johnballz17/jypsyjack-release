# Ordered AGY Prompts to Rebuild All Changes

Run these **6 prompts in order** inside AGY on any other version/copy of the HouseSimulator repository to reproduce every update cleanly.

---

## Prompt 1 — Custom Button Menu (Projects & Tasks Settings)
> In the Projects & Tasks Settings menu (`index.html`, `js/ui.js`, `js/game.js`, `css/style.css`):
> 1. Rename the granular controls section to **Custom Button Menu** and make every control card **moveable** (drag `⋮⋮` handle + `▲`/`▼` buttons), **hideable** via a collapsible **Hide Controls Sub-Menu** (with per-card `👁️` hide button), and **inline-renameable** (`✏️` button / double-click, synced with the Edit Button Labels tab and sidebar buttons).
> 2. Unify the default control order across Folder, Sub-Folder (Sub-Task), and Nested Task — in both Settings and the rendered sidebar action rows — starting with **Folder/Task, Edit, Delete, Copy, Move, Link**.
> 3. Add **2 Core 4 preset buttons**: one (`☑️ Core 4: Hide (Checked)`) that leaves only Task, Edit, Del, and Copy active in the menu and checkmarks them, and a second (`👁️ Core 4: Show (Unchecked)`) that leaves those 4 active and unchecks them so they are visible in Projects & Tasks. Inside the Hide Controls Sub-Menu, add toggles to hide/show the `▲` Move Earlier, `▼` Move Later, and `👁️` Hide-from-Menu buttons on each card, and have both Core 4 presets automatically hide those 3 buttons.
> 4. Make **Reset to Default** uncheck every checkbox in the Settings menu and unhide all controls. Persist all checked/unchecked, hidden/unhidden, order, custom names, and font-size states in `localStorage` and `Game.saveGame()`.
> 5. Remove the fixed `max-width` cap on `#sidebar-settings-modal-window` and add left/right edge drag handles so the Settings window stretches horizontally freely, and add a **Text & Control Size** bar (`12px–36px` with `20px, 24px, 28px, 32px` presets) that scales both text and control buttons.

---

## Prompt 2 — Main Project Switcher & Sidebar Cleanup
> In the Projects & Tasks sidebar (`index.html`, `js/game.js`, `js/ui.js`, `css/style.css`):
> 1. Make clicking **`▾ PROJECTS & TASKS`** open a **Switch Main Project** dropdown so users can switch entire project workspaces (pre-loaded with **🏠 House Renovation** and **📄 Paperwork & Admin**, plus **All Projects**, inline **➕ Add New Main Project**, rename, and delete). Automatically tag newly created Folder Tasks with the active `projectId` and persist `mainProjects` / `activeMainProjectId` in `localStorage` and game saves.
> 2. Declutter the top sidebar bar by moving the active project badge, `✥ MOVE`, `↩️ UNDO`, `↪️ REDO`, `🎨 THEME`, `↔️ Width` slider, `🔤 Text` slider, and `🎨 Folder Colors` into the **Switch Main Project** dropdown. Shorten `▼ EXPAND ALL` / `▲ COLLAPSE ALL` to compact arrow-only **`▼`** and **`▲`** buttons.
> 3. Remove the inline blue color circles and mini `🎨` buttons next to Folder, Sub-Task, and Nested Task titles, remove the purple `🎨 THEME` buttons from Folder and Sub-Task action rows, and remove the `+X Hidden` badges from Custom Button Menu headers.

---

## Prompt 3 — Renovations Tab `🎛️ BTNCRTLS`, Cleanup & Double-Click Editing
> In the Renovations tab (`js/ui.js`, `js/game.js`, `css/style.css`):
> 1. Add a **`🎛️ BTNCRTLS`** (Button Controls) button in the Room Hero Header (e.g., Guest Parlor & Hearth). Make its menu a **front-most (`position: fixed; z-index: 99999`), moveable, and stretchable** floating window (portaled to `document.body`) with individual ON/OFF toggles for all Renovations tab buttons (Room Header, Filter & View Bar, Task Card Header, Task Card Body & Footer) plus **Switch All ON** and **Switch All OFF** presets, saved automatically in `localStorage` and `Game.saveGame()`.
> 2. Remove the purple `↳ Sub-task of:` badge on task titles, the `+$ ARV` tag from the Room Hero Header, and the blue room tags on the right of task headers. In Subtask Group headers, hide `+ Add Task`, `🎨`, `▲`, and `▼` (moving `+ Add Task` and `Theme` into the `•••` menu) while keeping `⋮⋮ Drag`, the blue `▼` collapse arrow, and the `•••` menu.
> 3. Enable **double-click inline editing** (edit/add/clear text) on the Room Hero Header, Task Titles, and Nested Notes (`task-desc`). Add a 250ms debounce to single-click card expand on `.task-title` and `.task-desc` so double-clicking opens inline editing cleanly without expanding the card.

---

## Prompt 4 — Collapsible LOG Panel
> Make the right-side **LOG** panel (`#activity-sidebar-panel`) collapsible into a slim 38px vertical **`◂ 📖 LOG`** tab on the right edge that expands back to its saved width when clicked, persisting collapsed state in `localStorage`.

---

## Prompt 5 — Web-Based Document Management Software (`📄 Documents (DMS)` Tab)
> Build a web-based **`📄 Documents (DMS)`** tab right inside HouseSimulator (`js/dms.js`, `index.html`, `js/game.js`, `js/ui.js`, `css/style.css`) linked to the **Paperwork & Admin** Main Project:
> 1. Support drag-and-drop multi-photo/PDF upload, **🖥️ PC Screen Snapshot** (`getDisplayMedia`), **📋 Clipboard Paste (`Win+Shift+S` → `Ctrl+V`)**, and **📷 Webcam Capture**, storing full-resolution files in IndexedDB and metadata/OCR text in `localStorage` + game saves.
> 2. Build a 3-column DMS workspace: auto-organized folder tree (group by **Company**, **Header**, **Year**, or **Status**), full-text OCR search + sort + CSV export, and a live preview & editable metadata inspector (**Company, Header, Title, Date, Amount, Due Date, Status, Tags, Notes**) with 1-click **`📂 File into Paperwork & Admin`** (auto-creating/linking Company Folder → Header Sub-Task → Document Task).
> 3. Inside linked **Renovations** task cards, render the **full expandable picture/PDF** of the attached DMS document with an inline **Expand Full Image** toggle and a full-screen zoom/rotate/download lightbox.

---

## Prompt 6 — Local OCR Server, Handwriting OCR & Auto-Proofreading
> Upgrade the Python backend (`launcher.py`, `paperwork_organizer/ocr_engine.py`, `start_house_simulator.bat`) and `js/dms.js`:
> 1. Install `rapidocr-onnxruntime` and `pyspellchecker`. Build `paperwork_organizer/ocr_engine.py` to extract **Company, Header, Title, Date, and OCR text** from photos/PDFs using Windows Native OCR + **RapidOCR (PP-OCRv4)** for handwritten notes + optional **Gemini 2.5 Flash Vision OCR** (`🔑 AI Handwriting Key` button in DMS UI).
> 2. Add `proofread_ocr_text()` to automatically split glued OCR words and fix spelling errors after OCR extraction (offline via `pyspellchecker` or via Gemini when a key is set), plus a **`✨ Proofread`** button and editable OCR text box in the DMS inspector.
> 3. Expose `POST /api/dms/ocr` and `POST /api/dms/proofread` with CORS headers in `launcher.py`, have `js/dms.js` auto-discover `/api/dms/ocr` on same-origin, `:8085`, and `:3000`, and update `start_house_simulator.bat` to launch `launcher.py --server --port 8085`.
