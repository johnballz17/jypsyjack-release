// ============================================================================
// DOCUMENT MANAGEMENT SOFTWARE (DMS) — WEB VAULT LINKED TO PAPERWORK & ADMIN
// ============================================================================

class DocumentManagementSystem {
    constructor() {
        this.storageKey = 'jack_dms_documents';
        this.dbName = 'HouseSimDMS_Blobs';
        this.storeName = 'files';
        this.documents = this.loadDocuments();
        this.groupBy = 'company'; // 'company' | 'header' | 'year' | 'status'
        this.activeGroupValue = '__all__';
        this.searchQuery = '';
        this.sortBy = 'date_desc';
        this.selectedDocId = this.documents[0]?.id || null;
        this.ocrMode = 'auto'; // 'auto' | 'handwriting'
        this.isProcessingUpload = false;
        this.uploadProgressText = '';
        this._blobUrlCache = {};
        this._containerId = 'dms-workspace-container';
        this._webcamStream = null;
        this._bindClipboardPaste();
    }

    _bindClipboardPaste() {
        if (typeof document === 'undefined' || this._pasteBound) return;
        this._pasteBound = true;
        document.addEventListener('paste', (e) => {
            if (!window.UI || window.UI.currentTab !== 'dms') return;
            const activeTag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
            if (activeTag === 'input' || activeTag === 'textarea') return;
            const items = e.clipboardData && e.clipboardData.items ? Array.from(e.clipboardData.items) : [];
            const imgFiles = [];
            items.forEach(it => {
                if (it.kind === 'file' && it.type && it.type.startsWith('image/')) {
                    const f = it.getAsFile();
                    if (f) imgFiles.push(f);
                }
            });
            if (imgFiles.length > 0) {
                e.preventDefault();
                this.handleFilesUpload(imgFiles, 'PC Clipboard Snapshot');
            }
        });
    }

    toggleOcrMode() {
        this.ocrMode = this.ocrMode === 'handwriting' ? 'auto' : 'handwriting';
        this.renderTab();
        if (window.UI && window.UI.showToast) {
            window.UI.showToast(this.ocrMode === 'handwriting'
                ? '✍️ Handwriting OCR Mode ON (enhanced pen/pencil recognition)'
                : '📄 Standard Auto OCR Mode ON'
            );
        }
        if (window.Sound && typeof window.Sound.playClick === 'function') window.Sound.playClick();
    }

    escapeHtml(str) {
        return String(str ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    loadDocuments() {
        if (typeof localStorage === 'undefined') return [];
        try {
            const raw = localStorage.getItem(this.storageKey);
            if (raw) {
                const parsed = JSON.parse(raw);
                if (Array.isArray(parsed)) return parsed;
            }
        } catch (e) {}
        return [];
    }

    saveDocuments(triggerGameSave = true) {
        if (typeof localStorage !== 'undefined') {
            try {
                localStorage.setItem(this.storageKey, JSON.stringify(this.documents));
            } catch (e) {
                console.warn('DMS localStorage save warning:', e);
            }
        }
        if (triggerGameSave && window.Game && typeof window.Game.saveGame === 'function') {
            window.Game.saveGame('DMS Documents Updated');
        }
    }

    // ---- IndexedDB for full-resolution photos & PDFs ----
    _openDb() {
        return new Promise((resolve, reject) => {
            if (typeof indexedDB === 'undefined') {
                reject(new Error('IndexedDB unavailable'));
                return;
            }
            const req = indexedDB.open(this.dbName, 1);
            req.onupgradeneeded = (e) => {
                const db = e.target.result;
                if (!db.objectStoreNames.contains(this.storeName)) {
                    db.createObjectStore(this.storeName);
                }
            };
            req.onsuccess = () => resolve(req.result);
            req.onerror = () => reject(req.error);
        });
    }

    async saveBlobToDb(docId, dataUrl) {
        try {
            const db = await this._openDb();
            return await new Promise((resolve, reject) => {
                const tx = db.transaction(this.storeName, 'readwrite');
                tx.objectStore(this.storeName).put(dataUrl, docId);
                tx.oncomplete = () => resolve(true);
                tx.onerror = () => reject(tx.error);
            });
        } catch (e) {
            return false;
        }
    }

    async loadBlobFromDb(docId) {
        if (this._blobUrlCache[docId]) return this._blobUrlCache[docId];
        try {
            const db = await this._openDb();
            const val = await new Promise((resolve, reject) => {
                const tx = db.transaction(this.storeName, 'readonly');
                const req = tx.objectStore(this.storeName).get(docId);
                req.onsuccess = () => resolve(req.result || null);
                req.onerror = () => reject(req.error);
            });
            if (val) this._blobUrlCache[docId] = val;
            return val;
        } catch (e) {
            return null;
        }
    }

    async deleteBlobFromDb(docId) {
        delete this._blobUrlCache[docId];
        try {
            const db = await this._openDb();
            return await new Promise((resolve) => {
                const tx = db.transaction(this.storeName, 'readwrite');
                tx.objectStore(this.storeName).delete(docId);
                tx.oncomplete = () => resolve(true);
                tx.onerror = () => resolve(false);
            });
        } catch (e) {
            return false;
        }
    }

    // ---- File reading, thumbnailing & OCR ----
    readFileAsDataUrl(file) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result);
            reader.onerror = () => reject(reader.error);
            reader.readAsDataURL(file);
        });
    }

    createThumbnailDataUrl(dataUrl, mimeType) {
        return new Promise((resolve) => {
            if (!mimeType || !mimeType.startsWith('image/')) {
                resolve('');
                return;
            }
            const img = new Image();
            img.onload = () => {
                try {
                    const maxDim = 220;
                    const scale = Math.min(1, maxDim / Math.max(img.width || 1, img.height || 1));
                    const w = Math.max(1, Math.round(img.width * scale));
                    const h = Math.max(1, Math.round(img.height * scale));
                    const canvas = document.createElement('canvas');
                    canvas.width = w;
                    canvas.height = h;
                    const ctx = canvas.getContext('2d');
                    ctx.drawImage(img, 0, 0, w, h);
                    resolve(canvas.toDataURL('image/jpeg', 0.72));
                } catch (e) {
                    resolve('');
                }
            };
            img.onerror = () => resolve('');
            img.src = dataUrl;
        });
    }

    getGeminiApiKey() {
        if (typeof localStorage === 'undefined') return '';
        try { return (localStorage.getItem('jack_dms_gemini_api_key') || '').trim(); } catch (e) { return ''; }
    }

    promptSetGeminiApiKey() {
        const cur = this.getGeminiApiKey();
        const msg = cur
            ? 'AI Handwriting OCR (Gemini Vision) is currently ACTIVE.\n\nPaste a new Google AI Studio Gemini API Key to update, or leave blank and click OK to remove it:'
            : 'Enable near-human 99% accuracy on handwritten notebook pages!\n\nGet a free Gemini API Key at https://aistudio.google.com/apikey and paste it here:';
        const val = prompt(msg, cur);
        if (val === null) return;
        const trimmed = val.trim();
        if (typeof localStorage !== 'undefined') {
            try {
                if (trimmed) localStorage.setItem('jack_dms_gemini_api_key', trimmed);
                else localStorage.removeItem('jack_dms_gemini_api_key');
            } catch (e) {}
        }
        this.renderTab();
        if (window.UI && window.UI.showToast) {
            window.UI.showToast(trimmed
                ? '✨ AI Vision Handwriting OCR enabled! Click ✍️ HW OCR on any note.'
                : '🔑 AI OCR Key removed (using offline RapidOCR).'
            );
        }
    }

    async runServerOcr(filename, dataUrl, modeOverride = null) {
        const mode = modeOverride || this.ocrMode || 'auto';
        const geminiApiKey = this.getGeminiApiKey();
        const endpoints = [];
        if (typeof window !== 'undefined' && window.location && /^https?:/i.test(window.location.protocol)) {
            endpoints.push('/api/dms/ocr');
        }
        endpoints.push('http://127.0.0.1:8085/api/dms/ocr', 'http://127.0.0.1:3000/api/dms/ocr');

        const body = JSON.stringify({ filename, dataUrl, mode, geminiApiKey });
        for (const url of endpoints) {
            try {
                const resp = await fetch(url, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body
                });
                if (!resp.ok) continue;
                const data = await resp.json();
                if (data && data.success) return data;
            } catch (e) {}
        }
        return null;
    }

    fallbackParseFilename(filename) {
        const stem = String(filename || 'Document').replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ').trim();
        const dateMatch = stem.match(/((?:19|20)\d{2})[\s\-\/]?(\d{2})[\s\-\/]?(\d{2})/);
        const today = new Date().toISOString().slice(0, 10);
        const date = dateMatch ? `${dateMatch[1]}-${dateMatch[2]}-${dateMatch[3]}` : today;
        return {
            company: 'Unsorted Company',
            header: 'General Document',
            title: stem || 'Scanned Paper',
            date,
            date_source: 'Filename',
            ocr_text: ''
        };
    }

    async ingestDataUrlSnapshot(dataUrl, filename, sourceTag = 'PC Snapshot', modeOverride = null) {
        const mode = modeOverride || this.ocrMode || 'auto';
        this.isProcessingUpload = true;
        this.uploadProgressText = `Scanning ${sourceTag} (${mode === 'handwriting' ? 'Handwriting OCR' : 'Windows OCR'})...`;
        this.renderTab();

        try {
            const thumbUrl = await this.createThumbnailDataUrl(dataUrl, 'image/png');
            const ocrRes = await this.runServerOcr(filename, dataUrl, mode);
            const parsed = ocrRes || this.fallbackParseFilename(filename);

            const docId = 'dms_' + Date.now() + '_' + Math.floor(Math.random() * 10000);
            await this.saveBlobToDb(docId, dataUrl);

            const isHw = mode === 'handwriting';
            const doc = {
                id: docId,
                filename,
                mimeType: 'image/png',
                sizeBytes: Math.round((dataUrl.length * 3) / 4),
                thumbnail: thumbUrl,
                company: parsed.company || (isHw ? 'Handwritten Notes' : 'PC Snapshot'),
                header: parsed.header || (isHw ? 'Handwritten Notes' : 'PC Snapshot'),
                title: parsed.title || filename.replace(/\.[^.]+$/, ''),
                date: parsed.date || new Date().toISOString().slice(0, 10),
                dateSource: parsed.date_source || 'Snapshot',
                ocrText: parsed.ocr_text || '',
                status: 'Inbox',
                amount: '',
                dueDate: '',
                tags: [sourceTag, ...(isHw ? ['Handwritten'] : [])],
                notes: '',
                linkedTaskId: null,
                linkedRoomKey: null,
                linkedLevelId: null,
                createdAt: new Date().toISOString()
            };

            this.documents.unshift(doc);
            this.selectedDocId = doc.id;
            this.activeGroupValue = '__all__';
            this.saveDocuments(true);

            if (window.UI && window.UI.showToast) {
                window.UI.showToast(`📸 Captured ${sourceTag} -> "${doc.title}"!`);
            }
        } catch (err) {
            console.error('DMS snapshot error:', err);
            if (window.UI && window.UI.showToast) window.UI.showToast('❌ Snapshot capture failed: ' + err.message);
        } finally {
            this.isProcessingUpload = false;
            this.uploadProgressText = '';
            this.renderTab();
        }
    }

    async capturePcScreenSnapshot() {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
            if (window.UI && window.UI.showToast) {
                window.UI.showToast('⚠️ Screen capture not supported in this browser. Use Win+Shift+S then Ctrl+V to paste a snapshot!');
            }
            return;
        }
        try {
            const stream = await navigator.mediaDevices.getDisplayMedia({
                video: { cursor: 'never' },
                audio: false
            });
            const video = document.createElement('video');
            video.srcObject = stream;
            video.muted = true;
            await video.play();
            // Wait a tiny beat for first frame to render
            await new Promise(r => setTimeout(r, 180));

            const w = video.videoWidth || 1280;
            const h = video.videoHeight || 720;
            const canvas = document.createElement('canvas');
            canvas.width = w;
            canvas.height = h;
            canvas.getContext('2d').drawImage(video, 0, 0, w, h);
            stream.getTracks().forEach(t => t.stop());

            const dataUrl = canvas.toDataURL('image/png');
            const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
            await this.ingestDataUrlSnapshot(dataUrl, `PC_Snapshot_${stamp}.png`, 'PC Snapshot');
        } catch (err) {
            if (err && err.name !== 'AbortError' && err.name !== 'NotAllowedError') {
                if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Screen snapshot cancelled or unavailable.');
            }
        }
    }

    async pasteFromClipboardButton() {
        if (!navigator.clipboard || !navigator.clipboard.read) {
            if (window.UI && window.UI.showToast) {
                window.UI.showToast('💡 Press Win+Shift+S to snip your screen, then press Ctrl+V anywhere in this tab!');
            }
            return;
        }
        try {
            const clipItems = await navigator.clipboard.read();
            for (const item of clipItems) {
                const imgType = item.types.find(t => t.startsWith('image/'));
                if (imgType) {
                    const blob = await item.getType(imgType);
                    const dataUrl = await this.readFileAsDataUrl(blob);
                    const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
                    await this.ingestDataUrlSnapshot(dataUrl, `Clipboard_Snap_${stamp}.png`, 'PC Snapshot');
                    return;
                }
            }
            if (window.UI && window.UI.showToast) {
                window.UI.showToast('📋 No image found on clipboard. Press Win+Shift+S to snip first!');
            }
        } catch (err) {
            if (window.UI && window.UI.showToast) {
                window.UI.showToast('💡 Press Ctrl+V to paste your snipped screenshot directly into the DMS tab!');
            }
        }
    }

    async openWebcamSnapshotModal() {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Webcam not available in this browser.');
            return;
        }
        this.closeWebcamSnapshotModal();

        const overlay = document.createElement('div');
        overlay.id = 'dms-webcam-modal-overlay';
        overlay.style.cssText = 'position:fixed; inset:0; background:rgba(2,6,23,0.85); z-index:99999; display:flex; align-items:center; justify-content:center; padding:16px;';
        overlay.innerHTML = `
            <div style="background:#0b1329; border:1.5px solid #38bdf8; border-radius:12px; width:min(680px, 95vw); padding:16px; box-shadow:0 20px 55px rgba(0,0,0,0.9);">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                    <strong style="color:#38bdf8; font-size:1rem;">📷 Webcam / Handwritten Note Capture</strong>
                    <button type="button" onclick="DMS.closeWebcamSnapshotModal()" style="background:#1e293b; border:1px solid #475569; color:#e2e8f0; border-radius:5px; padding:3px 9px; cursor:pointer; font-weight:800;">&times;</button>
                </div>
                <video id="dms-webcam-video" autoplay playsinline style="width:100%; max-height:420px; background:#020617; border-radius:8px; border:1px solid #1e293b;"></video>
                <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-top:12px; flex-wrap:wrap;">
                    <span style="font-size:0.78rem; color:#94a3b8;">Hold your paper or handwritten note steady in good lighting</span>
                    <div style="display:flex; gap:8px;">
                        <button type="button" onclick="DMS.captureFromWebcam('auto')" style="background:#0284c7; border:1px solid #38bdf8; color:#fff; font-weight:800; padding:8px 14px; border-radius:6px; cursor:pointer;">📸 Snap Paper (Auto OCR)</button>
                        <button type="button" onclick="DMS.captureFromWebcam('handwriting')" style="background:#b45309; border:1px solid #fbbf24; color:#fff; font-weight:800; padding:8px 14px; border-radius:6px; cursor:pointer;">✍️ Snap Handwritten Note</button>
                    </div>
                </div>
            </div>
        `;
        document.body.appendChild(overlay);

        try {
            const stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1920 }, height: { ideal: 1080 } }, audio: false });
            this._webcamStream = stream;
            const vid = document.getElementById('dms-webcam-video');
            if (vid) vid.srcObject = stream;
        } catch (err) {
            this.closeWebcamSnapshotModal();
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Could not access webcam: ' + err.message);
        }
    }

    async captureFromWebcam(mode = 'auto') {
        const vid = document.getElementById('dms-webcam-video');
        if (!vid || !vid.videoWidth) return;
        const canvas = document.createElement('canvas');
        canvas.width = vid.videoWidth;
        canvas.height = vid.videoHeight;
        canvas.getContext('2d').drawImage(vid, 0, 0, canvas.width, canvas.height);
        const dataUrl = canvas.toDataURL('image/png');
        this.closeWebcamSnapshotModal();
        const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
        const label = mode === 'handwriting' ? 'Handwritten Note' : 'Webcam Paper';
        await this.ingestDataUrlSnapshot(dataUrl, `${label.replace(/\s+/g, '_')}_${stamp}.png`, label, mode);
    }

    closeWebcamSnapshotModal() {
        if (this._webcamStream) {
            this._webcamStream.getTracks().forEach(t => t.stop());
            this._webcamStream = null;
        }
        const el = document.getElementById('dms-webcam-modal-overlay');
        if (el) el.remove();
    }

    async handleFilesUpload(fileList, sourceTag = '') {
        const files = Array.from(fileList || []).filter(f =>
            f && (f.type.startsWith('image/') || f.type === 'application/pdf' || /\.(jpg|jpeg|png|webp|bmp|tif|tiff|pdf)$/i.test(f.name))
        );
        if (files.length === 0) return;

        this.isProcessingUpload = true;
        this.renderTab();

        let addedCount = 0;
        for (let i = 0; i < files.length; i++) {
            const file = files[i];
            this.uploadProgressText = `Scanning ${i + 1}/${files.length}: ${file.name} (Windows OCR)...`;
            this.renderTab();

            try {
                const dataUrl = await this.readFileAsDataUrl(file);
                const thumbUrl = await this.createThumbnailDataUrl(dataUrl, file.type);
                const ocrRes = await this.runServerOcr(file.name, dataUrl);
                const parsed = ocrRes || this.fallbackParseFilename(file.name);

                const docId = 'dms_' + Date.now() + '_' + Math.floor(Math.random() * 10000);
                await this.saveBlobToDb(docId, dataUrl);

                const doc = {
                    id: docId,
                    filename: file.name,
                    mimeType: file.type || (file.name.toLowerCase().endsWith('.pdf') ? 'application/pdf' : 'image/jpeg'),
                    sizeBytes: file.size || 0,
                    thumbnail: thumbUrl,
                    company: parsed.company || (this.ocrMode === 'handwriting' ? 'Handwritten Notes' : 'Unsorted Company'),
                    header: parsed.header || (this.ocrMode === 'handwriting' ? 'Handwritten Notes' : 'General Document'),
                    title: parsed.title || file.name,
                    date: parsed.date || new Date().toISOString().slice(0, 10),
                    dateSource: parsed.date_source || 'Auto',
                    ocrText: parsed.ocr_text || '',
                    status: 'Inbox',
                    amount: '',
                    dueDate: '',
                    tags: [
                        ...(sourceTag ? [sourceTag] : []),
                        ...(this.ocrMode === 'handwriting' ? ['Handwritten'] : [])
                    ],
                    notes: '',
                    linkedTaskId: null,
                    linkedRoomKey: null,
                    linkedLevelId: null,
                    createdAt: new Date().toISOString()
                };

                this.documents.unshift(doc);
                this.selectedDocId = doc.id;
                addedCount++;
            } catch (err) {
                console.error('DMS upload error:', err);
            }
        }

        this.isProcessingUpload = false;
        this.uploadProgressText = '';
        this.saveDocuments(true);
        this.renderTab();

        if (window.UI && window.UI.showToast) {
            window.UI.showToast(`📄 Auto-organized ${addedCount} document${addedCount === 1 ? '' : 's'} into Document Vault!`);
        }
        if (window.Sound && typeof window.Sound.playClick === 'function') window.Sound.playClick();
    }

    createManualDocument() {
        const docId = 'dms_' + Date.now() + '_' + Math.floor(Math.random() * 10000);
        const today = new Date().toISOString().slice(0, 10);
        const doc = {
            id: docId,
            filename: 'Manual Entry',
            mimeType: 'text/plain',
            sizeBytes: 0,
            thumbnail: '',
            company: 'New Company',
            header: 'General Document',
            title: 'Untitled Document',
            date: today,
            dateSource: 'Manual',
            ocrText: '',
            status: 'Inbox',
            amount: '',
            dueDate: '',
            tags: [],
            notes: '',
            linkedTaskId: null,
            linkedRoomKey: null,
            linkedLevelId: null,
            createdAt: new Date().toISOString()
        };
        this.documents.unshift(doc);
        this.selectedDocId = doc.id;
        this.activeGroupValue = '__all__';
        this.saveDocuments(true);
        this.renderTab();
    }

    updateDocumentField(docId, field, value) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc) return;
        if (field === 'tags') {
            doc.tags = String(value || '').split(',').map(s => s.trim()).filter(Boolean);
        } else {
            doc[field] = String(value ?? '').trim();
        }
        this.saveDocuments(true);
        this.renderTab();
    }

    async deleteDocument(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc) return;
        if (!confirm(`Delete "${doc.title}" from Document Vault?`)) return;
        this.documents = this.documents.filter(d => d.id !== docId);
        await this.deleteBlobFromDb(docId);
        if (this.selectedDocId === docId) {
            this.selectedDocId = this.documents[0]?.id || null;
        }
        this.saveDocuments(true);
        this.renderTab();
        if (window.UI && window.UI.showToast) window.UI.showToast('🗑️ Document removed from vault.');
    }

    async rerunOcrForDocument(docId, modeOverride = null) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc) return;
        const dataUrl = await this.loadBlobFromDb(docId);
        if (!dataUrl) {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ No file image/PDF stored for this entry.');
            return;
        }
        const mode = modeOverride || this.ocrMode || 'auto';
        this.isProcessingUpload = true;
        this.uploadProgressText = `Running ${mode === 'handwriting' ? 'Handwriting OCR' : 'Windows OCR'} on ${doc.filename}...`;
        this.renderTab();

        const ocrRes = await this.runServerOcr(doc.filename, dataUrl, mode);
        this.isProcessingUpload = false;
        this.uploadProgressText = '';

        if (ocrRes) {
            doc.company = ocrRes.company || doc.company;
            doc.header = ocrRes.header || doc.header;
            doc.title = ocrRes.title || doc.title;
            doc.date = ocrRes.date || doc.date;
            doc.ocrText = ocrRes.ocr_text || doc.ocrText;
            doc.dateSource = ocrRes.date_source || 'OCR';
            if (mode === 'handwriting' && !(doc.tags || []).includes('Handwritten')) {
                doc.tags = [...(doc.tags || []), 'Handwritten'];
            }
            this.saveDocuments(true);
            if (window.UI && window.UI.showToast) {
                window.UI.showToast(mode === 'handwriting' ? '✍️ Handwriting OCR complete!' : '✨ OCR re-scanned and metadata updated!');
            }
        } else {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Local OCR server (/api/dms/ocr) not reachable. Run via launcher.py for automatic OCR.');
        }
        this.renderTab();
    }

    // ---- Integration with Paperwork & Admin Main Project ----
    syncDocumentToPaperworkProject(docId, switchToProject = false) {
        const g = window.Game;
        const doc = this.documents.find(d => d.id === docId);
        if (!g || !doc) return;

        // 1. Ensure Paperwork & Admin main project exists
        const projects = g.getMainProjects ? g.getMainProjects() : [];
        let paperworkProj = projects.find(p => p.id === 'paperwork_project') || projects.find(p => /paperwork/i.test(p.name));
        if (!paperworkProj && g.createMainProject) {
            paperworkProj = g.createMainProject('Paperwork & Admin', '📄', '#f59e0b');
        }
        const targetProjId = paperworkProj ? paperworkProj.id : 'paperwork_project';

        // 2. Find or create Folder Task (Level) for Company under Paperwork & Admin
        const companyName = doc.company || 'Unsorted Company';
        const allLevels = g.getLevels ? g.getLevels() : [];
        let lvl = allLevels.find(l => (l.projectId || 'house_project') === targetProjId && l.name.toLowerCase() === companyName.toLowerCase());
        let lvlId = lvl ? lvl.id : ('lvl_dms_' + companyName.toLowerCase().replace(/[^a-z0-9]+/g, '_').slice(0, 28) + '_' + Date.now().toString().slice(-4));
        if (!lvl) {
            g.saveLevel(lvlId, {
                id: lvlId,
                name: companyName,
                icon: '🏢',
                elevation: 'Paperwork',
                projectId: targetProjId,
                rooms: []
            });
            lvl = (g.getLevels ? g.getLevels() : []).find(l => l.id === lvlId) || { id: lvlId, rooms: [] };
        }

        // 3. Find or create Sub-Task (Room) for Header/Category under that Company folder
        const headerName = doc.header || 'General Document';
        const allRooms = g.getRooms ? g.getRooms() : {};
        let roomKey = (lvl.rooms || []).find(rk => allRooms[rk] && allRooms[rk].name.toLowerCase() === headerName.toLowerCase());
        if (!roomKey) {
            roomKey = 'room_dms_' + headerName.toLowerCase().replace(/[^a-z0-9]+/g, '_').slice(0, 24) + '_' + Date.now().toString().slice(-4);
            g.saveRoom(roomKey, {
                id: roomKey,
                name: headerName,
                icon: '📑',
                level: lvlId,
                area: companyName
            });
            const updatedRooms = Array.from(new Set([...(lvl.rooms || []), roomKey]));
            g.saveLevel(lvlId, { ...lvl, id: lvlId, projectId: targetProjId, rooms: updatedRooms });
        }

        // 4. Create or update Nested Task for this document
        const descParts = [
            `Company: ${companyName}`,
            `Category: ${headerName}`,
            `Document Date: ${doc.date || 'N/A'}`,
            doc.amount ? `Amount: $${doc.amount}` : '',
            doc.dueDate ? `Due Date: ${doc.dueDate}` : '',
            doc.notes ? `Notes: ${doc.notes}` : '',
            doc.ocrText ? `\n--- OCR Extract ---\n${doc.ocrText.slice(0, 600)}` : ''
        ].filter(Boolean).join('\n');

        const taskPayload = {
            id: doc.linkedTaskId || ('task_dms_' + Date.now()),
            room: roomKey,
            name: `${doc.date ? doc.date + ' — ' : ''}${doc.title || doc.filename}`,
            desc: descParts,
            diyCost: parseFloat(doc.amount) || 0,
            subCost: 0,
            value: 0,
            targetDate: doc.dueDate || doc.date || '',
            dmsDocId: doc.id,
            isCustom: true
        };
        const savedTaskId = g.saveTask(taskPayload);

        doc.linkedLevelId = lvlId;
        doc.linkedRoomKey = roomKey;
        doc.linkedTaskId = savedTaskId;
        if (doc.status === 'Inbox') doc.status = 'Filed';
        this.saveDocuments(true);

        if (switchToProject && g.setActiveMainProject) {
            g.setActiveMainProject(targetProjId);
            if (window.UI) {
                window.UI.selectedLevel = null;
                window.UI.selectedRoom = roomKey;
                window.UI.renderBlueprint();
                window.UI.switchTab('renovations');
            }
        } else {
            if (window.UI) window.UI.renderBlueprint();
            this.renderTab();
        }

        if (window.UI && window.UI.showToast) {
            window.UI.showToast(`📄 Linked "${doc.title}" to Paperwork & Admin -> ${companyName} -> ${headerName}!`);
        }
    }

    getDocumentForTask(task) {
        if (!task) return null;
        return this.documents.find(d => (task.dmsDocId && d.id === task.dmsDocId) || d.linkedTaskId === task.id) || null;
    }

    async hydrateRenovationsDocPreview(docId, imgWrapId) {
        const wrap = document.getElementById(imgWrapId);
        if (!wrap) return;
        const doc = this.documents.find(d => d.id === docId);
        if (!doc) return;
        const dataUrl = await this.loadBlobFromDb(docId);
        const liveWrap = document.getElementById(imgWrapId);
        if (!liveWrap || !dataUrl) return;
        if (doc.mimeType === 'application/pdf') {
            liveWrap.innerHTML = `<iframe src="${dataUrl}" class="reno-dms-pdf-frame"></iframe>`;
        } else {
            liveWrap.innerHTML = `<img src="${dataUrl}" alt="${this.escapeHtml(doc.title)}" class="reno-dms-doc-img" onclick="event.stopPropagation(); DMS.openDocumentLightbox('${doc.id}')" title="Click to expand full-screen zoomable document">`;
        }
    }

    toggleInlineDocHeight(wrapId, btnEl) {
        const wrap = document.getElementById(wrapId);
        if (!wrap) return;
        const isFull = wrap.classList.toggle('is-full-height');
        if (btnEl) {
            btnEl.textContent = isFull ? '▴ Compact View' : '▾ Expand Full Image';
        }
    }

    async openDocumentLightbox(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc) return;
        const dataUrl = (await this.loadBlobFromDb(docId)) || doc.thumbnail;
        if (!dataUrl) {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ No full image stored for this document.');
            return;
        }
        this.closeDocumentLightbox();

        let zoom = 1.0;
        let rot = 0;

        const overlay = document.createElement('div');
        overlay.id = 'dms-lightbox-overlay';
        overlay.className = 'dms-lightbox-overlay';
        overlay.onclick = (e) => {
            if (e.target === overlay) this.closeDocumentLightbox();
        };

        const isPdf = doc.mimeType === 'application/pdf';
        overlay.innerHTML = `
            <div class="dms-lightbox-toolbar" onclick="event.stopPropagation();">
                <div style="display:flex; align-items:center; gap:10px; min-width:0;">
                    <strong style="color:#f8fafc; font-size:0.95rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">📄 ${this.escapeHtml(doc.title)}</strong>
                    <span style="color:#94a3b8; font-size:0.78rem; white-space:nowrap;">${this.escapeHtml(doc.company)} • ${this.escapeHtml(doc.date || '')}</span>
                </div>
                <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                    ${!isPdf ? `
                        <button type="button" class="dms-btn dms-btn-slate" id="dms-lb-zoom-out">🔍−</button>
                        <span id="dms-lb-zoom-val" style="color:#38bdf8; font-weight:800; font-size:0.82rem; min-width:44px; text-align:center;">100%</span>
                        <button type="button" class="dms-btn dms-btn-slate" id="dms-lb-zoom-in">🔍+</button>
                        <button type="button" class="dms-btn dms-btn-slate" id="dms-lb-rotate">↻ Rotate</button>
                        <button type="button" class="dms-btn dms-btn-slate" id="dms-lb-reset">Reset</button>
                    ` : ''}
                    <button type="button" class="dms-btn dms-btn-blue" onclick="DMS.downloadOriginal('${doc.id}')">⬇️ Download</button>
                    <button type="button" class="dms-btn dms-btn-amber" onclick="DMS.closeDocumentLightbox()">✕ Close</button>
                </div>
            </div>
            <div class="dms-lightbox-stage" id="dms-lightbox-stage" onclick="if(event.target===this) DMS.closeDocumentLightbox();">
                ${isPdf
                    ? `<iframe src="${dataUrl}" style="width:92vw; height:84vh; border:none; border-radius:8px; background:#fff;"></iframe>`
                    : `<img id="dms-lb-img" src="${dataUrl}" alt="${this.escapeHtml(doc.title)}" style="max-width:92vw; max-height:84vh; border-radius:8px; box-shadow:0 20px 60px rgba(0,0,0,0.9); transition:transform 0.15s ease;">`
                }
            </div>
        `;
        document.body.appendChild(overlay);

        if (!isPdf) {
            const imgEl = document.getElementById('dms-lb-img');
            const zVal = document.getElementById('dms-lb-zoom-val');
            const applyTransform = () => {
                if (imgEl) {
                    imgEl.style.transform = `scale(${zoom}) rotate(${rot}deg)`;
                    imgEl.style.maxWidth = zoom > 1 ? 'none' : '92vw';
                    imgEl.style.maxHeight = zoom > 1 ? 'none' : '84vh';
                }
                if (zVal) zVal.textContent = `${Math.round(zoom * 100)}%`;
            };
            document.getElementById('dms-lb-zoom-in')?.addEventListener('click', () => { zoom = Math.min(4.0, zoom + 0.25); applyTransform(); });
            document.getElementById('dms-lb-zoom-out')?.addEventListener('click', () => { zoom = Math.max(0.25, zoom - 0.25); applyTransform(); });
            document.getElementById('dms-lb-rotate')?.addEventListener('click', () => { rot = (rot + 90) % 360; applyTransform(); });
            document.getElementById('dms-lb-reset')?.addEventListener('click', () => { zoom = 1.0; rot = 0; applyTransform(); });
        }

        this._lbEscHandler = (e) => {
            if (e.key === 'Escape') this.closeDocumentLightbox();
        };
        document.addEventListener('keydown', this._lbEscHandler);
    }

    closeDocumentLightbox() {
        const el = document.getElementById('dms-lightbox-overlay');
        if (el) el.remove();
        if (this._lbEscHandler) {
            document.removeEventListener('keydown', this._lbEscHandler);
            this._lbEscHandler = null;
        }
    }

    openPaperworkProjectSidebar() {
        const g = window.Game;
        if (!g || !g.setActiveMainProject) return;
        g.setActiveMainProject('paperwork_project');
        if (window.UI) {
            window.UI.renderBlueprint();
            window.UI.showToast('📄 Switched Projects & Tasks sidebar to Paperwork & Admin!');
        }
    }

    exportCsvIndex() {
        const headers = ['Date', 'Company', 'Header', 'Title', 'Status', 'Amount', 'DueDate', 'Tags', 'Notes', 'OriginalFile'];
        const esc = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;
        const lines = [headers.join(',')];
        this.documents.forEach(d => {
            lines.push([
                d.date, d.company, d.header, d.title, d.status,
                d.amount, d.dueDate, (d.tags || []).join('; '), d.notes, d.filename
            ].map(esc).join(','));
        });
        const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `paperwork_dms_index_${new Date().toISOString().slice(0, 10)}.csv`;
        a.click();
        URL.revokeObjectURL(url);
    }

    async downloadOriginal(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc) return;
        const dataUrl = await this.loadBlobFromDb(docId);
        if (!dataUrl) {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ No stored file available to download.');
            return;
        }
        const ext = (doc.filename.match(/\.[^.]+$/) || ['.jpg'])[0];
        const cleanName = `${doc.date || 'undated'}_${doc.company || 'Company'}_${doc.title || 'Document'}`
            .replace(/[^a-zA-Z0-9_\- ]+/g, '').replace(/\s+/g, '_') + ext;
        const a = document.createElement('a');
        a.href = dataUrl;
        a.download = cleanName;
        a.click();
    }

    async proofreadDocumentOcrText(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc || !doc.ocrText) {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ No OCR text to proofread yet.');
            return;
        }
        const geminiApiKey = this.getGeminiApiKey();
        const endpoints = [];
        if (typeof window !== 'undefined' && window.location && /^https?:/i.test(window.location.protocol)) {
            endpoints.push('/api/dms/proofread');
        }
        endpoints.push('http://127.0.0.1:8085/api/dms/proofread', 'http://127.0.0.1:3000/api/dms/proofread');

        const body = JSON.stringify({ text: doc.ocrText, geminiApiKey });
        for (const url of endpoints) {
            try {
                const resp = await fetch(url, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body
                });
                if (!resp.ok) continue;
                const data = await resp.json();
                if (data && data.success && typeof data.text === 'string') {
                    doc.ocrText = data.text;
                    this.saveDocuments(true);
                    this.renderTab();
                    if (window.UI && window.UI.showToast) window.UI.showToast('✨ OCR text proofread & spelling fixed!');
                    return;
                }
            } catch (e) {}
        }
        if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Could not reach local proofread server.');
    }

    copyOcrText(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc || !doc.ocrText) return;
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(doc.ocrText).then(() => {
                if (window.UI && window.UI.showToast) window.UI.showToast('📋 Copied OCR text to clipboard!');
            }).catch(() => {});
        }
    }

    setGroupBy(mode) {
        this.groupBy = mode;
        this.activeGroupValue = '__all__';
        this.renderTab();
    }

    selectGroupValue(val) {
        this.activeGroupValue = val;
        this.renderTab();
    }

    onSearchInput(q) {
        this.searchQuery = q || '';
        this.renderTab();
    }

    setSortBy(val) {
        this.sortBy = val;
        this.renderTab();
    }

    selectDoc(docId) {
        this.selectedDocId = docId;
        this.renderTab();
    }

    _getGroupKeyForDoc(doc) {
        if (this.groupBy === 'header') return doc.header || 'General Document';
        if (this.groupBy === 'year') return (doc.date && doc.date.slice(0, 4)) || 'Undated';
        if (this.groupBy === 'status') return doc.status || 'Inbox';
        return doc.company || 'Unsorted Company';
    }

    _getFilteredDocuments() {
        const q = (this.searchQuery || '').toLowerCase().trim();
        let list = this.documents.filter(doc => {
            if (this.activeGroupValue !== '__all__' && this._getGroupKeyForDoc(doc) !== this.activeGroupValue) {
                return false;
            }
            if (q) {
                const hay = [
                    doc.company, doc.header, doc.title, doc.date, doc.status,
                    doc.notes, doc.ocrText, doc.filename, (doc.tags || []).join(' ')
                ].join(' ').toLowerCase();
                if (!hay.includes(q)) return false;
            }
            return true;
        });

        list = [...list];
        if (this.sortBy === 'date_asc') {
            list.sort((a, b) => String(a.date || '').localeCompare(String(b.date || '')));
        } else if (this.sortBy === 'company') {
            list.sort((a, b) => String(a.company || '').localeCompare(String(b.company || '')));
        } else if (this.sortBy === 'title') {
            list.sort((a, b) => String(a.title || '').localeCompare(String(b.title || '')));
        } else {
            list.sort((a, b) => String(b.date || '').localeCompare(String(a.date || '')));
        }
        return list;
    }

    renderTab(containerId = null) {
        if (containerId) this._containerId = containerId;
        const container = document.getElementById(this._containerId);
        if (!container) return;

        // Build folder counts
        const groupCounts = new Map();
        this.documents.forEach(d => {
            const k = this._getGroupKeyForDoc(d);
            groupCounts.set(k, (groupCounts.get(k) || 0) + 1);
        });
        const sortedGroups = Array.from(groupCounts.entries()).sort((a, b) => a[0].localeCompare(b[0]));

        const filtered = this._getFilteredDocuments();
        if (this.selectedDocId && !filtered.some(d => d.id === this.selectedDocId)) {
            this.selectedDocId = filtered[0]?.id || null;
        } else if (!this.selectedDocId && filtered.length > 0) {
            this.selectedDocId = filtered[0].id;
        }
        const activeDoc = filtered.find(d => d.id === this.selectedDocId) || null;

        const statusColors = {
            'Inbox': '#f59e0b',
            'Filed': '#10b981',
            'Action Required': '#ef4444',
            'Paid': '#38bdf8',
            'Archived': '#64748b'
        };

        container.innerHTML = `
            <div class="dms-root">
                <!-- Top Action & Dropzone Bar -->
                <div class="dms-top-bar">
                    <div class="dms-dropzone" id="dms-dropzone"
                         onclick="document.getElementById('dms-file-input').click()"
                         ondragover="event.preventDefault(); this.classList.add('drag-over');"
                         ondragleave="this.classList.remove('drag-over');"
                         ondrop="event.preventDefault(); this.classList.remove('drag-over'); DMS.handleFilesUpload(event.dataTransfer.files);">
                        <input type="file" id="dms-file-input" multiple accept="image/*,application/pdf" style="display:none;" onchange="DMS.handleFilesUpload(this.files); this.value='';">
                        ${this.isProcessingUpload ? `
                            <div style="font-weight:800; color:#38bdf8; font-size:0.92rem;">⏳ ${this.escapeHtml(this.uploadProgressText || 'Scanning papers with OCR...')}</div>
                        ` : `
                            <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
                                <span style="font-size:1.5rem;">📸</span>
                                <div>
                                    <strong style="color:#f8fafc; font-size:0.92rem;">Drop Phone / Camera Paper Photos or PDFs Here (or Click to Upload)</strong>
                                    <div style="color:#94a3b8; font-size:0.78rem;">Auto-reads Company, Header, Title &amp; Date via Windows OCR and files into your Document Vault</div>
                                </div>
                            </div>
                        `}
                    </div>
                    <div class="dms-top-actions">
                        <button type="button" class="dms-btn dms-btn-blue" onclick="DMS.capturePcScreenSnapshot()" title="Capture a snapshot of any PC window or monitor directly into the DMS">
                            🖥️ PC Snapshot
                        </button>
                        <button type="button" class="dms-btn dms-btn-slate" onclick="DMS.pasteFromClipboardButton()" title="Paste a screenshot from clipboard (Win+Shift+S then Ctrl+V)">
                            📋 Paste Snap
                        </button>
                        <button type="button" class="dms-btn dms-btn-slate" onclick="DMS.openWebcamSnapshotModal()" title="Capture a paper or handwritten note with your PC webcam">
                            📷 Webcam
                        </button>
                        <button type="button" class="dms-btn ${this.ocrMode === 'handwriting' ? 'dms-btn-amber' : 'dms-btn-slate'}" onclick="DMS.toggleOcrMode()" title="Toggle Handwriting OCR Mode (enhanced preprocessing for handwritten notes)">
                            ✍️ Handwriting OCR: ${this.ocrMode === 'handwriting' ? 'ON' : 'OFF'}
                        </button>
                        <button type="button" class="dms-btn ${this.getGeminiApiKey() ? 'dms-btn-green' : 'dms-btn-slate'}" onclick="DMS.promptSetGeminiApiKey()" title="Add a free Google Gemini API key for 99% human-level handwriting transcription on notebook pages">
                            ${this.getGeminiApiKey() ? '✨ AI Vision: ON' : '🔑 AI Handwriting Key'}
                        </button>
                        <button type="button" class="dms-btn dms-btn-amber" onclick="DMS.openPaperworkProjectSidebar()" title="Switch Projects &amp; Tasks sidebar to Paperwork &amp; Admin">
                            📄 Paperwork &amp; Admin
                        </button>
                        <button type="button" class="dms-btn dms-btn-green" onclick="DMS.createManualDocument()" title="Create a manual document record">
                            ➕ Manual
                        </button>
                        <button type="button" class="dms-btn dms-btn-slate" onclick="DMS.exportCsvIndex()" title="Export full document index as CSV">
                            📊 CSV
                        </button>
                    </div>
                </div>

                <!-- 3-Column DMS Workspace -->
                <div class="dms-workspace-grid">
                    <!-- LEFT: Auto-Folder Tree -->
                    <div class="dms-sidebar-folders">
                        <div class="dms-group-tabs">
                            <button type="button" class="dms-group-tab ${this.groupBy === 'company' ? 'active' : ''}" onclick="DMS.setGroupBy('company')">🏢 Company</button>
                            <button type="button" class="dms-group-tab ${this.groupBy === 'header' ? 'active' : ''}" onclick="DMS.setGroupBy('header')">📑 Header</button>
                            <button type="button" class="dms-group-tab ${this.groupBy === 'year' ? 'active' : ''}" onclick="DMS.setGroupBy('year')">📅 Year</button>
                            <button type="button" class="dms-group-tab ${this.groupBy === 'status' ? 'active' : ''}" onclick="DMS.setGroupBy('status')">🏷️ Status</button>
                        </div>
                        <div class="dms-folder-list">
                            <div class="dms-folder-item ${this.activeGroupValue === '__all__' ? 'active' : ''}" onclick="DMS.selectGroupValue('__all__')">
                                <span>🗂️ All Documents</span>
                                <span class="dms-count-pill">${this.documents.length}</span>
                            </div>
                            ${sortedGroups.map(([name, cnt]) => `
                                <div class="dms-folder-item ${this.activeGroupValue === name ? 'active' : ''}" onclick="DMS.selectGroupValue('${this.escapeHtml(name).replace(/'/g, "\\'")}')">
                                    <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">📁 ${this.escapeHtml(name)}</span>
                                    <span class="dms-count-pill">${cnt}</span>
                                </div>
                            `).join('')}
                        </div>
                    </div>

                    <!-- CENTER: Search & Document List -->
                    <div class="dms-list-pane">
                        <div class="dms-search-bar">
                            <input type="text" id="dms-search-input" value="${this.escapeHtml(this.searchQuery)}" placeholder="🔍 Search company, title, date, tags, or OCR text..." oninput="DMS.onSearchInput(this.value)">
                            <select onchange="DMS.setSortBy(this.value)" title="Sort documents">
                                <option value="date_desc" ${this.sortBy === 'date_desc' ? 'selected' : ''}>Newest Date</option>
                                <option value="date_asc" ${this.sortBy === 'date_asc' ? 'selected' : ''}>Oldest Date</option>
                                <option value="company" ${this.sortBy === 'company' ? 'selected' : ''}>Company A–Z</option>
                                <option value="title" ${this.sortBy === 'title' ? 'selected' : ''}>Title A–Z</option>
                            </select>
                        </div>
                        <div class="dms-doc-cards">
                            ${filtered.length === 0 ? `
                                <div class="dms-empty-state">
                                    <div style="font-size:2.2rem; margin-bottom:8px;">📄</div>
                                    <strong>No documents here yet</strong>
                                    <div style="font-size:0.82rem; color:#94a3b8; margin-top:4px;">Drop photos of invoices, receipts, bills, permits, or PDFs into the upload bar above to auto-organize them!</div>
                                </div>
                            ` : filtered.map(doc => {
                                const isSel = doc.id === this.selectedDocId;
                                const stColor = statusColors[doc.status] || '#94a3b8';
                                return `
                                    <div class="dms-doc-row ${isSel ? 'selected' : ''}" onclick="DMS.selectDoc('${doc.id}')">
                                        <div class="dms-doc-thumb">
                                            ${doc.thumbnail ? `<img src="${doc.thumbnail}" alt="">` : `<span>${doc.mimeType === 'application/pdf' ? '📕' : '📄'}</span>`}
                                        </div>
                                        <div class="dms-doc-meta">
                                            <div class="dms-doc-title-line">
                                                <strong class="dms-doc-title">${this.escapeHtml(doc.title)}</strong>
                                                <span class="dms-status-badge" style="border-color:${stColor}; color:${stColor};">${this.escapeHtml(doc.status || 'Inbox')}</span>
                                            </div>
                                            <div class="dms-doc-sub">
                                                <span>🏢 ${this.escapeHtml(doc.company)}</span>
                                                <span>•</span>
                                                <span>📑 ${this.escapeHtml(doc.header)}</span>
                                                <span>•</span>
                                                <span>📅 ${this.escapeHtml(doc.date || 'Undated')}</span>
                                                ${doc.amount ? `<span>• <strong style="color:#34d399;">$${this.escapeHtml(doc.amount)}</strong></span>` : ''}
                                            </div>
                                            ${doc.linkedTaskId ? `<div style="font-size:0.7rem; color:#fbbf24; margin-top:2px;">🔗 Linked to Paperwork &amp; Admin</div>` : ''}
                                        </div>
                                    </div>
                                `;
                            }).join('')}
                        </div>
                    </div>

                    <!-- RIGHT: Live Preview & Inspector -->
                    <div class="dms-inspector-pane">
                        ${!activeDoc ? `
                            <div class="dms-empty-state" style="padding:40px 16px;">
                                <div style="font-size:2rem; margin-bottom:6px;">🔎</div>
                                <strong>Select a document to preview &amp; edit</strong>
                            </div>
                        ` : `
                            <div class="dms-inspector-header">
                                <strong style="color:#38bdf8; font-size:0.88rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${this.escapeHtml(activeDoc.title)}</strong>
                                <div style="display:flex; gap:5px; flex-shrink:0;">
                                    <button type="button" class="dms-mini-btn" onclick="DMS.rerunOcrForDocument('${activeDoc.id}', 'auto')" title="Re-run Standard Windows OCR on this document">🔄 OCR</button>
                                    <button type="button" class="dms-mini-btn" onclick="DMS.rerunOcrForDocument('${activeDoc.id}', 'handwriting')" title="Run enhanced Handwriting OCR on this note" style="border-color:#f59e0b; color:#fde68a;">✍️ HW OCR</button>
                                    <button type="button" class="dms-mini-btn" onclick="DMS.downloadOriginal('${activeDoc.id}')" title="Download organized file">⬇️</button>
                                    <button type="button" class="dms-mini-btn dms-mini-danger" onclick="DMS.deleteDocument('${activeDoc.id}')" title="Delete document">🗑️</button>
                                </div>
                            </div>

                            <!-- Preview Box -->
                            <div class="dms-preview-box" id="dms-preview-box-${activeDoc.id}">
                                ${activeDoc.thumbnail ? `<img src="${activeDoc.thumbnail}" alt="Preview" style="max-width:100%; max-height:240px; border-radius:6px;">` : `<div style="color:#64748b; font-size:0.82rem;">No preview image</div>`}
                            </div>

                            <!-- Sync to Paperwork & Admin CTA -->
                            <div style="display:flex; gap:6px; margin-bottom:10px;">
                                <button type="button" class="dms-btn dms-btn-green" style="flex:1;" onclick="DMS.syncDocumentToPaperworkProject('${activeDoc.id}', false)">
                                    ${activeDoc.linkedTaskId ? '🔄 Update in Paperwork & Admin' : '📂 File into Paperwork & Admin'}
                                </button>
                                <button type="button" class="dms-btn dms-btn-amber" onclick="DMS.syncDocumentToPaperworkProject('${activeDoc.id}', true)" title="File and open in Paperwork &amp; Admin">
                                    ↗ Open
                                </button>
                            </div>

                            <!-- Editable Metadata Form -->
                            <div class="dms-meta-form">
                                <div class="dms-field">
                                    <label>🏢 Company</label>
                                    <input type="text" value="${this.escapeHtml(activeDoc.company)}" onchange="DMS.updateDocumentField('${activeDoc.id}', 'company', this.value)">
                                </div>
                                <div class="dms-field">
                                    <label>📑 Header / Category</label>
                                    <input type="text" value="${this.escapeHtml(activeDoc.header)}" onchange="DMS.updateDocumentField('${activeDoc.id}', 'header', this.value)">
                                </div>
                                <div class="dms-field dms-field-full">
                                    <label>📝 Title</label>
                                    <input type="text" value="${this.escapeHtml(activeDoc.title)}" onchange="DMS.updateDocumentField('${activeDoc.id}', 'title', this.value)">
                                </div>
                                <div class="dms-field">
                                    <label>📅 Document Date</label>
                                    <input type="date" value="${this.escapeHtml(activeDoc.date)}" onchange="DMS.updateDocumentField('${activeDoc.id}', 'date', this.value)">
                                </div>
                                <div class="dms-field">
                                    <label>🏷️ Status</label>
                                    <select onchange="DMS.updateDocumentField('${activeDoc.id}', 'status', this.value)">
                                        ${['Inbox', 'Filed', 'Action Required', 'Paid', 'Archived'].map(st => `<option value="${st}" ${activeDoc.status === st ? 'selected' : ''}>${st}</option>`).join('')}
                                    </select>
                                </div>
                                <div class="dms-field">
                                    <label>💲 Amount ($)</label>
                                    <input type="text" placeholder="0.00" value="${this.escapeHtml(activeDoc.amount || '')}" onchange="DMS.updateDocumentField('${activeDoc.id}', 'amount', this.value)">
                                </div>
                                <div class="dms-field">
                                    <label>⏰ Due Date</label>
                                    <input type="date" value="${this.escapeHtml(activeDoc.dueDate || '')}" onchange="DMS.updateDocumentField('${activeDoc.id}', 'dueDate', this.value)">
                                </div>
                                <div class="dms-field dms-field-full">
                                    <label>🔖 Tags (comma separated)</label>
                                    <input type="text" placeholder="taxes, roof, receipt, 2026..." value="${this.escapeHtml((activeDoc.tags || []).join(', '))}" onchange="DMS.updateDocumentField('${activeDoc.id}', 'tags', this.value)">
                                </div>
                                <div class="dms-field dms-field-full">
                                    <label>🗒️ Notes</label>
                                    <textarea rows="2" placeholder="Add notes about this paper..." onchange="DMS.updateDocumentField('${activeDoc.id}', 'notes', this.value)">${this.escapeHtml(activeDoc.notes || '')}</textarea>
                                </div>
                            </div>

                            ${activeDoc.ocrText ? `
                                <details class="dms-ocr-details" open>
                                    <summary>
                                        <span>🔤 Extracted &amp; Proofread OCR Text</span>
                                        <span style="display:inline-flex; gap:5px;">
                                            <button type="button" class="dms-mini-btn" onclick="event.preventDefault(); event.stopPropagation(); DMS.proofreadDocumentOcrText('${activeDoc.id}')" style="border-color:#10b981; color:#6ee7b7;" title="Auto-proofread spelling errors">✨ Proofread</button>
                                            <button type="button" class="dms-mini-btn" onclick="event.preventDefault(); event.stopPropagation(); DMS.copyOcrText('${activeDoc.id}')">📋 Copy</button>
                                        </span>
                                    </summary>
                                    <textarea class="dms-ocr-pre" rows="6" style="width:100%; background:#020617; border:1px solid #1e293b; border-radius:5px; padding:7px; color:#cbd5e1; resize:vertical;" onchange="DMS.updateDocumentField('${activeDoc.id}', 'ocrText', this.value)">${this.escapeHtml(activeDoc.ocrText)}</textarea>
                                </details>
                            ` : ''}
                        `}
                    </div>
                </div>
            </div>
        `;

        // Hydrate full-resolution preview from IndexedDB asynchronously
        if (activeDoc) {
            this._hydrateFullPreview(activeDoc);
        }
    }

    async _hydrateFullPreview(doc) {
        const box = document.getElementById(`dms-preview-box-${doc.id}`);
        if (!box) return;
        const dataUrl = await this.loadBlobFromDb(doc.id);
        if (!dataUrl || !document.getElementById(`dms-preview-box-${doc.id}`)) return;
        if (doc.mimeType === 'application/pdf') {
            box.innerHTML = `<iframe src="${dataUrl}" style="width:100%; height:260px; border:none; border-radius:6px; background:#fff;"></iframe>`;
        } else if (doc.mimeType && doc.mimeType.startsWith('image/')) {
            box.innerHTML = `<img src="${dataUrl}" alt="${this.escapeHtml(doc.title)}" onclick="window.open(this.src, '_blank')" title="Click to open full-size photo in new tab" style="max-width:100%; max-height:260px; border-radius:6px; cursor:zoom-in;">`;
        }
    }
}

if (typeof window !== 'undefined') {
    window.DMS = new DocumentManagementSystem();
}
