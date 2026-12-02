import { describe, expect, it } from 'vitest';
import { createMemoryVault } from '../scripts/memory.js';

const createStorage = () => {
  const store = new Map();
  return {
    getItem: (key) => store.has(key) ? store.get(key) : null,
    setItem: (key, value) => { store.set(key, value); },
    removeItem: (key) => { store.delete(key); },
    snapshot: () => Object.fromEntries(store)
  };
};

describe('createMemoryVault', () => {
  it('сохраняет и возвращает ограниченный набор записей', () => {
    const storage = createStorage();
    const vault = createMemoryVault({ storage, maxEntries: 2 });

    vault.remember({ user: 'Первый вопрос', assistant: 'Первый ответ', timestamp: '2025-01-01T10:00:00.000Z' });
    vault.remember({ user: 'Второй вопрос', assistant: 'Второй ответ', timestamp: '2025-01-02T10:00:00.000Z' });
    vault.remember({ user: 'Третий вопрос', assistant: 'Третий ответ', timestamp: '2025-01-03T10:00:00.000Z' });

    const all = vault.exportAll();
    expect(all).toHaveLength(2);
    expect(all[0].user).toContain('Второй вопрос');
    expect(all[1].assistant).toContain('Третий ответ');

    const summary = vault.recall({ limit: 2 });
    expect(summary).toContain('Второй вопрос');
    expect(summary).toContain('Третий вопрос');
  });

  it('очищает память и игнорирует пустые записи', () => {
    const storage = createStorage();
    const vault = createMemoryVault({ storage });

    vault.remember({ user: '', assistant: '' });
    expect(vault.exportAll()).toEqual([]);

    vault.remember({ user: 'Привет', assistant: 'Ответ' });
    expect(vault.exportAll()).toHaveLength(1);

    vault.clear();
    expect(vault.exportAll()).toEqual([]);
    expect(storage.snapshot()).toEqual({});
  });
});


describe('encrypted memory backups', () => {
  it('exports and restores encrypted memory with the correct passphrase', async () => {
    const source = createMemoryVault({ storage: createStorage() });
    source.remember({ user: 'Секретный вопрос', assistant: 'Секретный ответ', timestamp: '2026-12-01T10:00:00.000Z' });

    const backup = await source.exportEncrypted('correct horse battery staple');
    expect(backup).not.toContain('Секретный вопрос');
    expect(backup).not.toContain('Секретный ответ');

    const target = createMemoryVault({ storage: createStorage() });
    const result = await target.importEncrypted(backup, 'correct horse battery staple');
    expect(result.imported).toBe(1);
    expect(target.exportAll()).toEqual(source.exportAll());
  });

  it('does not replace current memory when decryption fails', async () => {
    const source = createMemoryVault({ storage: createStorage() });
    source.remember({ user: 'backup', assistant: 'data', timestamp: '2026-12-01T10:00:00.000Z' });
    const backup = await source.exportEncrypted('correct horse battery staple');

    const target = createMemoryVault({ storage: createStorage() });
    target.remember({ user: 'keep', assistant: 'existing', timestamp: '2026-12-02T10:00:00.000Z' });
    await expect(target.importEncrypted(backup, 'wrong passphrase value')).rejects.toThrow(/Decryption failed/);
    expect(target.exportAll()[0].user).toBe('keep');
  });

  it('rejects short passphrases and unsupported backup versions', async () => {
    const vault = createMemoryVault({ storage: createStorage() });
    await expect(vault.exportEncrypted('short')).rejects.toThrow(/at least 12/);
    await expect(vault.importEncrypted(JSON.stringify({
      format: 'AKSI_MEMORY_BACKUP', version: 99
    }), 'long enough passphrase')).rejects.toThrow(/Unsupported/);
  });
});
