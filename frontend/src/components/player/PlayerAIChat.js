import { useState, useEffect, useRef } from 'react';
import { Bot, X, Send, Sparkles } from 'lucide-react';
import { api } from '@/lib/api';

const WELCOME = "Hi! I'm Soccer Match AI, your personal recruitment assistant. I can help you understand NCAA / NAIA / U SPORTS eligibility, what college coaches look for, how to improve your profile, and much more. What would you like to know?";

const PlayerAIChat = () => {
  const [open, setOpen]       = useState(false);
  const [messages, setMessages] = useState([{ role: 'assistant', content: WELCOME }]);
  const [input, setInput]     = useState('');
  const [loading, setLoading] = useState(false);
  const [profile, setProfile] = useState(null);
  const bottomRef = useRef(null);

  useEffect(() => {
    if (open && !profile) {
      api.getPlayerProfile().then(r => setProfile(r.data)).catch(() => {});
    }
  }, [open]);

  useEffect(() => {
    if (open) bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, open]);

  const send = async () => {
    const text = input.trim();
    if (!text || loading) return;
    const userMsg = { role: 'user', content: text };
    const history = [...messages, userMsg];
    setMessages(history);
    setInput('');
    setLoading(true);
    try {
      // Send only the conversation (without the initial greeting) to keep context clean
      const payload = history.filter(m => !(m.role === 'assistant' && m.content === WELCOME));
      const res = await api.aiRecruitmentChat(payload);
      setMessages([...history, { role: 'assistant', content: res.data.response }]);
    } catch {
      setMessages([...history, { role: 'assistant', content: "Sorry, I couldn't answer that right now. Please try again." }]);
    } finally {
      setLoading(false);
    }
  };

  const handleKey = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  };

  return (
    <>
      {/* Floating button */}
      <button
        onClick={() => setOpen(o => !o)}
        className="fixed bottom-24 md:bottom-6 right-4 z-50 w-14 h-14 bg-primary rounded-full flex items-center justify-center shadow-xl hover:bg-primary/90 transition-all hover:scale-105"
        title="Soccer Match AI"
      >
        {open
          ? <X className="w-5 h-5 text-black" />
          : <Bot className="w-6 h-6 text-black" />
        }
      </button>

      {/* Chat panel */}
      {open && (
        <div className="fixed bottom-40 md:bottom-24 right-4 z-50 w-80 md:w-96 bg-card border border-border/70 rounded-lg shadow-2xl flex flex-col overflow-hidden"
          style={{ height: '460px' }}>

          {/* Header */}
          <div className="px-4 py-3 border-b border-border/50 bg-black/30 flex items-center gap-2 flex-shrink-0">
            <div className="w-8 h-8 bg-primary/20 rounded-full flex items-center justify-center">
              <Sparkles className="w-4 h-4 text-primary" />
            </div>
            <div>
              <p className="font-bold text-sm">Soccer Match AI</p>
              <p className="text-xs text-muted-foreground">Recruitment Assistant</p>
            </div>
          </div>

          {/* Messages */}
          <div className="flex-1 overflow-y-auto p-3 space-y-3">
            {messages.map((msg, i) => (
              <div key={i} className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                {msg.role === 'assistant' && (
                  <div className="w-6 h-6 bg-primary/20 rounded-full flex items-center justify-center mr-2 mt-1 flex-shrink-0">
                    <Bot className="w-3 h-3 text-primary" />
                  </div>
                )}
                <div className={`max-w-[80%] rounded-lg px-3 py-2 text-sm leading-relaxed whitespace-pre-wrap
                  ${msg.role === 'user'
                    ? 'bg-primary text-black font-medium rounded-br-sm'
                    : 'bg-black/30 text-white/90 rounded-bl-sm'
                  }`}>
                  {msg.content}
                </div>
              </div>
            ))}
            {loading && (
              <div className="flex justify-start">
                <div className="w-6 h-6 bg-primary/20 rounded-full flex items-center justify-center mr-2 mt-1 flex-shrink-0">
                  <Bot className="w-3 h-3 text-primary" />
                </div>
                <div className="bg-black/30 rounded-lg px-4 py-3">
                  <div className="flex gap-1 items-center">
                    <span className="w-1.5 h-1.5 bg-primary rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
                    <span className="w-1.5 h-1.5 bg-primary rounded-full animate-bounce" style={{ animationDelay: '150ms' }} />
                    <span className="w-1.5 h-1.5 bg-primary rounded-full animate-bounce" style={{ animationDelay: '300ms' }} />
                  </div>
                </div>
              </div>
            )}
            <div ref={bottomRef} />
          </div>

          {/* Input */}
          <div className="p-3 border-t border-border/50 flex gap-2 flex-shrink-0">
            <input
              value={input}
              onChange={e => setInput(e.target.value)}
              onKeyDown={handleKey}
              placeholder="Ask about NCAA, eligibility, profile..."
              className="flex-1 bg-black/20 border border-white/10 rounded-sm px-3 h-9 text-sm text-white outline-none focus:border-primary transition-colors"
              disabled={loading}
            />
            <button
              onClick={send}
              disabled={loading || !input.trim()}
              className="bg-primary text-black rounded-sm w-9 h-9 flex items-center justify-center hover:bg-primary/90 transition-colors disabled:opacity-40"
            >
              <Send className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}
    </>
  );
};

export default PlayerAIChat;
