import { useCallback, useEffect, useState } from 'react';
import { Volume2, Save, Play, Trash2 } from 'lucide-react';
import { API_BASE_URL } from '../config';
import { apiFetch } from '../utils/apiClient';
import { useAuth } from '../utils/useAuth';

const PROVIDERS = [
  { id: 'alfred', name: 'Alfred (free, on your server)' },
  { id: 'elevenlabs', name: 'ElevenLabs (your key)', paid: true },
  { id: 'google', name: 'Google (your key)', paid: true },
  { id: 'basic', name: 'Basic (free, robotic)' },
];

const fieldClass = 'w-full p-2 bg-fui-dim border border-fui-border rounded text-text-primary';
const buttonClass =
  'flex items-center justify-center gap-2 px-4 py-2 bg-fui-accent/20 border border-fui-accent rounded-lg text-fui-accent hover:bg-fui-accent/30 transition-colors disabled:opacity-50 disabled:cursor-not-allowed';

const request = async (path, options = {}) => {
  const response = await apiFetch(`${API_BASE_URL}/api/voice/${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json' },
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : null;
    throw new Error(
      response.status === 403 ? 'Only the owner can change the voice.' : detail || 'That didn\'t work. Try again.',
    );
  }
  return data;
};

const describeVoice = ({ name, gender, accent }) => {
  const details = [accent, gender].filter(Boolean).join(', ');
  return details ? `${name} (${details})` : name;
};

const draftFrom = (config, provider = config.provider) => ({
  provider,
  voice: config.voices[provider] || '',
  api_key: '',
  elevenlabs_model: config.elevenlabs_model,
  monthly_limit: String(config.monthly_limit),
});

const VoiceSettings = () => {
  const { isAuthenticated } = useAuth();
  const [config, setConfig] = useState(null);
  const [draft, setDraft] = useState(null);
  const [paidVoices, setPaidVoices] = useState({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(null);

  const adopt = useCallback((next) => {
    setConfig(next);
    setDraft(draftFrom(next));
  }, []);

  useEffect(() => {
    let current = true;
    request('config')
      .then((data) => current && adopt(data))
      .catch(() => current && setNotice({ error: true, text: 'Voice settings couldn\'t be loaded.' }));
    return () => { current = false; };
  }, [adopt, isAuthenticated]);

  const provider = draft?.provider;
  const paid = PROVIDERS.find((p) => p.id === provider)?.paid;
  const keySaved = Boolean(config?.keys_set.includes(provider));

  // Keyed on `config` too, so saving a different key asks for that account's voices.
  useEffect(() => {
    if (!paid || !keySaved) return undefined;
    let current = true;
    request(`${provider}/voices`)
      .then((voices) => current && setPaidVoices((all) => ({ ...all, [provider]: voices })))
      .catch((error) => current && setNotice({ error: true, text: error.message }));
    return () => { current = false; };
  }, [provider, paid, keySaved, config]);

  const run = async (action, done) => {
    setBusy(true);
    setNotice(null);
    try {
      await action();
      setNotice({ text: done });
    } catch (error) {
      setNotice({ error: true, text: error.message });
    } finally {
      setBusy(false);
    }
  };

  if (!draft) {
    return notice ? <p role="alert" className="glass rounded-lg p-4 text-sm text-error">{notice.text}</p> : null;
  }

  const edit = (changes) => setDraft({ ...draft, ...changes });
  const limit = Number(draft.monthly_limit);
  const limitValid = Number.isInteger(limit) && limit >= 1000 && limit <= 10000000;
  const changed = JSON.stringify(draft) !== JSON.stringify(draftFrom(config));
  const voices = provider === 'alfred' ? config.built_in_voices : (keySaved && paidVoices[provider]) || [];
  const canSave = isAuthenticated && !busy && changed && (!paid || (limitValid && (keySaved || draft.api_key.trim())));

  const save = () => run(async () => {
    const body = { provider };
    if (draft.voice) body.voice = draft.voice;
    if (paid) {
      if (draft.api_key.trim()) body.api_key = draft.api_key.trim();
      body.monthly_limit = limit;
    }
    if (provider === 'elevenlabs') body.elevenlabs_model = draft.elevenlabs_model;
    adopt(await request('config', { method: 'PUT', body: JSON.stringify(body) }));
  }, 'Saved.');

  return (
    <section aria-label="Voice" className="glass rounded-lg p-4">
      <div className="flex items-center gap-2 mb-4">
        <Volume2 className="w-5 h-5 text-fui-accent" />
        <h3 className="text-lg font-semibold text-fui-accent">Voice</h3>
      </div>

      <label className="block mb-4">
        <span className="block text-sm text-text-primary mb-2">Speak with</span>
        <select value={provider} onChange={(e) => setDraft(draftFrom(config, e.target.value))} className={fieldClass}>
          {PROVIDERS.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>

      {paid && (
        <label className="block mb-4">
          <span className="block text-sm text-text-primary mb-2">API key</span>
          <input
            type="password"
            autoComplete="off"
            value={draft.api_key}
            onChange={(e) => edit({ api_key: e.target.value })}
            placeholder={keySaved ? 'Saved. Leave blank to keep it.' : 'Paste your key'}
            className={fieldClass}
          />
        </label>
      )}

      {voices.length > 0 && (
        <label className="block mb-4">
          <span className="block text-sm text-text-primary mb-2">Which voice</span>
          <select value={draft.voice} onChange={(e) => edit({ voice: e.target.value })} className={fieldClass}>
            {!voices.some((v) => v.id === draft.voice) && <option value={draft.voice}>Pick a voice</option>}
            {voices.map((voice) => <option key={voice.id} value={voice.id}>{describeVoice(voice)}</option>)}
          </select>
        </label>
      )}

      {provider === 'elevenlabs' && (
        <label className="block mb-4">
          <span className="block text-sm text-text-primary mb-2">Quality</span>
          <select value={draft.elevenlabs_model} onChange={(e) => edit({ elevenlabs_model: e.target.value })} className={fieldClass}>
            {config.elevenlabs_models.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
      )}

      {paid && (
        <label className="block mb-4">
          <span className="block text-sm text-text-primary mb-2">Characters a month</span>
          <input
            type="number"
            min="1000"
            max="10000000"
            step="1000"
            value={draft.monthly_limit}
            onChange={(e) => edit({ monthly_limit: e.target.value })}
            className={fieldClass}
          />
          <span className="block text-xs text-text-tertiary mt-1">
            {limitValid
              ? `${config.used_this_month.toLocaleString()} used this month. At the limit, Alfred switches to the free voice.`
              : 'Choose between 1,000 and 10,000,000.'}
          </span>
        </label>
      )}

      {paid && config.provider === provider && config.problem && (
        <p className="text-sm text-warning mb-4">{config.problem} Alfred is using the free voice meanwhile.</p>
      )}

      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={save} disabled={!canSave} className={buttonClass}>
          <Save className="w-4 h-4" />Save voice
        </button>
        <button
          type="button"
          onClick={() => run(() => request('test', { method: 'POST' }), 'Alfred is speaking.')}
          disabled={!isAuthenticated || busy || changed}
          title={changed ? 'Save first' : undefined}
          className={buttonClass}
        >
          <Play className="w-4 h-4" />Hear it
        </button>
        {paid && keySaved && (
          <button
            type="button"
            onClick={() => run(async () => adopt(await request(`${provider}/key`, { method: 'DELETE' })), 'Key removed.')}
            disabled={!isAuthenticated || busy}
            className={buttonClass}
          >
            <Trash2 className="w-4 h-4" />Remove key
          </button>
        )}
      </div>

      {notice && (
        <p role={notice.error ? 'alert' : 'status'} className={`text-sm mt-3 ${notice.error ? 'text-error' : 'text-success'}`}>
          {notice.text}
        </p>
      )}
    </section>
  );
};

export default VoiceSettings;
