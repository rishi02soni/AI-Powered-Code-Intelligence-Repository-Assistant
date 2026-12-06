import { ArrowDownLeft, ArrowRight, ArrowUp, Check, CircleStop, ClipboardCheck, Copy, FileCode2, GitBranch, History, MessageSquarePlus, Sparkles } from 'lucide-react'
import Prism from 'prismjs'
import 'prismjs/components/prism-bash'
import 'prismjs/components/prism-java'
import 'prismjs/components/prism-json'
import 'prismjs/components/prism-python'
import 'prismjs/components/prism-typescript'
import { isValidElement, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import type { AssistantMode, Citation, ConversationMessage, ConversationSummary, SourceLocation } from '../../services/workspace'
import { streamAssistant, workspaceApi } from '../../services/workspace'

interface AssistantProps {
  repositoryId: string
  repositoryName: string
  activePath?: string
  commitSha?: string
  initialMode: AssistantMode
  onNavigate: (source: SourceLocation) => void
}

const modes: { id: AssistantMode; label: string; action: string }[] = [
  { id: 'ask', label: 'Ask', action: 'Ask about the repository' },
  { id: 'analyze', label: 'Analyze', action: 'Describe a flow or component' },
  { id: 'review', label: 'Review', action: 'Describe what to review' },
  { id: 'test', label: 'Generate tests', action: 'Describe behavior to test' },
]

const prompts: Record<AssistantMode, string[]> = {
  ask: ['Explain the repository architecture', 'Trace how a request flows through the code', 'Where is the database initialized?'],
  analyze: ['Trace the main request lifecycle', 'What depends on this module?', 'Identify tightly coupled components'],
  review: ['Review error handling', 'Check for correctness issues at boundary conditions', 'Review for maintainability and testability'],
  test: ['Suggest unit tests for the main behavior', 'Generate tests for edge cases', 'Suggest integration tests with mocks'],
}
const demoPrompts = ['How does order creation work?', 'Where are database sessions initialized?', 'How are auth tokens validated?']

interface MarkdownNode {
  type: string
  value?: string
  url?: string
  children?: MarkdownNode[]
}

function citationLinks(citations: Citation[]) {
  const valid = new Set(citations.map((citation) => String(citation.id)))
  return function codeAtlasCitationLinks() {
    return (root: unknown) => visit(root as MarkdownNode)
  }

  function visit(node: MarkdownNode) {
    if (!node.children || node.type === 'link' || node.type === 'linkReference') return
    node.children = node.children.flatMap((child) => {
      if (child.type !== 'text' || !child.value) {
        visit(child)
        return [child]
      }
      const pieces: MarkdownNode[] = []
      const matches = child.value.matchAll(/\[(\d+)\]/g)
      let index = 0
      for (const match of matches) {
        if (!valid.has(match[1])) continue
        const start = match.index
        if (start > index) pieces.push({ type: 'text', value: child.value.slice(index, start) })
        pieces.push({ type: 'link', url: '#source-citation-' + match[1], children: [{ type: 'text', value: match[1] }] })
        index = start + match[0].length
      }
      if (!pieces.length) return [child]
      if (index < child.value.length) pieces.push({ type: 'text', value: child.value.slice(index) })
      return pieces
    })
  }
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const language = isValidElement<{ className?: string; children?: string }>(children)
    ? children.props.className?.match(/language-([\w-]+)/)?.[1] ?? ''
    : ''
  const code = isValidElement<{ children?: ReactNode }>(children) && typeof children.props.children === 'string'
    ? children.props.children.replace(/\n$/, '')
    : undefined
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'unavailable'>('idle')
  const grammar = Object.hasOwn(Prism.languages, language) ? Prism.languages[language] : undefined
  const highlighted = grammar && code !== undefined ? Prism.highlight(code, grammar, language) : undefined

  async function copyCode() {
    if (code === undefined) return
    try {
      await navigator.clipboard.writeText(code)
      setCopyState('copied')
    } catch {
      setCopyState('unavailable')
    }
  }

  return (
    <div className="workspace-code-block">
      <div className="workspace-code-block-bar">
        <span>{language || 'Code'}</span>
        {code !== undefined && <button type="button" onClick={copyCode}>
          {copyState === 'copied' ? <Check size={13} /> : <Copy size={13} />}
          {copyState === 'copied' ? 'Copied' : copyState === 'unavailable' ? 'Clipboard unavailable' : 'Copy code'}
        </button>}
      </div>
      {highlighted !== undefined
        ? <pre><code dangerouslySetInnerHTML={{ __html: highlighted }} /></pre>
        : <pre>{children}</pre>}
    </div>
  )
}

function AnswerText({ message, onNavigate }: { message: ConversationMessage; onNavigate: AssistantProps['onNavigate'] }) {
  const citations = useMemo(() => message.citations ?? [], [message.citations])
  const linkPlugin = useMemo(() => citationLinks(citations), [citations])

  return (
    <>
      <div className="workspace-markdown">
        <ReactMarkdown
          remarkPlugins={[remarkGfm, linkPlugin]}
          disallowedElements={['img']}
          components={{
            pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
            a: ({ href, children }) => {
              const citationId = href?.match(/^#source-citation-(\d+)$/)?.[1]
              const citation = citations.find((item) => String(item.id) === citationId)
              if (citation) {
                return <button className="workspace-cite-inline" type="button" aria-label={`Open citation ${citation.id}`} onClick={() => onNavigate(citation)}>{children}</button>
              }
              return <a href={href} target="_blank" rel="noreferrer">{children}</a>
            },
          }}
        >{message.content}</ReactMarkdown>
      </div>
      {citations.length > 0 && <div className="workspace-citations">
        <span>Sources</span>
        {citations.map((citation) => (
          <button type="button" key={citation.id} onClick={() => onNavigate(citation)}
            title={`${citation.path} · ${citation.commit_sha.slice(0, 7)}`}
            aria-label={`Open ${citation.path} lines ${citation.start_line} to ${citation.end_line}`}>
            <FileCode2 size={13} />
            <span>{citation.path}</span>
            <small>L{citation.start_line}{citation.end_line === citation.start_line ? '' : `–${citation.end_line}`}</small>
          </button>
        ))}
      </div>}
    </>
  )
}

export default function AssistantPane({ repositoryId, repositoryName, activePath, commitSha, initialMode, onNavigate }: AssistantProps) {
  const [selectedMode, setSelectedMode] = useState<{ context: AssistantMode; value: AssistantMode }>()
  const mode = selectedMode?.context === initialMode ? selectedMode.value : initialMode
  const [question, setQuestion] = useState('')
  const [messages, setMessages] = useState<ConversationMessage[]>([])
  const [conversationId, setConversationId] = useState<string>()
  const [historyOpen, setHistoryOpen] = useState(false)
  const [history, setHistory] = useState<ConversationSummary[]>()
  const [pending, setPending] = useState(false)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')
  const [suggestions, setSuggestions] = useState<string[]>([])
  const [fileScope, setFileScope] = useState<{ context: AssistantMode; included: boolean }>()
  const attachFile = fileScope?.context === initialMode ? fileScope.included : initialMode === 'review' || initialMode === 'test'
  const [verification, setVerification] = useState<boolean>()
  const streamRef = useRef<AbortController | undefined>(undefined)
  const historyRequestRef = useRef<AbortController | undefined>(undefined)
  const messageCount = useRef(0)
  const messagesRef = useRef<HTMLDivElement>(null)
  const keepScrolled = useRef(true)

  useEffect(() => () => {
    streamRef.current?.abort()
    historyRequestRef.current?.abort()
  }, [])

  useEffect(() => {
    if (!historyOpen || pending) return
    const controller = new AbortController()
    workspaceApi.conversations(repositoryId, controller.signal).then(setHistory).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [repositoryId, historyOpen, pending])

  useEffect(() => {
    const panel = messagesRef.current
    if (panel && keepScrolled.current) panel.scrollTop = panel.scrollHeight
  }, [messages, draft, pending])

  function newConversation() {
    streamRef.current?.abort()
    historyRequestRef.current?.abort()
    setConversationId(undefined)
    setMessages([])
    setQuestion('')
    setDraft('')
    setSuggestions([])
    setError('')
    setPending(false)
    setHistoryOpen(false)
    setVerification(undefined)
    keepScrolled.current = true
  }

  async function openConversation(id: string) {
    historyRequestRef.current?.abort()
    const controller = new AbortController()
    historyRequestRef.current = controller
    setError('')
    try {
      const conversation = await workspaceApi.conversation(id, controller.signal)
      if (controller.signal.aborted) return
      keepScrolled.current = true
      setConversationId(conversation.id)
      setMessages(conversation.messages)
      setSuggestions([])
      setVerification(undefined)
      setHistoryOpen(false)
    } catch (failure) {
      if (!controller.signal.aborted) setError((failure as Error).message)
    }
  }

  async function send(raw: string) {
    const trimmed = raw.trim()
    if (!trimmed || pending || (streamRef.current && !streamRef.current.signal.aborted) || !commitSha) return
    const controller = new AbortController()
    streamRef.current = controller
    keepScrolled.current = true
    setPending(true)
    setQuestion('')
    setDraft('')
    setError('')
    setVerification(undefined)
    setSuggestions([])
    const id = 'local-message-' + messageCount.current++
    setMessages((current) => [...current, { id, role: 'user', content: trimmed }])
    try {
      const answer = await streamAssistant(
        mode,
        {
          repository_id: repositoryId,
          question: trimmed,
          conversation_id: conversationId,
          path: attachFile ? activePath : undefined,
          commit_sha: commitSha,
        },
        (delta) => {
          if (!controller.signal.aborted) setDraft((current) => current + delta)
        },
        controller.signal,
        (id) => {
          if (!controller.signal.aborted) setConversationId(id)
        },
      )
      if (controller.signal.aborted) return
      setConversationId(answer.conversation_id)
      setMessages((current) => [...current, {
        id: answer.message_id,
        role: 'assistant',
        content: answer.answer,
        citations: answer.citations,
        commit_sha: answer.commit_sha,
        mode: answer.mode,
        provider: answer.provider,
      }])
      setSuggestions(answer.followups)
      setVerification(answer.verified)
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError((failure as Error).message)
        setQuestion(trimmed)
      }
    } finally {
      if (streamRef.current === controller) {
        streamRef.current = undefined
        setDraft('')
        setPending(false)
      }
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void send(question)
  }

  const starterPrompts = mode === 'ask' && repositoryName.toLowerCase().includes('meridian') ? demoPrompts : prompts[mode]
  const modeInfo = modes.find((item) => item.id === mode)!

  return (
    <aside className="workspace-assistant" aria-label="Repository assistant">
      <header className="workspace-section-header workspace-assistant-header">
        <span><Sparkles size={16} className="workspace-spark" /> Assistant</span>
        <div>
          <button type="button" className="workspace-icon-button" aria-label="Conversation history" title="Conversation history" aria-expanded={historyOpen} onClick={() => setHistoryOpen(!historyOpen)}>
            <History size={16} />
          </button>
          <button type="button" className="workspace-icon-button" aria-label="New conversation" title="New conversation" onClick={newConversation}>
            <MessageSquarePlus size={16} />
          </button>
        </div>
      </header>
      {historyOpen && <div className="workspace-history">
        <h3>Conversation history</h3>
        {!history && <p>Loading conversations…</p>}
        {history?.length === 0 && <p>No conversations yet.</p>}
        {history?.map((conversation) => (
          <button type="button" key={conversation.id} disabled={pending} onClick={() => void openConversation(conversation.id)}>
            <History size={14} /><span>{conversation.title}</span>
          </button>
        ))}
      </div>}
      <div
        className="workspace-message-list"
        ref={messagesRef}
        onScroll={() => {
          const panel = messagesRef.current
          if (panel) keepScrolled.current = panel.scrollHeight - panel.scrollTop - panel.clientHeight < 72
        }}
      >
        {!messages.length && <div className="workspace-assistant-welcome">
          <div className="workspace-assistant-emblem"><Sparkles size={23} /></div>
          <h2>{mode === 'review' ? 'Review repository code' : mode === 'test' ? 'Design source-backed tests' : 'Explore with your assistant'}</h2>
          <p>{mode === 'review' ? 'Get defensive review suggestions grounded in indexed source.' : mode === 'test' ? 'Generate test ideas and code for indexed functions.' : 'Ask about a function, trace a request, or understand how modules fit together.'}</p>
          <div className="workspace-starter-prompts">
            {starterPrompts.map((prompt) => <button type="button" key={prompt} disabled={!commitSha || pending} onClick={() => void send(prompt)}>
              <span>{prompt}</span><ArrowDownLeft size={14} aria-hidden />
            </button>)}
          </div>
        </div>}
        {messages.map((message) => <article className={`workspace-message workspace-message-${message.role}`} key={message.id}>
          {message.role === 'assistant'
            ? <><div className="workspace-message-author">
                <Sparkles size={14} /> Assistant
                {message.provider === 'local' && <span>Local analysis</span>}
                {message.mode === 'review' && <span>Review suggestions</span>}
              </div><AnswerText message={message} onNavigate={onNavigate} /></>
            : <p>{message.content}</p>}
        </article>)}
        {pending && <article className="workspace-message workspace-message-assistant" aria-busy="true">
          <div className="workspace-message-author"><Sparkles size={14} /> Assistant</div>
          {draft ? <div className="workspace-markdown"><ReactMarkdown disallowedElements={['img']}>{draft}</ReactMarkdown></div>
            : <p className="workspace-chat-working"><span className="workspace-spinner" /> Searching repository…</p>}
        </article>}
        {!pending && verification === true && <div className="workspace-verification"><ClipboardCheck size={14} /> Source references verified</div>}
        {!pending && verification === false && <div className="workspace-verification workspace-verification-caution">This answer has incomplete source support.</div>}
        {error && <p className="workspace-inline-error" role="alert">{error}</p>}
        {suggestions.length > 0 && !pending && <div className="workspace-follow-ups">
          {suggestions.map((suggestion) => <button type="button" key={suggestion} onClick={() => void send(suggestion)}><ArrowRight size={13} />{suggestion}</button>)}
        </div>}
      </div>
      <form className="workspace-chat-form" onSubmit={submit}>
        <div className="workspace-compose">
          <textarea
            aria-label="Repository question"
            placeholder={commitSha ? modeInfo.action + '…' : 'Waiting for the repository index…'}
            disabled={!commitSha}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            maxLength={4000}
            rows={3}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                if (!pending) void send(question)
              }
            }}
          />
          <div className="workspace-compose-actions">
            <label className="workspace-mode">
              <span className="workspace-visually-hidden">Assistant action</span>
              <select value={mode} disabled={pending} onChange={(event) => {
                const nextMode = event.target.value as AssistantMode
                setSelectedMode({ context: initialMode, value: nextMode })
                if (nextMode === 'review' || nextMode === 'test') setFileScope({ context: initialMode, included: true })
              }}>
                {modes.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select>
            </label>
            {activePath && <button
              type="button"
              className="workspace-attach"
              aria-pressed={attachFile}
              aria-label={attachFile ? 'Remove current file from question' : 'Attach current file to question'}
              title={attachFile ? `Attached: ${activePath}` : `Attach ${activePath}`}
              onClick={() => setFileScope({ context: initialMode, included: !attachFile })}
              disabled={pending}
            ><FileCode2 size={13} /><span>{attachFile ? activePath.split('/').at(-1) : 'File'}</span></button>}
            {pending
              ? <button type="button" className="workspace-send" aria-label="Stop answer" title="Stop answer" onClick={() => streamRef.current?.abort()}><CircleStop size={17} /></button>
              : <button type="submit" className="workspace-send" aria-label="Send question" title="Send question" disabled={!question.trim() || !commitSha}><ArrowUp size={18} /></button>}
          </div>
        </div>
        {commitSha && <div className="workspace-assistant-context"><GitBranch size={12} /> Indexed commit <code>{commitSha.slice(0, 7)}</code></div>}
      </form>
    </aside>
  )
}
