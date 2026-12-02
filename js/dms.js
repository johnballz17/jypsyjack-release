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
        this.selectedDocIds = new Set();
        this.quickFilter = 'all'; // 'all' | 'inbox' | 'action' | 'due' | 'pinned' | 'trash'
        this.viewMode = 'list'; // 'list' | 'grid'
        this.openMenu = null; // 'capture' | 'ocr' | 'export' | null
        this.activeTagFilter = '';
        this.ocrMode = 'auto'; // 'auto' | 'handwriting'
        this._phonePollTimer = null;
        this.autoCropOnUpload = false;
        this.autoRules = this.loadAutoRules();
        this.isProcessingUpload = false;
        this.uploadProgressText = '';
        this._blobUrlCache = {};
        this._containerId = 'dms-workspace-container';
        this._webcamStream = null;
        this._bindClipboardPaste();
    }

    loadAutoRules() {
        if (typeof localStorage === 'undefined') return [];
        try {
            const raw = localStorage.getItem('jack_dms_auto_rules');
            if (raw) {
                const parsed = JSON.parse(raw);
                if (Array.isArray(parsed)) return parsed;
            }
        } catch (e) {}
        return [];
    }

    saveAutoRules() {
        if (typeof localStorage !== 'undefined') {
            try { localStorage.setItem('jack_dms_auto_rules', JSON.stringify(this.autoRules || [])); } catch (e) {}
        }
    }

    applyAutoRulesToDoc(doc) {
        if (!doc || !Array.isArray(this.autoRules) || this.autoRules.length === 0) return false;
        const hay = [doc.company, doc.header, doc.title, doc.ocrText, doc.filename, doc.notes].join(' ').toLowerCase();
        let changed = false;
        this.autoRules.forEach(rule => {
            const kw = String(rule.keyword || '').trim().toLowerCase();
            if (!kw || !hay.includes(kw)) return;
            if (rule.company) { doc.company = rule.company; changed = true; }
            if (rule.header) { doc.header = rule.header; changed = true; }
            if (rule.status) { doc.status = rule.status; changed = true; }
            if (rule.tag) {
                const tags = Array.isArray(doc.tags) ? doc.tags : [];
                if (!tags.includes(rule.tag)) {
                    doc.tags = [...tags, rule.tag];
                    changed = true;
                }
            }
        });
        return changed;
    }

    toggleAutoCropMode() {
        this.autoCropOnUpload = !this.autoCropOnUpload;
        this.renderTab();
        if (window.UI && window.UI.showToast) {
            window.UI.showToast(this.autoCropOnUpload
                ? '✂️ Auto-Crop Scan Mode ON (straightens & cleans desk background on upload)'
                : '✂️ Auto-Crop Scan Mode OFF'
            );
        }
    }

    async _postDmsEndpoint(path, payloadObj) {
        const endpoints = [];
        if (typeof window !== 'undefined' && window.location && /^https?:/i.test(window.location.protocol)) {
            endpoints.push(path);
        }
        endpoints.push(`http://127.0.0.1:8085${path}`, `http://127.0.0.1:3000${path}`);
        const body = JSON.stringify(payloadObj);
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

    async autoCropDocument(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc || (doc.mimeType && doc.mimeType === 'application/pdf')) {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Auto-Crop works on photo/image documents.');
            return;
        }
        const dataUrl = await this.loadBlobFromDb(docId);
        if (!dataUrl) return;
        this.isProcessingUpload = true;
        this.uploadProgressText = `Auto-cropping & straightening ${doc.title}...`;
        this.renderTab();

        const res = await this._postDmsEndpoint('/api/dms/autocrop', { dataUrl });
        this.isProcessingUpload = false;
        this.uploadProgressText = '';

        if (res && res.dataUrl) {
            await this.saveBlobToDb(docId, res.dataUrl);
            this._blobUrlCache[docId] = res.dataUrl;
            doc.thumbnail = await this.createThumbnailDataUrl(res.dataUrl, 'image/jpeg');
            this.saveDocuments(true);
            if (window.UI && window.UI.showToast) {
                window.UI.showToast(res.cropped ? '✂️ Paper detected, straightened & brightened!' : '✨ Lighting & contrast enhanced!');
            }
        } else {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Local DMS server not reachable for Auto-Crop.');
        }
        this.renderTab();
    }

    toggleSelectDocCheckbox(docId, checked) {
        if (checked) this.selectedDocIds.add(docId);
        else this.selectedDocIds.delete(docId);
        this.renderTab();
    }

    toggleSelectAllFiltered(checked) {
        const filtered = this._getFilteredDocuments();
        if (checked) {
            filtered.forEach(d => this.selectedDocIds.add(d.id));
        } else {
            filtered.forEach(d => this.selectedDocIds.delete(d.id));
        }
        this.renderTab();
    }

    clearBulkSelection() {
        this.selectedDocIds.clear();
        this.renderTab();
    }

    async bundleSelectedToPdfCopy(explicitDocIds = null) {
        const ids = Array.isArray(explicitDocIds) && explicitDocIds.length > 0
            ? explicitDocIds
            : Array.from(this.selectedDocIds);
        const docs = ids
            .map(id => this.documents.find(d => d.id === id))
            .filter(Boolean);
        if (docs.length === 0) {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Select one or more photo documents first.');
            return;
        }

        const defaultTitle = docs.length === 1
            ? `${docs[0].title} (PDF)`
            : `${docs[0].company || 'Bundled'} — ${docs.length}-Page Packet`;
        const bundleTitle = prompt('Title for the new Multi-Page PDF copy in DMS:', defaultTitle);
        if (bundleTitle === null) return;
        const cleanTitle = bundleTitle.trim() || defaultTitle;

        this.isProcessingUpload = true;
        this.uploadProgressText = `Building ${docs.length}-page PDF copy...`;
        this.renderTab();

        const pageDataUrls = [];
        const combinedOcr = [];
        for (let i = 0; i < docs.length; i++) {
            const d = docs[i];
            if (d.mimeType === 'application/pdf') continue;
            const blobUrl = (await this.loadBlobFromDb(d.id)) || d.thumbnail;
            if (blobUrl) pageDataUrls.push(blobUrl);
            if (d.ocrText) combinedOcr.push(`--- Page ${i + 1}: ${d.title} ---\n${d.ocrText}`);
        }

        if (pageDataUrls.length === 0) {
            this.isProcessingUpload = false;
            this.uploadProgressText = '';
            this.renderTab();
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Selected items have no image pages to bundle into a PDF.');
            return;
        }

        const res = await this._postDmsEndpoint('/api/dms/make-pdf', { pages: pageDataUrls });
        this.isProcessingUpload = false;
        this.uploadProgressText = '';

        if (!res || !res.dataUrl) {
            this.renderTab();
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Local DMS server not reachable to build PDF.');
            return;
        }

        const pdfDocId = 'dms_pdf_' + Date.now() + '_' + Math.floor(Math.random() * 10000);
        await this.saveBlobToDb(pdfDocId, res.dataUrl);
        this._blobUrlCache[pdfDocId] = res.dataUrl;

        const first = docs[0];
        const pdfDoc = {
            id: pdfDocId,
            filename: `${cleanTitle.replace(/[^a-zA-Z0-9_\- ]+/g, '').replace(/\s+/g, '_')}.pdf`,
            mimeType: 'application/pdf',
            sizeBytes: res.sizeBytes || 0,
            thumbnail: first.thumbnail || '',
            company: first.company || 'Unsorted Company',
            header: first.header || 'PDF Bundle',
            title: cleanTitle,
            date: first.date || new Date().toISOString().slice(0, 10),
            dateSource: 'PDF Bundle',
            ocrText: combinedOcr.join('\n\n'),
            status: 'Filed',
            amount: first.amount || '',
            dueDate: first.dueDate || '',
            tags: Array.from(new Set(['PDF Copy', `${res.pageCount} Pages`, ...(first.tags || [])])),
            notes: `Bundled from ${res.pageCount} page(s): ${docs.map(d => d.title).join(', ')}`,
            pageCount: res.pageCount,
            linkedTaskId: null,
            linkedRoomKey: null,
            linkedLevelId: null,
            createdAt: new Date().toISOString()
        };

        this.documents.unshift(pdfDoc);
        this.selectedDocId = pdfDoc.id;
        this.selectedDocIds.clear();
        this.activeGroupValue = '__all__';
        this.saveDocuments(true);
        this.renderTab();

        if (window.UI && window.UI.showToast) {
            window.UI.showToast(`📕 Created ${res.pageCount}-page PDF copy "${cleanTitle}" inside DMS!`);
        }
    }

    bulkSetStatus(newStatus) {
        if (!newStatus || this.selectedDocIds.size === 0) return;
        let count = 0;
        this.documents.forEach(d => {
            if (this.selectedDocIds.has(d.id)) {
                d.status = newStatus;
                count++;
            }
        });
        this.saveDocuments(true);
        this.renderTab();
        if (window.UI && window.UI.showToast) window.UI.showToast(`🏷️ Updated ${count} document(s) to "${newStatus}".`);
    }

    bulkFileToPaperwork() {
        const ids = Array.from(this.selectedDocIds);
        if (ids.length === 0) return;
        ids.forEach(id => this.syncDocumentToPaperworkProject(id, false));
        this.selectedDocIds.clear();
        this.renderTab();
        if (window.UI && window.UI.showToast) window.UI.showToast(`📂 Filed ${ids.length} document(s) into Paperwork & Admin!`);
    }

    async bulkDeleteSelected() {
        const ids = Array.from(this.selectedDocIds);
        if (ids.length === 0) return;
        const delSet = new Set(ids);
        if (this.quickFilter === 'trash') {
            if (!confirm(`Permanently delete ${ids.length} selected document(s) from Trash?`)) return;
            for (const id of ids) await this.deleteBlobFromDb(id);
            this.documents = this.documents.filter(d => !delSet.has(d.id));
            if (window.UI && window.UI.showToast) window.UI.showToast(`🔥 Permanently deleted ${ids.length} document(s).`);
        } else {
            this.documents.forEach(d => {
                if (delSet.has(d.id)) {
                    d.isTrashed = true;
                    d.trashedAt = new Date().toISOString();
                }
            });
            if (window.UI && window.UI.showToast) window.UI.showToast(`🗑️ Moved ${ids.length} document(s) to Trash.`);
        }
        this.selectedDocIds.clear();
        const firstActive = this.documents.find(d => !d.isTrashed);
        this.selectedDocId = firstActive ? firstActive.id : null;
        this.saveDocuments(true);
        this.renderTab();
    }

    openAutoRulesModal() {
        const existing = document.getElementById('dms-rules-modal-overlay');
        if (existing) existing.remove();

        const overlay = document.createElement('div');
        overlay.id = 'dms-rules-modal-overlay';
        overlay.style.cssText = 'position:fixed; inset:0; background:rgba(2,6,23,0.85); z-index:99999; display:flex; align-items:center; justify-content:center; padding:16px;';
        overlay.onclick = (e) => { if (e.target === overlay) overlay.remove(); };

        const renderInner = () => {
            overlay.innerHTML = `
                <div style="background:#0b1329; border:1.5px solid #38bdf8; border-radius:12px; width:min(680px, 95vw); max-height:85vh; display:flex; flex-direction:column; padding:16px; box-shadow:0 20px 55px rgba(0,0,0,0.92);" onclick="event.stopPropagation();">
                    <div style="display:flex; justify-content:space-between; align-items:center; padding-bottom:10px; border-bottom:1px solid #1e293b; margin-bottom:12px;">
                        <div>
                            <strong style="color:#38bdf8; font-size:1rem;">⚙️ Smart Auto-Filing Rules</strong>
                            <div style="font-size:0.78rem; color:#94a3b8;">If an uploaded paper's OCR text or title contains a keyword, automatically set its Company, Header, Status, and Tag.</div>
                        </div>
                        <button type="button" onclick="document.getElementById('dms-rules-modal-overlay').remove()" style="background:#1e293b; border:1px solid #475569; color:#e2e8f0; border-radius:5px; padding:3px 9px; cursor:pointer; font-weight:800;">&times;</button>
                    </div>
                    <div style="display:grid; grid-template-columns:1fr 1fr 1fr 1fr 1fr auto; gap:6px; margin-bottom:12px; align-items:end;">
                        <input id="dms-rule-kw" placeholder="If contains..." style="background:#020617; border:1px solid #334155; color:#fff; padding:7px; border-radius:5px; font-size:0.8rem;">
                        <input id="dms-rule-comp" placeholder="Set Company" style="background:#020617; border:1px solid #334155; color:#fff; padding:7px; border-radius:5px; font-size:0.8rem;">
                        <input id="dms-rule-hdr" placeholder="Set Header" style="background:#020617; border:1px solid #334155; color:#fff; padding:7px; border-radius:5px; font-size:0.8rem;">
                        <select id="dms-rule-status" style="background:#020617; border:1px solid #334155; color:#fff; padding:7px; border-radius:5px; font-size:0.8rem;">
                            <option value="">Keep Status</option>
                            <option value="Filed">Filed</option>
                            <option value="Action Required">Action Required</option>
                            <option value="Paid">Paid</option>
                            <option value="Archived">Archived</option>
                        </select>
                        <input id="dms-rule-tag" placeholder="Add Tag" style="background:#020617; border:1px solid #334155; color:#fff; padding:7px; border-radius:5px; font-size:0.8rem;">
                        <button type="button" id="dms-rule-add-btn" class="dms-btn dms-btn-green">➕ Add</button>
                    </div>
                    <div style="flex:1; overflow-y:auto; display:flex; flex-direction:column; gap:6px; margin-bottom:12px;">
                        ${this.autoRules.length === 0 ? `<div style="color:#64748b; text-align:center; padding:18px; font-size:0.84rem;">No rules yet. Example: keyword "Home Depot" → Company "Home Depot", Header "Receipt", Tag "Materials".</div>` : this.autoRules.map((r, i) => `
                            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; background:#0f172a; border:1px solid #1e293b; border-radius:6px; padding:8px 10px; font-size:0.8rem; color:#e2e8f0;">
                                <span>If contains <strong style="color:#fbbf24;">"${this.escapeHtml(r.keyword)}"</strong> → ${[r.company ? `🏢 ${this.escapeHtml(r.company)}` : '', r.header ? `📑 ${this.escapeHtml(r.header)}` : '', r.status ? `🏷️ ${this.escapeHtml(r.status)}` : '', r.tag ? `🔖 ${this.escapeHtml(r.tag)}` : ''].filter(Boolean).join(' • ')}</span>
                                <button type="button" class="dms-mini-btn dms-mini-danger" data-del-idx="${i}">🗑️</button>
                            </div>
                        `).join('')}
                    </div>
                    <div style="display:flex; justify-content:space-between; align-items:center; padding-top:10px; border-top:1px solid #1e293b;">
                        <button type="button" id="dms-rule-apply-all" class="dms-btn dms-btn-blue">⚡ Apply Rules to All Existing Docs</button>
                        <button type="button" onclick="document.getElementById('dms-rules-modal-overlay').remove()" class="dms-btn dms-btn-slate">Done</button>
                    </div>
                </div>
            `;
            overlay.querySelector('#dms-rule-add-btn')?.addEventListener('click', () => {
                const kw = overlay.querySelector('#dms-rule-kw')?.value.trim();
                if (!kw) return;
                this.autoRules.push({
                    keyword: kw,
                    company: overlay.querySelector('#dms-rule-comp')?.value.trim() || '',
                    header: overlay.querySelector('#dms-rule-hdr')?.value.trim() || '',
                    status: overlay.querySelector('#dms-rule-status')?.value || '',
                    tag: overlay.querySelector('#dms-rule-tag')?.value.trim() || ''
                });
                this.saveAutoRules();
                renderInner();
            });
            overlay.querySelectorAll('[data-del-idx]').forEach(btn => {
                btn.addEventListener('click', () => {
                    const idx = parseInt(btn.getAttribute('data-del-idx'), 10);
                    this.autoRules.splice(idx, 1);
                    this.saveAutoRules();
                    renderInner();
                });
            });
            overlay.querySelector('#dms-rule-apply-all')?.addEventListener('click', () => {
                let updated = 0;
                this.documents.forEach(d => { if (this.applyAutoRulesToDoc(d)) updated++; });
                this.saveDocuments(true);
                this.renderTab();
                if (window.UI && window.UI.showToast) window.UI.showToast(`⚡ Auto-rules updated ${updated} document(s)!`);
            });
        };

        renderInner();
        document.body.appendChild(overlay);
    }

    async exportFullVaultBackup() {
        this.isProcessingUpload = true;
        this.uploadProgressText = `Packaging ${this.documents.length} document(s) + full-res images into Vault Backup...`;
        this.renderTab();
        try {
            const blobs = {};
            for (const d of this.documents) {
                const b = await this.loadBlobFromDb(d.id);
                if (b) blobs[d.id] = b;
            }
            const payload = {
                version: 1,
                exportedAt: new Date().toISOString(),
                documents: this.documents,
                autoRules: this.autoRules,
                blobs
            };
            const blob = new Blob([JSON.stringify(payload)], { type: 'application/json' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `HouseSimulator_DMS_Vault_Backup_${new Date().toISOString().slice(0, 10)}.json`;
            a.click();
            URL.revokeObjectURL(url);
            if (window.UI && window.UI.showToast) window.UI.showToast(`💾 Exported full DMS Vault backup (${this.documents.length} docs)!`);
        } finally {
            this.isProcessingUpload = false;
            this.uploadProgressText = '';
            this.renderTab();
        }
    }

    async importFullVaultBackup(fileList) {
        const file = fileList && fileList[0];
        if (!file) return;
        this.isProcessingUpload = true;
        this.uploadProgressText = `Restoring DMS Vault from ${file.name}...`;
        this.renderTab();
        try {
            const text = await file.text();
            const parsed = JSON.parse(text);
            if (!parsed || !Array.isArray(parsed.documents)) {
                throw new Error('Invalid DMS Vault backup file.');
            }
            const existingIds = new Set(this.documents.map(d => d.id));
            let added = 0;
            for (const doc of parsed.documents) {
                if (!doc || !doc.id) continue;
                if (!existingIds.has(doc.id)) {
                    this.documents.push(doc);
                    existingIds.add(doc.id);
                    added++;
                }
                if (parsed.blobs && parsed.blobs[doc.id]) {
                    await this.saveBlobToDb(doc.id, parsed.blobs[doc.id]);
                }
            }
            if (Array.isArray(parsed.autoRules) && parsed.autoRules.length > 0) {
                this.autoRules = parsed.autoRules;
                this.saveAutoRules();
            }
            this.saveDocuments(true);
            if (window.UI && window.UI.showToast) window.UI.showToast(`📥 Restored ${added} document(s) from Vault backup!`);
        } catch (err) {
            if (window.UI && window.UI.showToast) window.UI.showToast('❌ Restore failed: ' + err.message);
        } finally {
            this.isProcessingUpload = false;
            this.uploadProgressText = '';
            this.renderTab();
        }
    }

    toggleTopMenu(menuName, e) {
        if (e) e.stopPropagation();
        this.openMenu = (this.openMenu === menuName) ? null : menuName;
        this.renderTab();
        if (!this._menuOutsideBound) {
            this._menuOutsideBound = true;
            document.addEventListener('click', () => {
                if (this.openMenu) {
                    this.openMenu = null;
                    this.renderTab();
                }
            });
        }
    }

    closeTopMenus() {
        this.openMenu = null;
    }

    setViewMode(mode) {
        this.viewMode = mode === 'grid' ? 'grid' : 'list';
        this.renderTab();
    }

    restoreDocumentFromTrash(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc) return;
        doc.isTrashed = false;
        delete doc.trashedAt;
        this.saveDocuments(true);
        this.renderTab();
        if (window.UI && window.UI.showToast) window.UI.showToast(`↩️ Restored "${doc.title}" from Trash!`);
    }

    async permanentlyDeleteDocument(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc) return;
        if (!confirm(`Permanently delete "${doc.title}"? This cannot be undone.`)) return;
        this.documents = this.documents.filter(d => d.id !== docId);
        await this.deleteBlobFromDb(docId);
        if (this.selectedDocId === docId) this.selectedDocId = null;
        this.saveDocuments(true);
        this.renderTab();
        if (window.UI && window.UI.showToast) window.UI.showToast('🔥 Permanently deleted document.');
    }

    async emptyTrash() {
        const trashed = this.documents.filter(d => d.isTrashed);
        if (trashed.length === 0) return;
        if (!confirm(`Permanently empty Trash (${trashed.length} document${trashed.length === 1 ? '' : 's'})? This cannot be undone.`)) return;
        for (const d of trashed) {
            await this.deleteBlobFromDb(d.id);
        }
        this.documents = this.documents.filter(d => !d.isTrashed);
        this.quickFilter = 'all';
        this.selectedDocId = this.documents[0]?.id || null;
        this.saveDocuments(true);
        this.renderTab();
        if (window.UI && window.UI.showToast) window.UI.showToast(`🔥 Emptied Trash (${trashed.length} removed).`);
    }

    logDocumentToFinanceLedger(docId) {
        const g = window.Game;
        const doc = this.documents.find(d => d.id === docId);
        if (!g || !doc) return;
        const rawAmt = parseFloat(String(doc.amount || '').replace(/[^0-9.\-]/g, ''));
        let amt = isNaN(rawAmt) ? 0 : rawAmt;
        if (amt <= 0) {
            const entered = prompt(`Enter dollar amount ($) to log for "${doc.title}":`, '');
            if (entered === null) return;
            amt = parseFloat(String(entered).replace(/[^0-9.\-]/g, '')) || 0;
            if (amt <= 0) return;
            doc.amount = amt.toFixed(2);
        }
        if (typeof g.logExpense === 'function') {
            const rec = g.logExpense({
                date: doc.date || new Date().toISOString().slice(0, 10),
                vendor: doc.company || 'Document Vendor',
                room: doc.header || 'General',
                amount: amt,
                category: doc.header || 'Materials',
                notes: `${doc.title}${doc.notes ? ' — ' + doc.notes : ''} (from DMS)`
            });
            doc.loggedExpenseId = rec ? rec.id : ('exp_' + Date.now());
            this.saveDocuments(true);
            this.renderTab();
            if (window.UI && window.UI.showToast) {
                window.UI.showToast(`🏦 Logged $${amt.toFixed(2)} (${doc.company}) to Finance & Expense Ledger!`);
            }
        }
    }

    async openPhoneScannerModal() {
        this.closeTopMenus();
        const existing = document.getElementById('dms-phone-modal-overlay');
        if (existing) existing.remove();

        // Fetch local LAN IP from launcher.py
        let mobileUrl = `${window.location.origin}/mobile-scan.html`;
        const candidates = [];
        if (/^https?:/i.test(window.location.protocol)) candidates.push('/api/dms/local-ip');
        candidates.push('http://127.0.0.1:8085/api/dms/local-ip', 'http://127.0.0.1:3000/api/dms/local-ip');
        for (const u of candidates) {
            try {
                const r = await fetch(u);
                if (r.ok) {
                    const j = await r.json();
                    if (j && j.success && j.mobileUrl) { mobileUrl = j.mobileUrl; break; }
                }
            } catch (e) {}
        }

        const qrUrl = `https://api.qrserver.com/v1/create-qr-code/?size=220x220&data=${encodeURIComponent(mobileUrl)}`;
        const overlay = document.createElement('div');
        overlay.id = 'dms-phone-modal-overlay';
        overlay.style.cssText = 'position:fixed; inset:0; background:rgba(2,6,23,0.88); z-index:99999; display:flex; align-items:center; justify-content:center; padding:16px;';
        overlay.onclick = (e) => { if (e.target === overlay) this.closePhoneScannerModal(); };
        overlay.innerHTML = `
            <div style="background:#0b1329; border:1.5px solid #38bdf8; border-radius:12px; width:min(460px, 95vw); padding:20px; text-align:center; box-shadow:0 20px 55px rgba(0,0,0,0.92);" onclick="event.stopPropagation();">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                    <strong style="color:#38bdf8; font-size:1rem;">📱 Phone-to-PC Wi-Fi Quick Scanner</strong>
                    <button type="button" onclick="DMS.closePhoneScannerModal()" style="background:#1e293b; border:1px solid #475569; color:#e2e8f0; border-radius:5px; padding:3px 9px; cursor:pointer; font-weight:800;">&times;</button>
                </div>
                <p style="color:#cbd5e1; font-size:0.84rem; margin:0 0 14px 0;">
                    Make sure your phone is on the <strong>same Wi-Fi</strong>, then scan this QR code with your phone camera to snap papers straight into this DMS Vault:
                </p>
                <div style="background:#fff; padding:12px; border-radius:10px; display:inline-block; margin-bottom:12px;">
                    <img src="${qrUrl}" alt="QR Code" style="width:210px; height:210px; display:block;">
                </div>
                <div style="background:#020617; border:1px solid #334155; border-radius:6px; padding:8px 10px; font-family:monospace; font-size:0.8rem; color:#38bdf8; word-break:break-all; margin-bottom:12px;">
                    ${this.escapeHtml(mobileUrl)}
                </div>
                <div id="dms-phone-poll-status" style="font-size:0.8rem; color:#34d399; font-weight:700; margin-bottom:12px;">
                    🟢 Listening for photos from your phone...
                </div>
                <div style="display:flex; justify-content:center; gap:8px;">
                    <button type="button" class="dms-btn dms-btn-blue" onclick="DMS.pollPhoneQueueNow()">🔄 Check Now</button>
                    <button type="button" class="dms-btn dms-btn-slate" onclick="DMS.closePhoneScannerModal()">Done</button>
                </div>
            </div>
        `;
        document.body.appendChild(overlay);
        this.startPhoneQueuePolling();
    }

    closePhoneScannerModal() {
        const el = document.getElementById('dms-phone-modal-overlay');
        if (el) el.remove();
        if (this._phonePollTimer) {
            clearInterval(this._phonePollTimer);
            this._phonePollTimer = null;
        }
    }

    startPhoneQueuePolling() {
        if (this._phonePollTimer) clearInterval(this._phonePollTimer);
        this.pollPhoneQueueNow();
        this._phonePollTimer = setInterval(() => this.pollPhoneQueueNow(), 2500);
    }

    async pollPhoneQueueNow() {
        const endpoints = [];
        if (/^https?:/i.test(window.location.protocol)) endpoints.push('/api/dms/phone-queue');
        endpoints.push('http://127.0.0.1:8085/api/dms/phone-queue', 'http://127.0.0.1:3000/api/dms/phone-queue');

        for (const u of endpoints) {
            try {
                const resp = await fetch(u);
                if (!resp.ok) continue;
                const data = await resp.json();
                if (data && data.success && Array.isArray(data.items) && data.items.length > 0) {
                    let count = 0;
                    for (const it of data.items) {
                        const docId = 'dms_ph_' + Date.now() + '_' + Math.floor(Math.random() * 10000);
                        await this.saveBlobToDb(docId, it.dataUrl);
                        const thumb = await this.createThumbnailDataUrl(it.dataUrl, it.mimeType || 'image/jpeg');
                        const doc = {
                            id: docId,
                            filename: it.filename || 'phone_scan.jpg',
                            mimeType: it.mimeType || 'image/jpeg',
                            sizeBytes: Math.round(((it.dataUrl || '').length * 3) / 4),
                            contentHash: this.computeContentFingerprint(it.dataUrl),
                            pinned: false,
                            thumbnail: thumb,
                            company: it.company || 'Unsorted Company',
                            header: it.header || 'General Document',
                            title: it.title || it.filename || 'Phone Scan',
                            date: it.date || new Date().toISOString().slice(0, 10),
                            dateSource: 'Phone OCR',
                            ocrText: it.ocr_text || '',
                            status: 'Inbox',
                            amount: it.amount || '',
                            dueDate: it.due_date || '',
                            tags: ['Phone Scan', ...(it.mode === 'handwriting' ? ['Handwritten'] : [])],
                            notes: '',
                            linkedTaskId: null,
                            linkedRoomKey: null,
                            linkedLevelId: null,
                            createdAt: new Date().toISOString()
                        };
                        this.applyAutoRulesToDoc(doc);
                        this.documents.unshift(doc);
                        this.selectedDocId = doc.id;
                        count++;
                    }
                    if (count > 0) {
                        this.saveDocuments(true);
                        this.renderTab();
                        const st = document.getElementById('dms-phone-poll-status');
                        if (st) st.textContent = `✓ Received ${count} new paper(s) from phone!`;
                        if (window.UI && window.UI.showToast) window.UI.showToast(`📱 Received ${count} scanned paper(s) from your phone!`);
                    }
                }
                return;
            } catch (e) {}
        }
    }

    setQuickFilter(mode) {
        this.quickFilter = mode || 'all';
        this.activeGroupValue = '__all__';
        this.renderTab();
    }

    setTagFilter(tag) {
        this.activeTagFilter = (this.activeTagFilter === tag) ? '' : (tag || '');
        this.renderTab();
    }

    togglePinDocument(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc) return;
        doc.pinned = !doc.pinned;
        this.saveDocuments(true);
        this.renderTab();
        if (window.UI && window.UI.showToast) {
            window.UI.showToast(doc.pinned ? `⭐ Pinned "${doc.title}" to top!` : `Unpinned "${doc.title}".`);
        }
    }

    computeContentFingerprint(dataUrl) {
        if (!dataUrl || typeof dataUrl !== 'string') return '';
        const len = dataUrl.length;
        const head = dataUrl.slice(0, 120);
        const mid = dataUrl.slice(Math.floor(len / 2), Math.floor(len / 2) + 120);
        const tail = dataUrl.slice(Math.max(0, len - 120));
        const sample = `${len}|${head}|${mid}|${tail}`;
        let h = 2166136261;
        for (let i = 0; i < sample.length; i++) {
            h ^= sample.charCodeAt(i);
            h = Math.imul(h, 16777619);
        }
        return `${len}_${(h >>> 0).toString(16)}`;
    }

    findDuplicateDocument(fingerprint, filename, parsed) {
        if (fingerprint) {
            const exact = this.documents.find(d => d.contentHash && d.contentHash === fingerprint);
            if (exact) return { doc: exact, reason: 'identical image/file' };
        }
        const pTitle = String(parsed?.title || '').trim().toLowerCase();
        const pDate = String(parsed?.date || '').trim();
        const pComp = String(parsed?.company || '').trim().toLowerCase();
        if (pTitle && pDate && pTitle !== 'untitled document' && pTitle !== 'scanned paper') {
            const metaDup = this.documents.find(d =>
                String(d.title || '').trim().toLowerCase() === pTitle &&
                String(d.date || '').trim() === pDate &&
                String(d.company || '').trim().toLowerCase() === pComp
            );
            if (metaDup) return { doc: metaDup, reason: 'same company, title & date' };
        }
        return null;
    }

    async openImageEditorModal(docId) {
        const doc = this.documents.find(d => d.id === docId);
        if (!doc || doc.mimeType === 'application/pdf') {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Image Editor works on photo/image documents.');
            return;
        }
        const dataUrl = (await this.loadBlobFromDb(docId)) || doc.thumbnail;
        if (!dataUrl) return;

        const existing = document.getElementById('dms-img-editor-overlay');
        if (existing) existing.remove();

        const overlay = document.createElement('div');
        overlay.id = 'dms-img-editor-overlay';
        overlay.style.cssText = 'position:fixed; inset:0; background:rgba(2,6,23,0.92); z-index:100000; display:flex; flex-direction:column;';
        overlay.innerHTML = `
            <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; padding:10px 16px; background:#0b1329; border-bottom:1px solid #334155;">
                <strong style="color:#38bdf8; font-size:0.95rem;">🎨 Edit / Highlight / Redact — ${this.escapeHtml(doc.title)}</strong>
                <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center;">
                    <button type="button" id="dms-ed-tool-redact" class="dms-btn dms-btn-amber">⬛ Redact (Black-Out)</button>
                    <button type="button" id="dms-ed-tool-highlight" class="dms-btn dms-btn-slate">🖍️ Highlight</button>
                    <button type="button" id="dms-ed-rotate" class="dms-btn dms-btn-slate">↻ Rotate 90°</button>
                    <button type="button" id="dms-ed-undo" class="dms-btn dms-btn-slate">↩️ Undo</button>
                    <button type="button" id="dms-ed-save" class="dms-btn dms-btn-green">💾 Save Edited Image</button>
                    <button type="button" id="dms-ed-close" class="dms-btn dms-btn-slate">✕ Close</button>
                </div>
            </div>
            <div style="padding:6px 16px; background:#0f172a; color:#94a3b8; font-size:0.78rem; border-bottom:1px solid #1e293b;">
                Click and drag rectangles directly on the image to <strong>Black-Out / Redact</strong> private info (account numbers, SSN, address) or <strong>Highlight</strong> key lines.
            </div>
            <div style="flex:1; overflow:auto; display:flex; align-items:center; justify-content:center; padding:16px;">
                <canvas id="dms-ed-canvas" style="max-width:92vw; max-height:78vh; border:1.5px solid #38bdf8; border-radius:6px; cursor:crosshair; background:#000;"></canvas>
            </div>
        `;
        document.body.appendChild(overlay);

        const canvas = document.getElementById('dms-ed-canvas');
        const ctx = canvas.getContext('2d');
        let tool = 'redact';
        let baseImg = new Image();
        let shapes = []; // { tool, x, y, w, h }
        let drawing = false;
        let sx = 0, sy = 0, cx = 0, cy = 0;

        const redraw = () => {
            if (!baseImg.width) return;
            canvas.width = baseImg.width;
            canvas.height = baseImg.height;
            ctx.clearRect(0, 0, canvas.width, canvas.height);
            ctx.drawImage(baseImg, 0, 0);
            const drawShape = (sh) => {
                if (sh.tool === 'redact') {
                    ctx.fillStyle = '#000000';
                    ctx.fillRect(sh.x, sh.y, sh.w, sh.h);
                } else {
                    ctx.fillStyle = 'rgba(250, 204, 21, 0.38)';
                    ctx.fillRect(sh.x, sh.y, sh.w, sh.h);
                }
            };
            shapes.forEach(drawShape);
            if (drawing) {
                drawShape({ tool, x: Math.min(sx, cx), y: Math.min(sy, cy), w: Math.abs(cx - sx), h: Math.abs(cy - sy) });
            }
        };

        baseImg.onload = () => redraw();
        baseImg.src = dataUrl;

        const toCanvasCoords = (e) => {
            const rect = canvas.getBoundingClientRect();
            const scaleX = canvas.width / rect.width;
            const scaleY = canvas.height / rect.height;
            return { x: (e.clientX - rect.left) * scaleX, y: (e.clientY - rect.top) * scaleY };
        };

        canvas.addEventListener('mousedown', (e) => {
            const pt = toCanvasCoords(e);
            drawing = true;
            sx = cx = pt.x;
            sy = cy = pt.y;
        });
        canvas.addEventListener('mousemove', (e) => {
            if (!drawing) return;
            const pt = toCanvasCoords(e);
            cx = pt.x; cy = pt.y;
            redraw();
        });
        const finishDraw = () => {
            if (!drawing) return;
            drawing = false;
            const w = Math.abs(cx - sx);
            const h = Math.abs(cy - sy);
            if (w > 4 && h > 4) {
                shapes.push({ tool, x: Math.min(sx, cx), y: Math.min(sy, cy), w, h });
            }
            redraw();
        };
        canvas.addEventListener('mouseup', finishDraw);
        canvas.addEventListener('mouseleave', finishDraw);

        const btnRedact = document.getElementById('dms-ed-tool-redact');
        const btnHigh = document.getElementById('dms-ed-tool-highlight');
        btnRedact.onclick = () => {
            tool = 'redact';
            btnRedact.className = 'dms-btn dms-btn-amber';
            btnHigh.className = 'dms-btn dms-btn-slate';
        };
        btnHigh.onclick = () => {
            tool = 'highlight';
            btnHigh.className = 'dms-btn dms-btn-amber';
            btnRedact.className = 'dms-btn dms-btn-slate';
        };
        document.getElementById('dms-ed-undo').onclick = () => {
            shapes.pop();
            redraw();
        };
        document.getElementById('dms-ed-rotate').onclick = () => {
            // Bake current canvas then rotate 90 deg clockwise
            redraw();
            const tmp = document.createElement('canvas');
            tmp.width = canvas.height;
            tmp.height = canvas.width;
            const tctx = tmp.getContext('2d');
            tctx.translate(tmp.width / 2, tmp.height / 2);
            tctx.rotate(Math.PI / 2);
            tctx.drawImage(canvas, -canvas.width / 2, -canvas.height / 2);
            shapes = [];
            const nextImg = new Image();
            nextImg.onload = () => { baseImg = nextImg; redraw(); };
            nextImg.src = tmp.toDataURL('image/jpeg', 0.92);
        };
        document.getElementById('dms-ed-save').onclick = async () => {
            redraw();
            const outUrl = canvas.toDataURL('image/jpeg', 0.9);
            await this.saveBlobToDb(docId, outUrl);
            this._blobUrlCache[docId] = outUrl;
            doc.thumbnail = await this.createThumbnailDataUrl(outUrl, 'image/jpeg');
            doc.contentHash = this.computeContentFingerprint(outUrl);
            this.saveDocuments(true);
            overlay.remove();
            this.renderTab();
            if (window.UI && window.UI.showToast) window.UI.showToast('💾 Saved edited/redacted document image!');
        };
        document.getElementById('dms-ed-close').onclick = () => overlay.remove();
    }

    openTaxExpenseReport() {
        const docs = this._getFilteredDocuments();
        const parseAmt = (v) => {
            const n = parseFloat(String(v || '').replace(/[^0-9.\-]/g, ''));
            return isNaN(n) ? 0 : n;
        };
        let grandTotal = 0, paidTotal = 0, unpaidTotal = 0;
        const byCompany = {};
        const byHeader = {};

        docs.forEach(d => {
            const amt = parseAmt(d.amount);
            grandTotal += amt;
            if (d.status === 'Paid') paidTotal += amt;
            else if (d.status !== 'Archived') unpaidTotal += amt;
            const comp = d.company || 'Unsorted Company';
            const hdr = d.header || 'General Document';
            byCompany[comp] = (byCompany[comp] || 0) + amt;
            byHeader[hdr] = (byHeader[hdr] || 0) + amt;
        });

        const fmt = (n) => '$' + n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        const esc = (s) => this.escapeHtml(s);

        const win = window.open('', '_blank');
        if (!win) {
            if (window.UI && window.UI.showToast) window.UI.showToast('⚠️ Pop-up blocked. Allow pop-ups to view printable Tax & Expense Report.');
            return;
        }
        win.document.write(`<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>DMS Tax & Expense Summary Report</title>
<style>
body { font-family: Segoe UI, Arial, sans-serif; color: #0f172a; margin: 28px; background: #fff; }
h1 { margin: 0 0 4px 0; font-size: 22px; }
.sub { color: #475569; font-size: 13px; margin-bottom: 18px; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 20px; }
.kpi { border: 1px solid #cbd5e1; border-radius: 8px; padding: 10px 14px; background: #f8fafc; }
.kpi span { display: block; font-size: 11px; color: #64748b; text-transform: uppercase; font-weight: 700; }
.kpi strong { font-size: 18px; color: #0f172a; }
.two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 20px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; margin-bottom: 18px; }
th, td { border: 1px solid #cbd5e1; padding: 7px 9px; text-align: left; }
th { background: #f1f5f9; font-weight: 700; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
.no-print { margin-bottom: 16px; }
@media print { .no-print { display: none; } body { margin: 12px; } }
</style></head><body>
<div class="no-print"><button onclick="window.print()" style="padding:8px 16px; background:#0284c7; color:#fff; border:none; border-radius:6px; font-weight:700; cursor:pointer;">🖨️ Print / Save as PDF</button></div>
<h1>📄 Document Vault — Tax &amp; Expense Summary Report</h1>
<div class="sub">Generated ${new Date().toLocaleString()} • ${docs.length} document(s) included</div>
<div class="kpis">
  <div class="kpi"><span>Documents</span><strong>${docs.length}</strong></div>
  <div class="kpi"><span>Total Amount</span><strong>${fmt(grandTotal)}</strong></div>
  <div class="kpi"><span>Paid Total</span><strong style="color:#059669;">${fmt(paidTotal)}</strong></div>
  <div class="kpi"><span>Unpaid Total</span><strong style="color:#dc2626;">${fmt(unpaidTotal)}</strong></div>
</div>
<div class="two-col">
  <div>
    <h3>Totals by Company</h3>
    <table><tr><th>Company</th><th class="num">Total</th></tr>
    ${Object.entries(byCompany).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${fmt(v)}</td></tr>`).join('')}
    </table>
  </div>
  <div>
    <h3>Totals by Category / Header</h3>
    <table><tr><th>Category</th><th class="num">Total</th></tr>
    ${Object.entries(byHeader).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${fmt(v)}</td></tr>`).join('')}
    </table>
  </div>
</div>
<h3>Itemized Document Ledger</h3>
<table>
  <tr><th>Date</th><th>Company</th><th>Category</th><th>Title</th><th>Status</th><th>Due Date</th><th class="num">Amount</th></tr>
  ${docs.map(d => `<tr>
    <td>${esc(d.date || '')}</td>
    <td>${esc(d.company || '')}</td>
    <td>${esc(d.header || '')}</td>
    <td>${esc(d.title || '')}</td>
    <td>${esc(d.status || '')}</td>
    <td>${esc(d.dueDate || '')}</td>
    <td class="num">${parseAmt(d.amount) ? fmt(parseAmt(d.amount)) : '—'}</td>
  </tr>`).join('')}
</table>
</body></html>`);
        win.document.close();
    }

    _getDueStatus(dueDateStr, status) {
        if (!dueDateStr || status === 'Paid' || status === 'Archived') return null;
        const today = new Date();
        today.setHours(0, 0, 0, 0);
        const due = new Date(dueDateStr + 'T00:00:00');
        if (isNaN(due.getTime())) return null;
        const diffDays = Math.round((due - today) / 86400000);
        if (diffDays < 0) return { type: 'overdue', label: `Overdue (${Math.abs(diffDays)}d)` };
        if (diffDays <= 7) return { type: 'soon', label: diffDays === 0 ? 'Due Today' : `Due in ${diffDays}d` };
        return null;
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
                let dataUrl = await this.readFileAsDataUrl(file);
                if (this.autoCropOnUpload && file.type && file.type.startsWith('image/')) {
                    const cropRes = await this._postDmsEndpoint('/api/dms/autocrop', { dataUrl });
                    if (cropRes && cropRes.dataUrl) dataUrl = cropRes.dataUrl;
                }
                const thumbUrl = await this.createThumbnailDataUrl(dataUrl, file.type);
                const ocrRes = await this.runServerOcr(file.name, dataUrl);
                const parsed = ocrRes || this.fallbackParseFilename(file.name);
                const contentHash = this.computeContentFingerprint(dataUrl);

                const dup = this.findDuplicateDocument(contentHash, file.name, parsed);
                if (dup) {
                    const keepDup = confirm(
                        `⚠️ Possible Duplicate Detected (${dup.reason}):\n\n` +
                        `Already in Vault: "${dup.doc.title}" (${dup.doc.company}, ${dup.doc.date})\n\n` +
                        `Click OK to add anyway, or Cancel to skip this duplicate.`
                    );
                    if (!keepDup) continue;
                }

                const docId = 'dms_' + Date.now() + '_' + Math.floor(Math.random() * 10000);
                await this.saveBlobToDb(docId, dataUrl);

                const doc = {
                    id: docId,
                    filename: file.name,
                    mimeType: file.type || (file.name.toLowerCase().endsWith('.pdf') ? 'application/pdf' : 'image/jpeg'),
                    sizeBytes: file.size || 0,
                    contentHash,
                    pinned: false,
                    thumbnail: thumbUrl,
                    company: parsed.company || (this.ocrMode === 'handwriting' ? 'Handwritten Notes' : 'Unsorted Company'),
                    header: parsed.header || (this.ocrMode === 'handwriting' ? 'Handwritten Notes' : 'General Document'),
                    title: parsed.title || file.name,
                    date: parsed.date || new Date().toISOString().slice(0, 10),
                    dateSource: parsed.date_source || 'Auto',
                    ocrText: parsed.ocr_text || '',
                    status: 'Inbox',
                    amount: parsed.amount || '',
                    dueDate: parsed.due_date || '',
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

                this.applyAutoRulesToDoc(doc);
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
        if (doc.isTrashed) {
            return this.permanentlyDeleteDocument(docId);
        }
        doc.isTrashed = true;
        doc.trashedAt = new Date().toISOString();
        if (this.selectedDocId === docId) {
            const firstActive = this.documents.find(d => !d.isTrashed);
            this.selectedDocId = firstActive ? firstActive.id : null;
        }
        this.saveDocuments(true);
        this.renderTab();
        if (window.UI && window.UI.showToast) window.UI.showToast(`🗑️ Moved "${doc.title}" to Trash (can restore anytime).`);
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
            if (ocrRes.amount && !doc.amount) doc.amount = ocrRes.amount;
            if (ocrRes.due_date && !doc.dueDate) doc.dueDate = ocrRes.due_date;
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
        const viewingTrash = this.quickFilter === 'trash';
        let list = this.documents.filter(doc => {
            if (viewingTrash) {
                if (!doc.isTrashed) return false;
            } else {
                if (doc.isTrashed) return false;
            }
            if (this.quickFilter === 'inbox' && (doc.status || 'Inbox') !== 'Inbox') return false;
            if (this.quickFilter === 'action' && doc.status !== 'Action Required') return false;
            if (this.quickFilter === 'due' && !this._getDueStatus(doc.dueDate, doc.status)) return false;
            if (this.quickFilter === 'pinned' && !doc.pinned) return false;
            if (this.activeTagFilter && !(doc.tags || []).includes(this.activeTagFilter)) return false;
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
        const pinCmp = (a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0);
        if (this.sortBy === 'date_asc') {
            list.sort((a, b) => pinCmp(a, b) || String(a.date || '').localeCompare(String(b.date || '')));
        } else if (this.sortBy === 'company') {
            list.sort((a, b) => pinCmp(a, b) || String(a.company || '').localeCompare(String(b.company || '')));
        } else if (this.sortBy === 'title') {
            list.sort((a, b) => pinCmp(a, b) || String(a.title || '').localeCompare(String(b.title || '')));
        } else {
            list.sort((a, b) => pinCmp(a, b) || String(b.date || '').localeCompare(String(a.date || '')));
        }
        return list;
    }

    renderTab(containerId = null) {
        if (containerId) this._containerId = containerId;
        const container = document.getElementById(this._containerId);
        if (!container) return;

        // Build folder counts (active non-trashed docs only)
        const activeDocs = this.documents.filter(d => !d.isTrashed);
        const trashedCount = this.documents.length - activeDocs.length;
        const groupCounts = new Map();
        activeDocs.forEach(d => {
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

        const inboxCount = activeDocs.filter(d => (d.status || 'Inbox') === 'Inbox').length;
        const actionCount = activeDocs.filter(d => d.status === 'Action Required').length;
        const dueCount = activeDocs.filter(d => !!this._getDueStatus(d.dueDate, d.status)).length;
        const pinnedCount = activeDocs.filter(d => !!d.pinned).length;
        const allTags = Array.from(new Set(activeDocs.flatMap(d => d.tags || []))).sort();
        const unpaidTotal = activeDocs.reduce((sum, d) => {
            if (d.status === 'Paid' || d.status === 'Archived') return sum;
            const n = parseFloat(String(d.amount || '').replace(/[^0-9.\-]/g, ''));
            return sum + (isNaN(n) ? 0 : n);
        }, 0);
        const selCount = this.selectedDocIds.size;
        const allFilteredSelected = filtered.length > 0 && filtered.every(d => this.selectedDocIds.has(d.id));

        container.innerHTML = `
            <div class="dms-root">
                <!-- Dashboard KPI Summary Bar -->
                <div class="dms-kpi-bar">
                    <button type="button" class="dms-kpi-card ${this.quickFilter === 'all' ? 'active' : ''}" onclick="DMS.setQuickFilter('all')">
                        <span class="dms-kpi-label">📄 Total Docs</span>
                        <strong class="dms-kpi-val" style="color:#38bdf8;">${this.documents.length}</strong>
                    </button>
                    <button type="button" class="dms-kpi-card ${this.quickFilter === 'inbox' ? 'active' : ''}" onclick="DMS.setQuickFilter('inbox')">
                        <span class="dms-kpi-label">📥 Inbox</span>
                        <strong class="dms-kpi-val" style="color:#fbbf24;">${inboxCount}</strong>
                    </button>
                    <button type="button" class="dms-kpi-card ${this.quickFilter === 'action' ? 'active' : ''}" onclick="DMS.setQuickFilter('action')">
                        <span class="dms-kpi-label">⚠️ Action Required</span>
                        <strong class="dms-kpi-val" style="color:#f87171;">${actionCount}</strong>
                    </button>
                    <button type="button" class="dms-kpi-card ${this.quickFilter === 'due' ? 'active' : ''}" onclick="DMS.setQuickFilter('due')">
                        <span class="dms-kpi-label">⏰ Due Soon / Overdue</span>
                        <strong class="dms-kpi-val" style="color:${dueCount > 0 ? '#ef4444' : '#94a3b8'};">${dueCount}</strong>
                    </button>
                    <button type="button" class="dms-kpi-card ${this.quickFilter === 'pinned' ? 'active' : ''}" onclick="DMS.setQuickFilter('pinned')">
                        <span class="dms-kpi-label">⭐ Pinned</span>
                        <strong class="dms-kpi-val" style="color:#facc15;">${pinnedCount}</strong>
                    </button>
                    <div class="dms-kpi-card dms-kpi-static">
                        <span class="dms-kpi-label">💲 Unpaid Total</span>
                        <strong class="dms-kpi-val" style="color:#34d399;">$${unpaidTotal.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong>
                    </div>
                </div>

                <!-- Top Action & Dropzone Bar -->
                <div class="dms-top-bar">
                    <div class="dms-dropzone" id="dms-dropzone"
                         onclick="document.getElementById('dms-file-input').click()"
                         ondragover="event.preventDefault(); this.classList.add('drag-over');"
                         ondragleave="this.classList.remove('drag-over');"
                         ondrop="event.preventDefault(); this.classList.remove('drag-over'); DMS.handleFilesUpload(event.dataTransfer.files);">
                        <input type="file" id="dms-file-input" multiple accept="image/*,application/pdf" style="display:none;" onchange="DMS.handleFilesUpload(this.files); this.value='';">
                        <input type="file" id="dms-folder-input" webkitdirectory directory multiple style="display:none;" onchange="DMS.handleFilesUpload(this.files, 'Folder Import'); this.value='';">
                        <input type="file" id="dms-vault-restore-input" accept=".json,application/json" style="display:none;" onchange="DMS.importFullVaultBackup(this.files); this.value='';">
                        ${this.isProcessingUpload ? `
                            <div style="font-weight:800; color:#38bdf8; font-size:0.92rem;">⏳ ${this.escapeHtml(this.uploadProgressText || 'Scanning papers with OCR...')}</div>
                        ` : `
                            <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
                                <span style="font-size:1.5rem;">📸</span>
                                <div>
                                    <strong style="color:#f8fafc; font-size:0.92rem;">Drop Phone / Camera Paper Photos or PDFs Here (or Click to Upload)</strong>
                                    <div style="color:#94a3b8; font-size:0.78rem;">Auto-reads Company, Header, Title &amp; Date, auto-proofreads spelling, and files into your Vault</div>
                                </div>
                            </div>
                        `}
                    </div>
                    <div class="dms-top-actions">
                        <!-- Menu 1: Capture -->
                        <div class="dms-menu-wrap">
                            <button type="button" class="dms-btn dms-btn-blue" onclick="DMS.toggleTopMenu('capture', event)">
                                📸 Capture ▾
                            </button>
                            ${this.openMenu === 'capture' ? `
                                <div class="dms-dropdown-menu" onclick="event.stopPropagation();">
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); DMS.capturePcScreenSnapshot();">🖥️ PC Screen Snapshot</button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); DMS.pasteFromClipboardButton();">📋 Paste Clipboard (Ctrl+V)</button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); DMS.openWebcamSnapshotModal();">📷 Webcam Capture</button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.openPhoneScannerModal();">📱 Phone Wi-Fi Scanner (QR)</button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); document.getElementById('dms-folder-input').click();">📁 Import Whole PC Folder</button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); DMS.createManualDocument();">➕ Manual Document Entry</button>
                                </div>
                            ` : ''}
                        </div>

                        <!-- Menu 2: OCR & Rules -->
                        <div class="dms-menu-wrap">
                            <button type="button" class="dms-btn ${this.ocrMode === 'handwriting' || this.autoCropOnUpload || this.getGeminiApiKey() ? 'dms-btn-amber' : 'dms-btn-slate'}" onclick="DMS.toggleTopMenu('ocr', event)">
                                ⚙️ OCR &amp; Rules ▾
                            </button>
                            ${this.openMenu === 'ocr' ? `
                                <div class="dms-dropdown-menu" onclick="event.stopPropagation();">
                                    <button type="button" class="dms-dd-item" onclick="DMS.toggleAutoCropMode();">✂️ Auto-Crop Scan: <strong>${this.autoCropOnUpload ? 'ON' : 'OFF'}</strong></button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.toggleOcrMode();">✍️ Handwriting OCR: <strong>${this.ocrMode === 'handwriting' ? 'ON' : 'OFF'}</strong></button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); DMS.promptSetGeminiApiKey();">${this.getGeminiApiKey() ? '✨ AI Vision Key: ON (Edit)' : '🔑 Add AI Handwriting Key'}</button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); DMS.openAutoRulesModal();">⚙️ Smart Auto-Filing Rules (${this.autoRules.length})</button>
                                </div>
                            ` : ''}
                        </div>

                        <!-- Menu 3: Export & Backup -->
                        <div class="dms-menu-wrap">
                            <button type="button" class="dms-btn dms-btn-slate" onclick="DMS.toggleTopMenu('export', event)">
                                📦 Export &amp; Backup ▾
                            </button>
                            ${this.openMenu === 'export' ? `
                                <div class="dms-dropdown-menu" onclick="event.stopPropagation();">
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); DMS.openTaxExpenseReport();">🧾 Printable Tax &amp; Expense Report</button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); DMS.exportCsvIndex();">📊 Export Index as CSV</button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); DMS.exportFullVaultBackup();">💾 Full Vault Backup (.json)</button>
                                    <button type="button" class="dms-dd-item" onclick="DMS.closeTopMenus(); document.getElementById('dms-vault-restore-input').click();">📥 Restore Vault Backup</button>
                                </div>
                            ` : ''}
                        </div>

                        <button type="button" class="dms-btn dms-btn-green" onclick="DMS.openPaperworkProjectSidebar()" title="Switch Projects &amp; Tasks sidebar to Paperwork &amp; Admin">
                            📄 Paperwork &amp; Admin
                        </button>
                    </div>
                </div>

                ${selCount > 0 ? `
                    <div class="dms-bulk-bar">
                        <strong style="color:#38bdf8; font-size:0.84rem;">☑️ ${selCount} Selected</strong>
                        <button type="button" class="dms-btn dms-btn-blue" onclick="DMS.bundleSelectedToPdfCopy()" title="Combine selected photo pages into a single multi-page PDF copy inside DMS">
                            📚 Bundle → Multi-Page PDF Copy
                        </button>
                        <button type="button" class="dms-btn dms-btn-green" onclick="DMS.bulkFileToPaperwork()">
                            📂 Bulk File to Paperwork
                        </button>
                        <select onchange="if(this.value){ DMS.bulkSetStatus(this.value); this.value=''; }" style="background:#0f172a; border:1px solid #334155; color:#fff; border-radius:6px; padding:6px 9px; font-size:0.78rem; font-weight:700; cursor:pointer;">
                            <option value="">🏷️ Bulk Set Status...</option>
                            <option value="Inbox">Inbox</option>
                            <option value="Filed">Filed</option>
                            <option value="Action Required">Action Required</option>
                            <option value="Paid">Paid</option>
                            <option value="Archived">Archived</option>
                        </select>
                        <button type="button" class="dms-btn" style="background:#991b1b; border-color:#f87171;" onclick="DMS.bulkDeleteSelected()">
                            🗑️ Delete Selected
                        </button>
                        <button type="button" class="dms-btn dms-btn-slate" onclick="DMS.clearBulkSelection()" style="margin-left:auto;">
                            ✕ Clear Selection
                        </button>
                    </div>
                ` : ''}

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
                            <div class="dms-folder-item ${this.activeGroupValue === '__all__' && this.quickFilter !== 'trash' ? 'active' : ''}" onclick="DMS.quickFilter='all'; DMS.selectGroupValue('__all__')">
                                <span>🗂️ All Documents</span>
                                <span class="dms-count-pill">${activeDocs.length}</span>
                            </div>
                            ${sortedGroups.map(([name, cnt]) => `
                                <div class="dms-folder-item ${this.activeGroupValue === name && this.quickFilter !== 'trash' ? 'active' : ''}" onclick="DMS.quickFilter='all'; DMS.selectGroupValue('${this.escapeHtml(name).replace(/'/g, "\\'")}')">
                                    <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">📁 ${this.escapeHtml(name)}</span>
                                    <span class="dms-count-pill">${cnt}</span>
                                </div>
                            `).join('')}
                            <div class="dms-folder-item dms-folder-trash ${this.quickFilter === 'trash' ? 'active' : ''}" onclick="DMS.setQuickFilter('trash')" style="margin-top:8px; border-top:1px solid #1e293b; padding-top:9px; color:#fca5a5;">
                                <span>🗑️ Trash / Recycle Bin</span>
                                <span class="dms-count-pill">${trashedCount}</span>
                            </div>
                            ${this.quickFilter === 'trash' && trashedCount > 0 ? `
                                <button type="button" class="dms-mini-btn dms-mini-danger" onclick="DMS.emptyTrash()" style="margin-top:4px; width:100%;">🔥 Empty Trash</button>
                            ` : ''}
                        </div>
                    </div>

                    <!-- CENTER: Search & Document List -->
                    <div class="dms-list-pane">
                        <div class="dms-search-bar">
                            <label style="display:inline-flex; align-items:center; gap:4px; font-size:0.75rem; color:#94a3b8; cursor:pointer; white-space:nowrap;" title="Select all shown documents for bulk actions or multi-page PDF bundling">
                                <input type="checkbox" ${allFilteredSelected ? 'checked' : ''} onchange="DMS.toggleSelectAllFiltered(this.checked)" style="width:15px; height:15px; accent-color:#38bdf8; cursor:pointer;">
                                All
                            </label>
                            <input type="text" id="dms-search-input" value="${this.escapeHtml(this.searchQuery)}" placeholder="🔍 Search company, title, date, tags, or OCR text..." oninput="DMS.onSearchInput(this.value)">
                            <select onchange="DMS.setSortBy(this.value)" title="Sort documents">
                                <option value="date_desc" ${this.sortBy === 'date_desc' ? 'selected' : ''}>Newest Date</option>
                                <option value="date_asc" ${this.sortBy === 'date_asc' ? 'selected' : ''}>Oldest Date</option>
                                <option value="company" ${this.sortBy === 'company' ? 'selected' : ''}>Company A–Z</option>
                                <option value="title" ${this.sortBy === 'title' ? 'selected' : ''}>Title A–Z</option>
                            </select>
                            <div style="display:inline-flex; gap:2px; flex-shrink:0;">
                                <button type="button" class="dms-mini-btn" onclick="DMS.setViewMode('list')" title="List View" style="${this.viewMode === 'list' ? 'background:#0284c7; border-color:#38bdf8; color:#fff;' : ''}">☰</button>
                                <button type="button" class="dms-mini-btn" onclick="DMS.setViewMode('grid')" title="Gallery Grid View" style="${this.viewMode === 'grid' ? 'background:#0284c7; border-color:#38bdf8; color:#fff;' : ''}">⊞</button>
                            </div>
                        </div>
                        ${allTags.length > 0 ? `
                            <div class="dms-tag-pills-bar">
                                <span style="font-size:0.7rem; font-weight:800; color:#64748b;">🔖 Tags:</span>
                                ${allTags.map(tag => `
                                    <button type="button" class="dms-tag-pill ${this.activeTagFilter === tag ? 'active' : ''}" onclick="DMS.setTagFilter('${this.escapeHtml(tag).replace(/'/g, "\\'")}')">${this.escapeHtml(tag)}</button>
                                `).join('')}
                                ${this.activeTagFilter ? `<button type="button" class="dms-tag-pill" onclick="DMS.setTagFilter('')" style="border-color:#ef4444; color:#fca5a5;">✕ Clear</button>` : ''}
                            </div>
                        ` : ''}
                        <div class="dms-doc-cards ${this.viewMode === 'grid' ? 'is-grid-view' : ''}">
                            ${filtered.length === 0 ? `
                                <div class="dms-empty-state">
                                    <div style="font-size:2.2rem; margin-bottom:8px;">📄</div>
                                    <strong>No documents here yet</strong>
                                    <div style="font-size:0.82rem; color:#94a3b8; margin-top:4px;">Drop photos of invoices, receipts, bills, permits, or PDFs into the upload bar above to auto-organize them!</div>
                                </div>
                            ` : filtered.map(doc => {
                                const isSel = doc.id === this.selectedDocId;
                                const isChecked = this.selectedDocIds.has(doc.id);
                                const stColor = statusColors[doc.status] || '#94a3b8';
                                const dueInfo = this._getDueStatus(doc.dueDate, doc.status);
                                return `
                                    <div class="dms-doc-row ${isSel ? 'selected' : ''}" onclick="DMS.selectDoc('${doc.id}')">
                                        <input type="checkbox" ${isChecked ? 'checked' : ''} onclick="event.stopPropagation();" onchange="DMS.toggleSelectDocCheckbox('${doc.id}', this.checked)" title="Select for bulk actions or multi-page PDF bundle" style="width:16px; height:16px; accent-color:#38bdf8; cursor:pointer; flex-shrink:0;">
                                        <button type="button" onclick="event.stopPropagation(); DMS.togglePinDocument('${doc.id}')" title="${doc.pinned ? 'Unpin favorite' : 'Pin to top'}" style="background:transparent; border:none; cursor:pointer; font-size:0.95rem; padding:0; flex-shrink:0; opacity:${doc.pinned ? '1' : '0.38'};">${doc.pinned ? '⭐' : '☆'}</button>
                                        <div class="dms-doc-thumb">
                                            ${doc.thumbnail ? `<img src="${doc.thumbnail}" alt="">` : `<span>${doc.mimeType === 'application/pdf' ? '📕' : '📄'}</span>`}
                                        </div>
                                        <div class="dms-doc-meta">
                                            <div class="dms-doc-title-line">
                                                <strong class="dms-doc-title">${doc.mimeType === 'application/pdf' ? '📕 ' : ''}${this.escapeHtml(doc.title)}</strong>
                                                <div style="display:inline-flex; gap:4px; align-items:center; flex-shrink:0;">
                                                    ${dueInfo ? `<span class="dms-status-badge" style="border-color:${dueInfo.type === 'overdue' ? '#ef4444' : '#f59e0b'}; color:${dueInfo.type === 'overdue' ? '#fca5a5' : '#fde68a'}; background:${dueInfo.type === 'overdue' ? 'rgba(239,68,68,0.2)' : 'rgba(245,158,11,0.18)'};">⏰ ${dueInfo.label}</span>` : ''}
                                                    <span class="dms-status-badge" style="border-color:${stColor}; color:${stColor};">${this.escapeHtml(doc.status || 'Inbox')}</span>
                                                </div>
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
                                <strong style="color:#38bdf8; font-size:0.9rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; display:block;">${this.escapeHtml(activeDoc.title)}</strong>
                                <div class="dms-inspector-actions">
                                    <button type="button" class="dms-mini-btn" onclick="DMS.togglePinDocument('${activeDoc.id}')" title="${activeDoc.pinned ? 'Unpin' : 'Pin to top'}">${activeDoc.pinned ? '⭐' : '☆'}</button>
                                    ${activeDoc.mimeType !== 'application/pdf' ? `<button type="button" class="dms-mini-btn" onclick="DMS.openImageEditorModal('${activeDoc.id}')" title="Rotate, Highlight, or Black-Out Redact sensitive info">🎨 Edit/Redact</button>` : ''}
                                    ${activeDoc.mimeType !== 'application/pdf' ? `<button type="button" class="dms-mini-btn" onclick="DMS.autoCropDocument('${activeDoc.id}')" title="Auto-crop &amp; flatten desk background like CamScanner">✂️ Crop</button>` : ''}
                                    ${activeDoc.mimeType !== 'application/pdf' ? `<button type="button" class="dms-mini-btn" onclick="DMS.bundleSelectedToPdfCopy(['${activeDoc.id}'])" title="Save a PDF copy of this document inside DMS" style="border-color:#38bdf8; color:#7dd3fc;">📕 PDF Copy</button>` : ''}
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

                            <!-- Sync to Paperwork & Admin + Finance Ledger CTA -->
                            ${activeDoc.isTrashed ? `
                                <div style="display:flex; gap:6px; margin-bottom:10px;">
                                    <button type="button" class="dms-btn dms-btn-green" style="flex:1;" onclick="DMS.restoreDocumentFromTrash('${activeDoc.id}')">↩️ Restore from Trash</button>
                                    <button type="button" class="dms-btn" style="background:#991b1b; border-color:#f87171;" onclick="DMS.permanentlyDeleteDocument('${activeDoc.id}')">🔥 Delete Forever</button>
                                </div>
                            ` : `
                                <div style="display:flex; gap:6px; margin-bottom:10px; flex-wrap:wrap;">
                                    <button type="button" class="dms-btn dms-btn-green" style="flex:1;" onclick="DMS.syncDocumentToPaperworkProject('${activeDoc.id}', false)">
                                        ${activeDoc.linkedTaskId ? '🔄 Update Paperwork' : '📂 File to Paperwork'}
                                    </button>
                                    <button type="button" class="dms-btn dms-btn-amber" onclick="DMS.syncDocumentToPaperworkProject('${activeDoc.id}', true)" title="File and open in Paperwork &amp; Admin">
                                        ↗ Open
                                    </button>
                                    <button type="button" class="dms-btn dms-btn-blue" onclick="DMS.logDocumentToFinanceLedger('${activeDoc.id}')" title="Log this receipt/bill into HouseSimulator Finance &amp; Expense Ledger">
                                        ${activeDoc.loggedExpenseId ? '✓ In Finance' : '🏦 Log to Finance'}
                                    </button>
                                </div>
                            `}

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
