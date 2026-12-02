const getStorageAPI = (storage) => {
    if (!storage) {
        return {
            getItem: () => null,
            setItem: () => {},
            removeItem: () => {}
        };
    }
    return storage;
};

const STORAGE_KEY = 'gptLongTermMemory';

const sanitise = (value) => {
    if (!value) return '';
    return String(value).replace(/[\s\n]+/g, ' ').trim();
};

const truncate = (text, maxLength) => {
    if (!text) return '';
    if (text.length <= maxLength) return text;
    return `${text.slice(0, maxLength - 1)}…`;
};

export function createMemoryVault({
    storage = typeof window !== 'undefined' ? window.localStorage : undefined,
    maxEntries = 40
} = {}) {
    const storageAPI = getStorageAPI(storage);

    const read = () => {
        try {
            const stored = storageAPI.getItem(STORAGE_KEY);
            if (!stored) return [];
            const parsed = JSON.parse(stored);
            if (!Array.isArray(parsed)) return [];
            return parsed;
        } catch (error) {
            return [];
        }
    };

    const write = (entries) => {
        try {
            storageAPI.setItem(STORAGE_KEY, JSON.stringify(entries.slice(-maxEntries)));
            return true;
        } catch (error) {
            return false;
        }
    };

    const remember = ({ user, assistant, timestamp = new Date().toISOString() }) => {
        const cleanUser = sanitise(user);
        const cleanAssistant = sanitise(assistant);
        if (!cleanUser && !cleanAssistant) {
            return;
        }
        const entries = read();
        entries.push({ user: cleanUser, assistant: cleanAssistant, timestamp });
        write(entries);
    };

    const clear = () => {
        try {
            storageAPI.removeItem(STORAGE_KEY);
        } catch (error) {
            // ignore
        }
    };

    const replaceAll = (entries) => {
        if (!Array.isArray(entries)) throw new TypeError('Backup entries must be an array');
        const clean = entries.map((entry) => {
            if (!entry || typeof entry !== 'object' ||
                typeof entry.user !== 'string' ||
                typeof entry.assistant !== 'string' ||
                typeof entry.timestamp !== 'string' ||
                Number.isNaN(Date.parse(entry.timestamp))) {
                throw new TypeError('Backup contains an invalid memory entry');
            }
            return {
                user: sanitise(entry.user),
                assistant: sanitise(entry.assistant),
                timestamp: entry.timestamp
            };
        });
        if (!write(clean)) {
            throw new Error('Unable to write restored memory to browser storage');
        }
    };

    const requireCrypto = () => {
        if (!globalThis.crypto?.subtle || !globalThis.crypto?.getRandomValues) {
            throw new Error('Web Crypto is unavailable; use a secure HTTPS context or a supported browser');
        }
        return globalThis.crypto;
    };

    const toBase64 = (bytes) => {
        let binary = '';
        for (const byte of bytes) binary += String.fromCharCode(byte);
        return btoa(binary);
    };

    const fromBase64 = (value) => {
        if (typeof value !== 'string' || value.length > 8_000_000) {
            throw new Error('Invalid or oversized backup field');
        }
        const binary = atob(value);
        return Uint8Array.from(binary, (char) => char.charCodeAt(0));
    };

    const deriveBackupKey = async (passphrase, salt) => {
        if (typeof passphrase !== 'string' || passphrase.length < 12) {
            throw new Error('Backup passphrase must contain at least 12 characters');
        }
        const cryptoAPI = requireCrypto();
        const material = await cryptoAPI.subtle.importKey(
            'raw',
            new TextEncoder().encode(passphrase),
            'PBKDF2',
            false,
            ['deriveKey']
        );
        return cryptoAPI.subtle.deriveKey(
            { name: 'PBKDF2', salt, iterations: 310000, hash: 'SHA-256' },
            material,
            { name: 'AES-GCM', length: 256 },
            false,
            ['encrypt', 'decrypt']
        );
    };

    const exportEncrypted = async (passphrase) => {
        const cryptoAPI = requireCrypto();
        const salt = cryptoAPI.getRandomValues(new Uint8Array(16));
        const iv = cryptoAPI.getRandomValues(new Uint8Array(12));
        const key = await deriveBackupKey(passphrase, salt);
        const payload = JSON.stringify({
            format: 'AKSI_MEMORY_BACKUP',
            version: 1,
            exportedAt: new Date().toISOString(),
            entries: read()
        });
        const ciphertext = await cryptoAPI.subtle.encrypt(
            { name: 'AES-GCM', iv },
            key,
            new TextEncoder().encode(payload)
        );
        return JSON.stringify({
            format: 'AKSI_MEMORY_BACKUP',
            version: 1,
            kdf: 'PBKDF2-SHA256',
            iterations: 310000,
            cipher: 'AES-256-GCM',
            salt: toBase64(salt),
            iv: toBase64(iv),
            ciphertext: toBase64(new Uint8Array(ciphertext))
        }, null, 2);
    };

    const importEncrypted = async (serialized, passphrase) => {
        if (typeof serialized !== 'string' || serialized.length > 8_000_000) {
            throw new Error('Invalid or oversized backup file');
        }
        let envelope;
        try {
            envelope = JSON.parse(serialized);
        } catch {
            throw new Error('Backup file is not valid JSON');
        }
        if (!envelope || envelope.format !== 'AKSI_MEMORY_BACKUP' ||
            envelope.version !== 1 || envelope.kdf !== 'PBKDF2-SHA256' ||
            envelope.iterations !== 310000 || envelope.cipher !== 'AES-256-GCM') {
            throw new Error('Unsupported or invalid AKSI backup format');
        }
        const salt = fromBase64(envelope.salt);
        const iv = fromBase64(envelope.iv);
        const ciphertext = fromBase64(envelope.ciphertext);
        if (salt.length !== 16 || iv.length !== 12 || ciphertext.length < 16) {
            throw new Error('Backup cryptographic fields have invalid lengths');
        }
        const key = await deriveBackupKey(passphrase, salt);
        let plaintext;
        try {
            plaintext = await requireCrypto().subtle.decrypt(
                { name: 'AES-GCM', iv },
                key,
                ciphertext
            );
        } catch {
            throw new Error('Decryption failed: wrong passphrase or damaged backup');
        }
        let payload;
        try {
            payload = JSON.parse(new TextDecoder().decode(plaintext));
        } catch {
            throw new Error('Decrypted backup payload is invalid');
        }
        if (!payload || payload.format !== 'AKSI_MEMORY_BACKUP' ||
            payload.version !== 1 || !Array.isArray(payload.entries)) {
            throw new Error('Backup payload schema is invalid');
        }
        // Validate everything before replacing current data.
        replaceAll(payload.entries);
        return { imported: Math.min(payload.entries.length, maxEntries) };
    };

    const formatEntry = (entry, index) => {
        const date = entry.timestamp ? new Date(entry.timestamp).toLocaleString('ru-RU') : `Запись ${index + 1}`;
        const user = truncate(entry.user || 'Вопрос без текста', 140);
        const assistant = truncate(entry.assistant || 'Ответ отсутствует', 180);
        return `${date}: ${user} → ${assistant}`;
    };

    const recall = ({ limit = 4, maxLength = 900 } = {}) => {
        const entries = read();
        if (!entries.length) return '';
        const latest = entries.slice(-limit);
        const formatted = latest.map(formatEntry);
        return truncate(formatted.join('\n'), maxLength);
    };

    const exportAll = () => read();

    return {
        remember,
        recall,
        clear,
        exportAll,
        exportEncrypted,
        importEncrypted
    };
}
