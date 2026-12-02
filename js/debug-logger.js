// =========================================================================
// 🛠️ JYPSY JACK'S SHACK v8 // COMPREHENSIVE DEBUG LOG & ERROR TRACKING ENGINE
// =========================================================================
// Captures and persists every Sync action, HTTP request, Hydration event,
// Tab render, and JavaScript error across desktop .exe and remote web visitors.
// Automatically reports critical errors and sync events to the server.
// =========================================================================

(function() {
    'use strict';

    class JackDebugLogger {
        constructor() {
            this.maxEntries = 500;
            this.logs = [];
            this.errorCount = 0;
            this.listeners = [];
            this._loadLogsFromStorage();
            this._setupGlobalErrorHandlers();
            this.log('System', 'Debug Logging Engine initialized on ' + (typeof window !== 'undefined' ? window.location.hostname : 'standalone'), {
                userAgent: typeof navigator !== 'undefined' ? navigator.userAgent : '',
                href: typeof window !== 'undefined' ? window.location.href : '',
                isRemoteWeb: this.isRemoteWeb()
            });
        }

        isRemoteWeb() {
            if (typeof window === 'undefined' || !window.location) return false;
            const h = window.location.hostname;
            return h !== '127.0.0.1' && h !== 'localhost';
        }

        getCentralTimeFormatted(date = new Date()) {
            const d = (date instanceof Date) ? date : new Date(date);
            try {
                const parts = new Intl.DateTimeFormat('en-US', {
                    timeZone: 'America/Chicago',
                    year: 'numeric',
                    month: '2-digit',
                    day: '2-digit',
                    hour: '2-digit',
                    minute: '2-digit',
                    second: '2-digit',
                    hour12: false
                }).formatToParts(d);
                const mapping = {};
                parts.forEach(p => mapping[p.type] = p.value);
                const yyyy = mapping.year;
                const mm = mapping.month;
                const dd = mapping.day;
                const hh = mapping.hour;
                const min = mapping.minute;
                const ss = mapping.second;
                return {
                    fullDate: `${yyyy}-${mm}-${dd}`,
                    militaryTime: `${hh}:${min}:${ss}`,
                    formatted: `${yyyy}-${mm}-${dd} ${hh}:${min}:${ss} CT`
                };
            } catch (e) {
                const iso = d.toISOString();
                return {
                    fullDate: iso.slice(0, 10),
                    militaryTime: iso.slice(11, 19),
                    formatted: iso.slice(0, 19).replace('T', ' ') + ' UTC'
                };
            }
        }

        _loadLogsFromStorage() {
            if (typeof localStorage === 'undefined') return;
            try {
                const raw = localStorage.getItem('jack_debug_log');
                if (raw) {
                    const parsed = JSON.parse(raw);
                    if (Array.isArray(parsed)) {
                        this.logs = parsed.slice(-this.maxEntries);
                        this.errorCount = this.logs.filter(l => l.level === 'ERROR').length;
                    }
                }
            } catch (e) {
                this.logs = [];
            }
        }

        _persistLogs() {
            if (typeof localStorage === 'undefined') return;
            try {
                localStorage.setItem('jack_debug_log', JSON.stringify(this.logs.slice(-this.maxEntries)));
            } catch (e) {
                // If quota exceeded, prune half and retry
                try {
                    this.logs = this.logs.slice(-100);
                    localStorage.setItem('jack_debug_log', JSON.stringify(this.logs));
                } catch (e2) {}
            }
        }

        _addEntry(level, category, message, details = null) {
            const now = Date.now();
            const ct = this.getCentralTimeFormatted(now);
            const entry = {
                id: 'log_' + now + '_' + Math.random().toString(36).substr(2, 5),
                timestamp: now,
                timeCT: ct.formatted,
                militaryTime: ct.militaryTime,
                level: String(level).toUpperCase(),
                category: String(category || 'General'),
                message: String(message || ''),
                details: details ? (typeof details === 'object' ? details : { raw: String(details) }) : null,
                isRemote: this.isRemoteWeb()
            };

            if (entry.level === 'ERROR') {
                this.errorCount++;
            }

            this.logs.push(entry);
            if (this.logs.length > this.maxEntries) {
                this.logs.shift();
            }

            this._persistLogs();
            this._notifyListeners(entry);

            // Print cleanly to browser console
            const prefix = `[${ct.militaryTime} CT] [${entry.level}] [${entry.category}]`;
            if (entry.level === 'ERROR') {
                console.error(prefix, entry.message, details || '');
            } else if (entry.level === 'WARN') {
                console.warn(prefix, entry.message, details || '');
            } else {
                console.log(prefix, entry.message, details || '');
            }

            // Asynchronously report critical errors & sync events to server
            if (entry.level === 'ERROR' || entry.level === 'SYNC' || entry.category === 'Hydrate') {
                this.reportToServer(entry);
            }

            return entry;
        }

        log(category, message, details = null) {
            return this._addEntry('INFO', category, message, details);
        }

        sync(category, message, details = null) {
            return this._addEntry('SYNC', category, message, details);
        }

        hydrate(category, message, details = null) {
            return this._addEntry('HYDRATE', category, message, details);
        }

        warn(category, message, details = null) {
            return this._addEntry('WARN', category, message, details);
        }

        error(category, message, errorObj = null) {
            let details = null;
            if (errorObj instanceof Error) {
                details = {
                    name: errorObj.name,
                    message: errorObj.message,
                    stack: errorObj.stack
                };
            } else if (typeof errorObj === 'object' && errorObj !== null) {
                details = errorObj;
            } else if (errorObj !== null && errorObj !== undefined) {
                details = { info: String(errorObj) };
            }
            return this._addEntry('ERROR', category, message, details);
        }

        async reportToServer(entry) {
            if (typeof fetch === 'undefined') return;
            try {
                const payload = {
                    entry,
                    clientInfo: {
                        hostname: typeof window !== 'undefined' ? window.location.hostname : '',
                        href: typeof window !== 'undefined' ? window.location.href : '',
                        isRemote: this.isRemoteWeb(),
                        userAgent: typeof navigator !== 'undefined' ? navigator.userAgent : ''
                    }
                };
                fetch('/api/debug/log', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                }).catch(() => {});
            } catch (e) {}
        }

        _setupGlobalErrorHandlers() {
            if (typeof window === 'undefined') return;

            // 1. Unhandled runtime JS exceptions
            window.addEventListener('error', (event) => {
                const filename = event.filename ? event.filename.split('/').pop().split('\\').pop() : 'unknown';
                const msg = event.message || 'Script error';
                const loc = `${filename}:${event.lineno || 0}:${event.colno || 0}`;
                this.error('RuntimeError', `${msg} (at ${loc})`, {
                    message: msg,
                    filename: event.filename,
                    line: event.lineno,
                    col: event.colno,
                    error: event.error ? (event.error.stack || event.error.message) : null
                });
            });

            // 2. Unhandled Promise Rejections (e.g. failed fetch calls)
            window.addEventListener('unhandledrejection', (event) => {
                let reasonStr = 'Unknown Promise Rejection';
                let details = null;
                if (event.reason) {
                    if (event.reason instanceof Error) {
                        reasonStr = event.reason.message;
                        details = { name: event.reason.name, stack: event.reason.stack };
                    } else if (typeof event.reason === 'object') {
                        reasonStr = JSON.stringify(event.reason);
                        details = event.reason;
                    } else {
                        reasonStr = String(event.reason);
                        details = { raw: reasonStr };
                    }
                }
                this.error('UnhandledPromise', `Promise rejected: ${reasonStr}`, details);
            });
        }

        subscribe(listener) {
            if (typeof listener === 'function') {
                this.listeners.push(listener);
            }
        }

        _notifyListeners(entry) {
            this.listeners.forEach(fn => {
                try { fn(entry, this.logs); } catch (e) {}
            });
        }

        getLogs() {
            return [...this.logs];
        }

        getErrorCount() {
            return this.logs.filter(l => l.level === 'ERROR').length;
        }

        clearLogs() {
            this.logs = [];
            this.errorCount = 0;
            if (typeof localStorage !== 'undefined') {
                try { localStorage.removeItem('jack_debug_log'); } catch (e) {}
            }
            this._notifyListeners({ level: 'INFO', category: 'System', message: 'Debug log cleared by user' });
            this.log('System', 'Debug log cleared by user');
        }

        getFormattedLogText() {
            const lines = [];
            lines.push('========================================================================');
            lines.push("  JYPSY JACK'S SHACK v8 // COMPREHENSIVE DEBUG & SYNC DIAGNOSTIC LOG");
            lines.push('========================================================================');
            lines.push(`Generated      : ${this.getCentralTimeFormatted().formatted}`);
            lines.push(`Hostname       : ${typeof window !== 'undefined' ? window.location.hostname : 'standalone'}`);
            lines.push(`Full URL       : ${typeof window !== 'undefined' ? window.location.href : 'N/A'}`);
            lines.push(`Role           : ${this.isRemoteWeb() ? 'Remote Web Visitor (Friend PC)' : 'Local Host Server (Alan PC)'}`);
            lines.push(`Total Entries  : ${this.logs.length}`);
            lines.push(`Total Errors   : ${this.getErrorCount()}`);
            lines.push('------------------------------------------------------------------------');
            lines.push('TIME (CT)              LEVEL     CATEGORY        MESSAGE');
            lines.push('------------------------------------------------------------------------');

            this.logs.forEach(l => {
                const lvl = (l.level + '     ').slice(0, 9);
                const cat = (l.category + '               ').slice(0, 15);
                lines.push(`[${l.timeCT}] [${lvl}] [${cat}] ${l.message}`);
                if (l.details) {
                    try {
                        const dStr = JSON.stringify(l.details, null, 2);
                        const indented = dStr.split('\n').map(sub => '    ' + sub).join('\n');
                        lines.push(indented);
                    } catch (e) {}
                }
            });
            lines.push('========================================================================');
            lines.push('END OF DEBUG LOG');
            lines.push('========================================================================');
            return lines.join('\n');
        }

        copyToClipboard() {
            const text = this.getFormattedLogText();
            if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
                return navigator.clipboard.writeText(text);
            }
            // Fallback for older browsers
            const ta = document.createElement('textarea');
            ta.value = text;
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.select();
            document.execCommand('copy');
            document.body.removeChild(ta);
            return Promise.resolve();
        }

        downloadLogFile() {
            const text = this.getFormattedLogText();
            const ct = this.getCentralTimeFormatted();
            const filename = `JypsyJack_DebugLog_${ct.fullDate}_${ct.militaryTime.replace(/:/g, '')}.txt`;
            const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = filename;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            setTimeout(() => URL.revokeObjectURL(url), 2000);
        }
    }

    const instance = new JackDebugLogger();
    if (typeof window !== 'undefined') {
        window.JackDebug = instance;
    }
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = { JackDebugLogger, JackDebug: instance };
    }
})();
