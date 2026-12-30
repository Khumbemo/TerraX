import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import ReactMarkdown from 'react-markdown';
import type { ChatTurn, Source } from '../lib/ai';

export interface ChatReply {
  text: string;
  sources?: Source[];
  /** Quick replies shown as chips under this answer. */
  suggestions?: string[];
  /** A second, slower answer (the offline AI's), shown under this one when it comes; null: nothing to add. */
  followUp?: (signal: AbortSignal) => Promise<{ text: string; label: string } | null>;
}

interface Message extends ChatTurn {
  sources?: Source[];
  suggestions?: string[];
  error?: boolean;
  /** Who wrote it, if not TerraX's own assistant. */
  label?: string;
}

interface Props {
  id: string;
  title: string;
  greeting: string;
  placeholder: string;
  /** Receives the question and the earlier turns (oldest first). */
  onAsk: (question: string, history: ChatTurn[]) => Promise<ChatReply>;
  variant?: 'dataset' | 'guide';
  /** Quick replies shown under the greeting before the first message. */
  starters?: string[];
  /** Shown over the whole screen (the conversation is kept when it opens and closes). */
  expanded?: boolean;
  /** Offers the full-screen view; called to open (true) or close (false) it. */
  onExpand?: (open: boolean) => void;
  /** Open the full-screen view when someone starts typing or picks a suggestion in the docked panel. */
  /** Show the title in the header (the guide on the home page has none). */
  showTitle?: boolean;
}

const markdownComponents = {
  a: ({ href, children }: { href?: string; children?: ReactNode }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
};

export default function ChatPanel({ id, title, greeting, placeholder, onAsk, variant = 'dataset', starters = [], expanded = false, onExpand, showTitle = true }: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [thinking, setThinking] = useState(false);
  const [adding, setAdding] = useState(false);
  const addition = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, thinking, adding, expanded]);
  useEffect(() => () => addition.current?.abort(), []);

  // Full screen: typing goes straight to the box, Esc closes, and the page behind does not scroll.
  useEffect(() => {
    if (!expanded) return;
    inputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onExpand?.(false);
    };
    window.addEventListener('keydown', onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      window.removeEventListener('keydown', onKey);
      document.body.style.overflow = overflow;
    };
  }, [expanded, onExpand]);
  // Pressing anywhere on the chat opens it over the whole screen.
  const openFull = () => {
    if (!expanded && onExpand) onExpand(true);
  };

  const add = async (followUp: NonNullable<ChatReply['followUp']>, suggestions?: string[]) => {
    const waiting = new AbortController();
    addition.current = waiting;
    setAdding(true);
    try {
      const more = await followUp(waiting.signal);
      if (more && !waiting.signal.aborted) setMessages(m => [...m, { role: 'model', text: more.text, label: more.label, suggestions }]);
    } catch {
      // The built-in answer stands on its own.
    } finally {
      if (addition.current === waiting) setAdding(false);
    }
  };

  const ask = async (text: string) => {
    const question = text.trim();
    if (!question || thinking) return;
    addition.current?.abort(); // a new question: the addition to the last answer is no longer waited for
    const history: ChatTurn[] = messages.filter(m => !m.error).map(m => ({ role: m.role, text: m.text }));
    setMessages(m => [...m, { role: 'user', text: question }]);
    setInput('');
    setThinking(true);
    try {
      const reply = await onAsk(question, history);
      setMessages(m => [...m, { role: 'model', text: reply.text || 'No answer was returned.', sources: reply.sources, suggestions: reply.suggestions }]);
      if (reply.followUp) void add(reply.followUp, reply.suggestions);
    } catch (err) {
      setMessages(m => [...m, { role: 'model', text: err instanceof Error ? err.message : 'The assistant could not answer.', error: true }]);
    } finally {
      setThinking(false);
    }
  };

  const send = (e: FormEvent) => {
    e.preventDefault();
    ask(input);
  };

  const last = messages[messages.length - 1];
  const chips = thinking ? [] : messages.length === 0 ? starters : last?.role === 'model' ? (last.suggestions ?? []) : [];

  const panel = (
    <section
      className={`chat-panel chat-${variant}${expanded ? ' chat-full' : onExpand ? ' chat-openable' : ''}`}
      aria-label={title}
      id={expanded ? `${id}-full` : id}
      onClick={expanded ? undefined : openFull}
    >
      {(showTitle || expanded) && (
        <div className="chat-header">
          {showTitle && <span className="chat-title">{title}</span>}
          {expanded && onExpand && (
            <button type="button" className="chat-expand" id={`${id}-close`} aria-label={`Close ${title}`} title="Close (Esc)" onClick={() => onExpand(false)}>
              ✕
            </button>
          )}
        </div>
      )}
      <div className="chat-history" ref={scrollRef} aria-live="polite">
        <div className="chat-bubble bot-style">
          <span className="sender-label">TerraX</span>
          <div className="chat-text">{greeting}</div>
        </div>
        {messages.map((m, i) => (
          <div key={i} className={`chat-bubble ${m.role === 'model' ? 'bot-style' : 'user-style'} ${m.error ? 'error-style' : ''}`}>
            <span className="sender-label">{m.role === 'model' ? (m.label ?? 'TerraX') : 'You'}</span>
            <div className="chat-text markdown">
              <ReactMarkdown components={markdownComponents}>{m.text}</ReactMarkdown>
            </div>
            {m.label && <div className="field-hint">In an AI model’s own words, from TerraX’s text; it can be wrong. TerraX’s own answers and help pages are checked.</div>}
            {m.sources && m.sources.length > 0 && (
              <ol className="source-list">
                {m.sources.map(s => (
                  <li key={s.uri}>
                    <a href={s.uri} target="_blank" rel="noopener noreferrer">
                      {s.title}
                    </a>
                  </li>
                ))}
              </ol>
            )}
          </div>
        ))}
        {thinking && <div className="chat-bubble bot-style typing">Thinking…</div>}
        {adding && !thinking && <div className="chat-bubble bot-style typing">The offline AI is reading…</div>}
        {chips.length > 0 && (
          <div className="chat-chips" aria-label="Suggested questions">
            {chips.map(c => (
              <button
                key={c}
                type="button"
                className="chat-chip"
                onClick={() => {
                  openFull();
                  ask(c);
                }}
              >
                {c}
              </button>
            ))}
          </div>
        )}
      </div>
      <form className="chat-input-area" onSubmit={send}>
        <label htmlFor={`${id}-input`} className="visually-hidden">
          {placeholder}
        </label>
        <input
          ref={inputRef}
          id={`${id}-input`}
          type="text"
          value={input}
          onChange={e => setInput(e.target.value)}
          onFocus={openFull}
          placeholder={placeholder}
          disabled={thinking}
          autoComplete="off"
        />
        <button type="submit" disabled={thinking || !input.trim()}>
          Send
        </button>
      </form>
    </section>
  );
  if (!expanded) return panel;
  return createPortal(
    <div
      className="chat-overlay"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onMouseDown={e => {
        if (e.target === e.currentTarget) onExpand?.(false);
      }}
    >
      {panel}
    </div>,
    document.body,
  );
}
