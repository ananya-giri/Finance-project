import React, { useEffect, useRef, useState } from 'react';
import { MessageSquare, Send, Mic, Volume2, AlertCircle } from 'lucide-react';
import { chatAsk, fetchChatLanguages } from '../services/api';

interface ChatTabProps {
  selectedTicker: string;
}

interface Message {
  role: 'user' | 'assistant';
  text: string;
  meta?: string;
  citations?: Array<any>;
}

const SPEECH_LOCALES: Record<string, string> = {
  en: 'en-US', hi: 'hi-IN', bn: 'bn-IN', ta: 'ta-IN', te: 'te-IN', mr: 'mr-IN',
  ur: 'ur-PK', es: 'es-ES', fr: 'fr-FR', de: 'de-DE', pt: 'pt-PT', it: 'it-IT',
  nl: 'nl-NL', ar: 'ar-SA', ru: 'ru-RU', zh: 'zh-CN', ja: 'ja-JP', ko: 'ko-KR',
};

export const ChatTab: React.FC<ChatTabProps> = ({ selectedTicker }) => {
  const [messages, setMessages] = useState<Message[]>([
    {
      role: 'assistant',
      text: `Ask me about ${selectedTicker} in your own language — financial health, forecast, event impact, documents, or recommendation. Example: "AAPL की आय कैसी है?" or "¿Cuál es el pronóstico de AAPL?"`,
    },
  ]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [languages, setLanguages] = useState<any>(null);
  const [listening, setListening] = useState(false);
  const lastLanguage = useRef<string>('en');

  useEffect(() => {
    fetchChatLanguages().then(setLanguages).catch(() => setLanguages(null));
  }, []);

  const send = async (text: string) => {
    const question = text.trim();
    if (!question || loading) return;
    setMessages((prev) => [...prev, { role: 'user', text: question }]);
    setInput('');
    setLoading(true);
    setError(null);
    try {
      const res = await chatAsk(question, selectedTicker);
      lastLanguage.current = res.language || 'en';
      const meta = [
        res.language_name,
        res.intent,
        res.answer_source === 'gemini_grounded' ? 'Gemini (grounded)' : 'local templates',
        res.unsupported_language_note,
      ]
        .filter(Boolean)
        .join(' · ');
      setMessages((prev) => [
        ...prev,
        { role: 'assistant', text: res.answer, meta, citations: res.citations || [] },
      ]);
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Chat request failed');
    } finally {
      setLoading(false);
    }
  };

  const startListening = () => {
    const Recognition =
      (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!Recognition) {
      setError('Voice input is not supported in this browser.');
      return;
    }
    const recognition = new Recognition();
    recognition.lang = SPEECH_LOCALES[lastLanguage.current] || 'en-US';
    recognition.interimResults = false;
    recognition.onresult = (event: any) => {
      const transcript = event.results?.[0]?.[0]?.transcript || '';
      if (transcript) send(transcript);
    };
    recognition.onend = () => setListening(false);
    recognition.onerror = () => setListening(false);
    setListening(true);
    recognition.start();
  };

  const speak = (text: string) => {
    if (!('speechSynthesis' in window)) {
      setError('Voice output is not supported in this browser.');
      return;
    }
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = SPEECH_LOCALES[lastLanguage.current] || 'en-US';
    window.speechSynthesis.speak(utterance);
  };

  return (
    <div className="space-y-8 p-8 max-w-6xl mx-auto">
      <div className="clay-card p-6">
        <div className="flex items-center gap-3 mb-2">
          <div className="w-10 h-10 rounded-xl bg-cyan-100 text-cyan-700 flex items-center justify-center">
            <MessageSquare className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-xl font-black text-slate-800">Multilingual Financial Chat (FR-045–047)</h2>
            <p className="text-xs text-slate-500">
              Ask in your language; FinIntel answers in the same language, grounded in stored
              metrics, forecasts, impact assessment and document evidence.
              {languages?.languages && (
                <> Supported: {languages.languages.map((l: any) => l.name).join(', ')}.</>
              )}
              {languages && !languages.gemini_configured && (
                <> Gemini narration is not configured; local same-language templates answer.</>
              )}
            </p>
          </div>
        </div>
      </div>

      <div className="clay-card p-6 space-y-4">
        <div className="space-y-3 max-h-[520px] overflow-y-auto pr-1">
          {messages.map((msg, i) => (
            <div key={i} className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
              <div
                className={`max-w-[80%] rounded-2xl px-4 py-3 text-sm whitespace-pre-wrap ${
                  msg.role === 'user'
                    ? 'bg-indigo-500 text-white'
                    : 'bg-white/70 text-slate-800 border border-slate-200'
                }`}
              >
                {msg.text}
                {msg.citations && msg.citations.length > 0 && (
                  <div className="mt-2 text-xs text-slate-500">
                    {msg.citations.map((c: any, j: number) => (
                      <div key={j}>
                        Source: {c.title} ({c.verification_status || 'unverified'})
                      </div>
                    ))}
                  </div>
                )}
                {msg.meta && <div className="mt-2 text-[10px] font-bold text-slate-400">{msg.meta}</div>}
                {msg.role === 'assistant' && (
                  <button
                    onClick={() => speak(msg.text)}
                    className="mt-2 flex items-center gap-1 text-[11px] font-bold text-indigo-600"
                  >
                    <Volume2 className="w-3.5 h-3.5" /> Listen
                  </button>
                )}
              </div>
            </div>
          ))}
          {loading && <p className="text-xs font-bold text-slate-400">FinIntel is thinking…</p>}
        </div>

        {error && (
          <div className="flex items-center gap-2 text-rose-700 text-sm font-bold">
            <AlertCircle className="w-4 h-4" /> {error}
          </div>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            send(input);
          }}
          className="flex items-center gap-3"
        >
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={`Ask about ${selectedTicker} in any language…`}
            className="flex-1 clay-input"
          />
          <button
            type="button"
            onClick={startListening}
            className={`clay-btn py-2 px-3 text-xs font-bold flex items-center gap-1 ${listening ? 'clay-btn-primary' : ''}`}
            title="Voice input"
          >
            <Mic className="w-4 h-4" /> {listening ? 'Listening…' : 'Voice'}
          </button>
          <button
            type="submit"
            disabled={loading || !input.trim()}
            className="clay-btn clay-btn-primary py-2 px-4 text-xs font-bold flex items-center gap-2"
          >
            <Send className="w-4 h-4" /> Send
          </button>
        </form>
      </div>
    </div>
  );
};
