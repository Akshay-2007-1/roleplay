import { useState, useEffect, useRef, useCallback } from 'react';
import { api } from './api.js';
import { accentFor, fmtCost } from './lib/helpers.js';
import { formatGameTime } from './lib/helpers.js';
import { Roster } from './components/Roster.jsx';
import { SceneCard } from './components/SceneCard.jsx';
import { CostMeter } from './components/CostMeter.jsx';
import { CharMsg, PlayerMsg, TypingIndicator } from './components/Messages.jsx';
import { NarrativeBlock } from './components/NarrativeBlock.jsx';
import { DeltaNotice } from './components/DeltaNotice.jsx';
import { ConfirmModal } from './components/ConfirmModal.jsx';
import { ProjectSwitcher } from './components/ProjectSwitcher.jsx';
import { SetupScreen } from './components/SetupScreen.jsx';
import { SendIcon, MenuIcon, PlusIcon } from './components/icons.jsx';

export default function App() {
  const [view, setView] = useState('chat'); // 'chat' | 'setup'
  const [projects, setProjects] = useState([]);
  const [activeProject, setActiveProject] = useState(null);
  const [switching, setSwitching] = useState(false);

  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [stats, setStats] = useState(null);
  const [scene, setScene] = useState(null);
  const [session, setSession] = useState(null);
  const [welcome, setWelcome] = useState('');
  const [modal, setModal] = useState(null);
  const [drawer, setDrawer] = useState(false);

  const anchorRef = useRef(null);
  const textareaRef = useRef(null);

  useEffect(() => {
    anchorRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages, loading]);

  const refreshState = useCallback(async () => {
    try {
      const data = await api.state();
      setStats(data.stats ?? null);
      setScene(data.scene ?? null);
      setSession(data.session ?? null);
    } catch {}
  }, []);

  const loadSession = useCallback(async () => {
    try {
      const [hist, sw, st, info] = await Promise.all([
        api.history().catch(() => []),
        api.startText().catch(() => ({ text: '' })),
        api.state().catch(() => ({})),
        api.sessionInfo().catch(() => ({ is_new: true, exchange_count: 0 })),
      ]);
      setStats(st.stats ?? null);
      setScene(st.scene ?? null);
      setSession(st.session ?? null);
      setMessages([]);
      setWelcome('');
      if (info.is_new) {
        setWelcome(sw.text || '');
      } else {
        const prior = hist.map((m, i) => ({ ...m, id: `h${i}`, fileChanges: m.file_changes }));
        if (prior.length > 0) {
          setMessages([
            { id: 'resume', type: 'system', text: `↩ Session restored — ${info.exchange_count} exchange(s)` },
            ...prior,
          ]);
        }
      }
    } catch {}
  }, []);

  // Initial load: projects list, then the active project's session state.
  useEffect(() => {
    api.listProjects().then(p => {
      setProjects(p.projects || []);
      setActiveProject(p.active || null);
    }).catch(() => {});
    loadSession();
    textareaRef.current?.focus();
  }, [loadSession]);

  const switchProject = useCallback(async (name) => {
    if (!name || name === activeProject) return;
    setSwitching(true);
    try {
      await api.switchProject(name);
      setActiveProject(name);
      setView('chat');
      await loadSession();
    } catch (e) {
      setMessages(prev => [...prev, { id: Date.now(), type: 'error', text: e.message }]);
    } finally {
      setSwitching(false);
    }
  }, [activeProject, loadSession]);

  const send = useCallback(async () => {
    const msg = input.trim();
    if (!msg || loading) return;
    setInput('');
    if (textareaRef.current) textareaRef.current.style.height = 'auto';
    const id = Date.now();
    setMessages(prev => [...prev, { id, type: 'player', text: msg }]);
    setLoading(true);
    try {
      const data = await api.chat(msg);
      setMessages(prev => [...prev, {
        id: id + 1, type: 'char', segments: data.segments,
        delta: data.delta, fileChanges: data.file_changes, tokens: data.tokens,
      }]);
      if (data.tokens?.session) setSession(data.tokens.session);
      await refreshState();
    } catch (e) {
      setMessages(prev => [...prev, { id: id + 1, type: 'error', text: e.message }]);
    } finally {
      setLoading(false);
      textareaRef.current?.focus();
    }
  }, [input, loading, refreshState]);

  const onKeyDown = useCallback(e => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  }, [send]);

  const onTextareaChange = useCallback(e => {
    setInput(e.target.value);
    const el = e.target;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 150) + 'px';
  }, []);

  const promptFullReset = useCallback(() => {
    setDrawer(false);
    setModal({
      title: 'New Game — Full Reset',
      body: 'This erases all dialogue history, resets every character\'s trust/memories, and returns to this project\'s day-1 baseline. Canonical bios are preserved; all progress is permanently lost.',
      confirmLabel: 'Reset Everything',
      onConfirm: async () => {
        setModal(null);
        await api.fullReset();
        setInput('');
        if (textareaRef.current) textareaRef.current.style.height = 'auto';
        await loadSession();
        textareaRef.current?.focus();
      },
    });
  }, [loadSession]);

  const openSetup = useCallback(() => { setDrawer(false); setView('setup'); }, []);
  const onSessionStarted = useCallback(async () => {
    setView('chat');
    await loadSession();
  }, [loadSession]);

  if (view === 'setup' && activeProject) {
    return (
      <div className="app" style={{ gridTemplateColumns: '1fr' }}>
        <SetupScreen
          project={activeProject}
          onStarted={onSessionStarted}
          onCancel={() => setView('chat')}
          canCancel
        />
      </div>
    );
  }

  const { date: gd, time: gt } = formatGameTime(scene?.game_datetime);

  return (
    <div className="app">
      {modal && <ConfirmModal {...modal} onCancel={() => setModal(null)} />}
      <div className={`drawer-backdrop ${drawer ? 'show' : ''}`} onClick={() => setDrawer(false)} />

      {/* ── Sidebar ── */}
      <aside className={`sidebar ${drawer ? 'open' : ''}`}>
        <div className="brand">
          <div className="brand-mark" aria-hidden="true" />
          <div className="brand-text">
            <div className="brand-title">{activeProject || 'MASM'}</div>
            <div className="brand-sub">MASM Engine</div>
          </div>
        </div>
        <ProjectSwitcher
          projects={projects}
          active={activeProject}
          onSwitch={switchProject}
          disabled={switching || loading}
        />
        <SceneCard scene={scene} />
        <div className="roster-label">Dramatis Personae</div>
        <div className="roster">
          <Roster stats={stats} />
        </div>
        <div className="sidebar-foot">
          <CostMeter session={session} />
          <button className="btn-newgame" onClick={openSetup} style={{ marginBottom: 8 }}>
            <PlusIcon /> New Session
          </button>
          <button className="btn-newgame" onClick={promptFullReset}>↺ Full Reset</button>
        </div>
      </aside>

      {/* ── Stage ── */}
      <div className="stage">
        {/* Mobile topbar */}
        <div className="topbar">
          <button className="topbar-btn" onClick={() => setDrawer(true)} aria-label="Open roster"><MenuIcon /></button>
          <div className="topbar-scene">
            <div className="topbar-day">{gd ? `${gd} · ${gt || ''}` : 'MASM'}</div>
            <div className="topbar-loc">{scene?.location || ''}</div>
          </div>
          <span className="topbar-cost">{fmtCost(session?.cost_usd)}</span>
        </div>

        <main className="chat" role="log" aria-live="polite" aria-label="Conversation">
          <div className="chat-inner">
            {welcome && <div className="msg-welcome">{welcome}</div>}
            {messages.map(m => {
              if (m.type === 'player') return <PlayerMsg key={m.id} text={m.text} />;
              if (m.type === 'char') {
                return (
                  <div className="msg-char" key={m.id}>
                    {(m.segments || []).map((seg, si) => {
                      const k = (seg.speaker || '').toLowerCase().split(/\s+/).pop();
                      return (
                        <div key={`${m.id}-${si}`} style={{ marginTop: si ? 14 : 0 }}>
                          <CharMsg speaker={seg.speaker} charKey={k} />
                          <div className="char-card" style={{ '--accent': accentFor(k) }}>
                            <NarrativeBlock text={seg.text} />
                          </div>
                        </div>
                      );
                    })}
                    {(m.delta || m.tokens) && <DeltaNotice delta={m.delta} fileChanges={m.fileChanges} tokens={m.tokens} />}
                  </div>
                );
              }
              if (m.type === 'system') return <div key={m.id} className="msg-system">{m.text}</div>;
              if (m.type === 'error') return <div key={m.id} className="msg-error">⚠ {m.text}</div>;
              return null;
            })}
            {loading && <TypingIndicator />}
            <div className="scroll-anchor" ref={anchorRef} />
          </div>
        </main>

        {/* ── Composer ── */}
        <div className="composer">
          <div className="composer-inner">
            <span className="composer-prefix" aria-hidden="true">›</span>
            <div className="textarea-wrap">
              <textarea
                ref={textareaRef} value={input}
                onChange={onTextareaChange} onKeyDown={onKeyDown} disabled={loading}
                placeholder="Speak or act…  (Enter to send · Shift+Enter for a new line)"
                rows={1} aria-label="Message input"
              />
            </div>
            <button className="send-btn" onClick={send} disabled={loading || !input.trim()} aria-label="Send"><SendIcon /></button>
          </div>
          <div className="fiction-note">Interactive fiction · all characters and events are fictional</div>
        </div>
      </div>
    </div>
  );
}
