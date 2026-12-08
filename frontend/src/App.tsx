import { ClarificationForm, ConflictEvidence } from './chat/AgentMessages'
import { convertC5ChatResponse, type ResponseStatus } from './chat/response'
import { mockChatEnabled } from './chat/mock-mode'
import { previewMessages } from './chat/messages'
import { citationPageLabels, type AgentResponse, type FollowupRequest } from './chat/contracts'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useI18n } from './i18n/I18nContext'
import type { TranslationKey } from './i18n/zh-CN'
import {
  getDocuments, workspaceExists, createWorkspace,
  uploadDocument,
  deleteDocument,
  sendChatMessage,
  getApiErrorData,
  getChatSessions, getChatSession, getChatExecution, cancelChatExecution, deleteChatSession,
} from './api/client'

type Page = 'documents' | 'chat'
type Status = 'Ready' | 'Processing' | 'Failed'
type C5Citation = { evidence_id: string; filename: string; page: number; quote: string; display_id?: number }
type DocumentItem = Omit<C1Document, 'status'> & {
  id: number
  status: Status
  size: string
}

type Citation = Pick<C5Citation, 'filename' | 'quote'> & {
  id: number
  reference: string
  quotePage?: string
}

function citationPanelItems(message?: Message): Citation[] {
  const citations = message?.citationDetails ?? []
  const pageLabels = message?.responseStatus === 'ANSWER' ? citationPageLabels(citations) : undefined
  return citations.map((item, index) => {
    const page = `p.${item.page}`
    const label = pageLabels?.get(item.filename)?.get(item.page) ?? page
    return {
      id: item.display_id ?? (Number(item.evidence_id.replace(/^E/i, '')) || index + 1),
      filename: item.filename,
      reference: `PDF ${label}`,
      quotePage: label === page ? undefined : page,
      quote: item.quote,
    }
  })
}

type Message = {
  id: number
  role: 'user' | 'assistant'
  body: string
  citations?: number[]
  citationDetails?: C5Citation[]
  responseStatus?: ResponseStatus
  request?: string
  apiResponse?: AgentResponse
  question_id?: string
  clarification?: AgentResponse['clarification']
  followupResolved?: boolean
  executionLocked?: boolean
  followupValues?: Record<string, string>
}

function restoredAnswerPlaceholder(
  status: string,
  hasResponse: boolean,
  t: (key: TranslationKey) => string,
) {
  return status === 'SUCCEEDED' && !hasResponse ? t('chat.answerUnavailable') : ''
}

type Conversation = {
  session_id: string
  id: number
  title: string
  updatedAt: string
  messages: Message[]
  isUntitled?: boolean
  persisted?: boolean
}

type C1Document = {
  country?: 'CN' | 'KR' | null
  document_id: string
  filename: string
  status: 'READY' | 'PROCESSING' | 'FAILED'
  error_message: string | null
  page_count: number | null
  uploaded_at: string
}

function convertC1Document(
  doc: C1Document,
  id: number,
  size: string
): DocumentItem {
  return {
    id,
    ...doc,
    status:
      doc.status === 'READY'
        ? 'Ready'
        : doc.status === 'PROCESSING'
          ? 'Processing'
          : 'Failed',
    size,
  }
}

function getErrorMessage(data: unknown, locale: string): string | undefined {
  if (!data || typeof data !== 'object') return undefined
  const value = data as Record<string, unknown>
  if (locale === 'ko-KR') {
    if (value.error_code === 'WORKSPACE_CODE_REQUIRED') return '작업 공간 코드를 입력해 주세요.'
    if (value.error_code === 'INVALID_WORKSPACE_CODE') return '작업 공간 코드 형식이 올바르지 않습니다.'
  }
  for (const key of ['detail', 'answer', 'message']) {
    const text = value[key]
    if (typeof text === 'string' && text.trim()) return text.trim()
  }
  return undefined
}

function localizeBackendMessage(message: string | undefined, t: (key: TranslationKey) => string): string | undefined {
  if (!message) return undefined
  const localizedKeys: Record<string, TranslationKey> = {
    '文件不是 PDF 类型': 'upload.pdfOnly',
    '文件不是 PDF 文件': 'upload.pdfOnly',
    '文件无法打开，请检查文件或密码后重试。': 'details.cannotOpen',
    '未检测到可提取文字，请上传包含文字的PDF文件。': 'details.noExtractableText',
    '超过一半页面无法提取文字，请检查PDF文件后重新上传。': 'details.extractionFailed',
    '上传失败,请重试!': 'upload.failed',
    '文件名不能超过 255 个字符': 'upload.filenameTooLong',
    'PDF exceeds the 25 MB limit': 'upload.tooLarge',
    'Uploaded PDF is empty': 'upload.empty',
    '数据库暂时不可用，请稍后重试': 'common.databaseUnavailable',
    '原文件暂时无法删除，请稍后重试': 'documents.sourceDeleteFailed',
  }
  const key = localizedKeys[message]
  return key ? t(key) : message
}

function Icon({ name, size = 18 }: { name: string; size?: number }) {
  const paths: Record<string, React.ReactNode> = {
    files: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6"/><path d="M9 13h6M9 17h6"/></>,
    chat: <><path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z"/><path d="M8 9h8M8 13h5"/></>,
    upload: <><path d="M12 16V3M7 8l5-5 5 5"/><path d="M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6"/></>,
    info: <><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></>,
    help: <><circle cx="12" cy="12" r="9"/><path d="M9.6 9a2.6 2.6 0 1 1 3.5 2.44c-.8.32-1.1.83-1.1 1.56M12 17h.01"/></>,
    trash: <><path d="M4 7h16M9 7V4h6v3M7 7l1 14h8l1-14M10 11v6M14 11v6"/></>,
    close: <><path d="m6 6 12 12M18 6 6 18"/></>,
    search: <><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></>,
    chevron: <path d="m9 18 6-6-6-6"/>,
    file: <><path d="M14 2H6a2 2 0 0 0-2 2v16h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6"/></>,
    send: <><path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/></>,
    spark: <><path d="m12 3 1.4 4.1L17.5 8.5l-4.1 1.4L12 14l-1.4-4.1-4.1-1.4 4.1-1.4Z"/><path d="m19 15 .8 2.2 2.2.8-2.2.8L19 21l-.8-2.2L16 18l2.2-.8Z"/></>,
    retry: <><path d="M20 7v5h-5"/><path d="M19 12a7 7 0 1 0-2 5"/></>,
    check: <path d="m5 12 4 4L19 6"/>,
    warning: <><path d="M12 3 2.5 20h19Z"/><path d="M12 9v4M12 17h.01"/></>,
    globe: <><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/></>,
    more: <><circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/></>,
    panel: <><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/></>,
  }
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>
}

function Button({ children, variant = 'default', className = '', ...props }: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'default' | 'primary' | 'danger' | 'ghost' | 'icon' }) {
  return <button className={`button button-${variant} ${className}`} {...props}>{children}</button>
}

function StatusBadge({ status }: { status: Status }) {
  const { t } = useI18n()
  const labels: Record<Status, TranslationKey> = {
    Ready: 'status.ready',
    Processing: 'status.processing',
    Failed: 'status.failed',
  }
  return <span className={`status status-${status.toLowerCase()}`}><span className="status-dot"/>{t(labels[status])}</span>
}

function Disclaimer() {
  const { t } = useI18n()
  return <div className="disclaimer"><Icon name="warning" size={16}/><span><strong>{t('disclaimer.title')}</strong>{'\u3000 '}{t('disclaimer.text')}</span></div>
}

function LanguageSwitcher() {
  const { locale, setLocale, t } = useI18n()
  return (
    <div className="language-switcher" aria-label={t('language.label')}>
      <Icon name="globe" size={14}/>
      <Button variant="ghost" className={locale === 'zh-CN' ? 'active' : ''} onClick={() => setLocale('zh-CN')}>中文</Button>
      <span/>
      <Button variant="ghost" className={locale === 'ko-KR' ? 'active' : ''} onClick={() => setLocale('ko-KR')}>한국어</Button>
    </div>
  )
}



function Sidebar({
  page,
  onNavigate,
  documents,
  conversations,
  selectedConversationId,
  sessionListError,
  onSelectConversation,
  onNewConversation,
  onDeleteConversation,
  workspaceControls,
}: {
  page: Page
  onNavigate: (page: Page) => void
  documents: DocumentItem[]
  conversations: Conversation[]
  selectedConversationId: number | null
  sessionListError: boolean
  onSelectConversation: (id: number) => void
  onNewConversation: () => void
  onDeleteConversation: (conversation: Conversation) => Promise<void>
  workspaceControls?: React.ReactNode
}) {
  const { t } = useI18n()
  const [deletingConversation, setDeletingConversation] = useState<Conversation | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState(false)
  const counts = {
    Ready: documents.filter((d) => d.status === 'Ready').length,
    Processing: documents.filter((d) => d.status === 'Processing').length,
    Failed: documents.filter((d) => d.status === 'Failed').length,
  }
  return (
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark"><span>P</span></span><span>Policy AI</span></div>
      {workspaceControls}
      <div className="nav-section">
        <div className="nav-label">{t('nav.workspace')}</div>
        <Button variant="ghost" className={`nav-item ${page === 'documents' ? 'active' : ''}`} onClick={() => onNavigate('documents')}><Icon name="files"/><span>Documents</span></Button>
        <Button variant="ghost" className={`nav-item ${page === 'chat' ? 'active' : ''}`} onClick={() => onNavigate('chat')}><Icon name="chat"/><span>Chat</span><span className="beta">AI</span></Button>
      </div>
      {page === 'chat' ? (
        <div className="conversation-history">
          <div className="history-heading"><span>{t('history.title')}</span><span>{t('history.feature')}</span></div>
          <Button variant="default" className="new-conversation" onClick={onNewConversation}><span className="plus-symbol">+</span><span>{t('history.new')}</span></Button>
          {sessionListError && <p className="history-empty" role="alert">{t('exception.system.body')}</p>}
          <div className="history-list">
            {conversations.map((conversation) => (
              <div
                className={`history-item ${selectedConversationId === conversation.id ? 'selected' : ''}`}
                key={conversation.id}
                role="button"
                tabIndex={0}
                onClick={() => onSelectConversation(conversation.id)}
                onKeyDown={(event) => { if (event.key === 'Enter') onSelectConversation(conversation.id) }}
              >
                <Icon name="chat" size={15}/>
                <div className="history-copy"><strong>{conversation.isUntitled ? t('history.untitled') : conversation.title}</strong></div>
                <Button variant="icon" className="history-delete" aria-label={t('history.deleteAria', { title: conversation.isUntitled ? t('history.untitled') : conversation.title })} onClick={(event) => { event.stopPropagation(); setDeleteError(false); setDeletingConversation(conversation) }}><Icon name="trash" size={14}/></Button>
              </div>
            ))}
            {conversations.length === 0 && <div className="history-empty">{t('history.empty')}</div>}
          </div>
        </div>
      ) : (
        <div className="nav-section status-nav">
          <div className="nav-label">{t('nav.documentStatus')}</div>
          {(['Ready', 'Processing', 'Failed'] as Status[]).map((status) => (
            <div className="status-filter" key={status}><span className={`filter-dot ${status.toLowerCase()}`}/><span>{t(`status.${status.toLowerCase()}` as TranslationKey)}</span><span className="count">{counts[status]}</span></div>
          ))}
        </div>
      )}
      <div className="sidebar-bottom">
        <div className="storage-card">
          <div className="storage-title"><Icon name="info" size={16}/><span>{t('system.title')}</span></div>
          <p>{t('system.body')}</p>
        </div>
        <Button variant="ghost" className="help-link"><Icon name="help"/><span>{t('system.help')}</span></Button>
        <div className="version">Policy AI · v1.0</div>
      </div>
      {deletingConversation && (
        <div className="modal-backdrop" role="presentation" onMouseDown={() => { if (!deleteBusy) setDeletingConversation(null) }}>
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="delete-conversation-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className="modal-icon"><Icon name="trash" size={22}/></div>
            <h2 id="delete-conversation-title">{t('conversation.deleteTitle')}</h2>
            <p>{t('conversation.deleteBody', { title: deletingConversation.isUntitled ? t('history.untitled') : deletingConversation.title })}</p>
            {deleteError && <p role="alert">{t('exception.system.body')}</p>}
            <div className="modal-actions">
              <Button disabled={deleteBusy} onClick={() => setDeletingConversation(null)}>{t('common.cancel')}</Button>
              <Button variant="danger" disabled={deleteBusy} onClick={async () => {
                setDeleteBusy(true)
                setDeleteError(false)
                try {
                  await onDeleteConversation(deletingConversation)
                  setDeletingConversation(null)
                } catch {
                  setDeleteError(true)
                } finally {
                  setDeleteBusy(false)
                }
              }}>{t('common.confirmDelete')}</Button>
            </div>
          </div>
        </div>
      )}
    </aside>
  )
}

function UploadZone({ onUpload, compact = false }: { onUpload: (file: File) => void; compact?: boolean }) {
  const { t } = useI18n()
  const [dragging, setDragging] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  return (
    <div
      className={`upload-zone ${compact ? 'compact' : ''} ${dragging ? 'dragging' : ''}`}
      onDragOver={(event) => { event.preventDefault(); setDragging(true) }}
      onDragLeave={() => setDragging(false)}
     onDrop={(event) => {
  event.preventDefault()
  setDragging(false)
  const file = event.dataTransfer.files[0]
  if (file) onUpload(file)
}}
    >
    <input
  ref={fileInputRef}
  type="file"
  accept=".pdf,application/pdf"
  style={{ display: 'none' }}
  onChange={(event) => {
    const file = event.target.files?.[0]
    if (file) onUpload(file)
    event.target.value = ''
  }}
/>
      <div className="upload-icon"><Icon name="upload" size={compact ? 19 : 24}/></div>
      <div>
        <div className="upload-title">{compact ? t('upload.compact') : t('upload.title')}</div>
        {!compact && <div className="upload-hint">{t('upload.hint')}</div>}
      </div>
      <Button variant={compact ? 'ghost' : 'default'} onClick={() => fileInputRef.current?.click()}>{compact ? t('upload.select') : t('upload.browse')}</Button>
    </div>
  )
}

function DocumentDetails({ document, onClose }: { document: DocumentItem | null; onClose: () => void }) {
  const { t } = useI18n()
  if (!document) {
    return (
      <aside className="details-panel blank">
        <div className="details-head"><div><span className="eyebrow">{t('details.eyebrow')}</span><div className="panel-title">{t('details.title')}</div></div></div>
        <div className="blank-panel"><div className="blank-icon"><Icon name="panel" size={22}/></div><p>{t('details.selectPrompt')}</p></div>
      </aside>
    )
  }
  return (
    <aside className="details-panel">
      <div className="details-head">
        <div><span className="eyebrow">{t('details.eyebrow')}</span><div className="panel-title">{t('details.title')}</div></div>
        <Button variant="icon" aria-label={t('details.close')} onClick={onClose}><Icon name="close"/></Button>
      </div>
      <div className="detail-name">{document.filename}</div>
      <StatusBadge status={document.status}/>
      <div className="metadata">
        <div><span>{t('details.fileSize')}</span><strong>{document.size}</strong></div>
        <div><span>{t('details.pages')}</span><strong>{document.page_count ? t('details.pageUnit', { count: document.page_count }) : '—'}</strong></div>
      </div>
      {document.status === 'Ready' && <div className="process-summary"><div className="summary-icon"><Icon name="check" size={16}/></div><div><strong>{t('details.readyTitle')}</strong><p>{t('details.readyBody')}</p></div></div>}
      {document.status === 'Processing' && <div className="process-summary processing"><span className="spinner"/><div><strong>{t('details.processingTitle')}</strong><p>{t('details.processingBody')}</p><div className="progress"><span/></div></div></div>}
      {document.status === 'Failed' && <div className="process-summary failed"><div className="summary-icon"><Icon name="warning" size={16}/></div><div><strong>{t('details.failedTitle')}</strong><p>{localizeBackendMessage(document.error_message ?? undefined, t) ?? t('details.failedBody')}</p></div></div>}
    </aside>
  )
}

function DocumentsPage({
  workspaceCode,
  documentsError,
  documents,
  setDocuments,
  selected,
  setSelected,
}: {
  workspaceCode?: string
  documentsError: boolean
  documents: DocumentItem[]
  setDocuments: React.Dispatch<React.SetStateAction<DocumentItem[]>>
  selected: DocumentItem | null
  setSelected: (document: DocumentItem | null) => void
}) {
  const { t, locale } = useI18n()
  const [deleting, setDeleting] = useState<DocumentItem | null>(null)
  const [search, setSearch] = useState('')
  const [uploading, setUploading] = useState(false)
  const headerFileInputRef = useRef<HTMLInputElement>(null)
  const shownDocuments = documents.filter((document) => document.filename.toLowerCase().includes(search.toLowerCase()))

  const handleUpload = async (file: File) => {
  // 上传前检查文件格式
  if (!file.name.toLowerCase().endsWith('.pdf')) {
    alert(t('upload.pdfOnly'))
    return
  }

  setUploading(true)

  try {
    // 把真正的 PDF 发送给后端
    const result = await uploadDocument(file, workspaceCode)

    // 根据后端返回的数据创建文件记录
    const item = convertC1Document(
  result,
  Array.from(result.document_id).reduce(
    (hash, char) => (Math.imul(hash, 31) + char.charCodeAt(0)) | 0,
    0
  ),
  `${(file.size / 1024 / 1024).toFixed(1)} MB`
)

    setDocuments((current) => [item, ...current])
setSelected(item)
} catch (error) {
  console.error('Failed to upload document:', error)
 const errorData = getApiErrorData(error)
const errorMessage = localizeBackendMessage(getErrorMessage(errorData, locale), t) ?? t('upload.failed')

alert(errorMessage)
} finally {
  setUploading(false)
}
}

 const confirmDelete = async () => {
  if (!deleting) return

  if (!deleting.document_id) {
    alert(t('documents.missingId'))
    return
  }

  try {
    await deleteDocument(deleting.document_id, workspaceCode)

    setDocuments((current) =>
      current.filter((document) => document.id !== deleting.id)
    )

    if (selected?.id === deleting.id) {
      setSelected(null)
    }

    setDeleting(null)
  } catch (error) {
    console.error('Failed to delete document:', error)
    const errorMessage = localizeBackendMessage(getErrorMessage(getApiErrorData(error), locale), t)
    alert(errorMessage ?? t('documents.deleteFailed'))
  }
}
return (
    <>
      <main className="main-column">
        <header className="page-header">
          <input
  ref={headerFileInputRef}
  type="file"
  accept=".pdf,application/pdf"
  style={{ display: 'none' }}
  onChange={(event) => {
    const file = event.target.files?.[0]
    if (file) void handleUpload(file)
    event.target.value = ''
  }}
/>

<div>
  <div className="title-row">
    <h1>Documents</h1>
    <span className="doc-total">
      {t('documents.count', { count: documents.length })}
    </span>
  </div>
  <p>{t('documents.subtitle')}</p>
</div>

<div className="header-actions">
  <Button
    variant="primary"
    onClick={() => headerFileInputRef.current?.click()}
  >
    <Icon name="upload"/>
    <span>{t('documents.uploadButton')}</span>
  </Button>
  <LanguageSwitcher/>
</div>
</header>

<Disclaimer/>

{documentsError && (
  <div role="alert" className="process-summary failed">
    <Icon name="warning" size={16}/>
    <div>
      <strong>{t('documents.connectionTitle')}</strong>
      <p>{t('documents.connectionBody')}</p>
    </div>
  </div>
)}

        {shownDocuments.length === 0 ? (
          <section className="empty-state">
            <div className="empty-illustration">
              <div className="empty-file back"/><div className="empty-file front"><span>PDF</span><i/><i/><i/></div>
              <div className="empty-plus">+</div>
            </div>
            <h2>{t('documents.emptyTitle')}</h2>
            <p>{t('documents.emptyBody')}</p>
            <UploadZone onUpload={handleUpload}/>
          </section>
        ) : (
          <section className="document-workspace">
            <UploadZone compact onUpload={handleUpload}/>
            {uploading && <div className="upload-progress"><span className="spinner"/><div><strong>{t('documents.uploading')}</strong><small>{t('documents.indexing')}</small></div><div className="progress"><span/></div></div>}
            <div className="list-toolbar">
              <div className="search-group"><div className="search-box"><Icon name="search" size={17}/><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder={t('documents.search')}/></div><span className="later-label">{t('common.later')}</span></div>
              <div className="list-meta">{t('documents.recent')} <Icon name="chevron" size={14}/></div>
            </div>
            <div className="document-table">
              <div className="table-head"><span>{t('documents.columnName')}</span><span>{t('documents.columnCountry')}</span><span>{t('documents.columnStatus')}</span><span/></div>
              {shownDocuments.map((document) => (
                <div className={`table-row ${selected?.id === document.id ? 'selected' : ''}`} key={document.id} onClick={() => setSelected(document)}>
                  <div className="file-cell"><span className="pdf-icon"><Icon name="file" size={17}/></span><div><strong>{document.filename}</strong><small>{document.size}</small></div></div>
                  <span className="document-country">{t(document.country === 'CN' ? 'documents.countryCN' : document.country === 'KR' ? 'documents.countryKR' : 'documents.countryUnknown')}</span>
                  <StatusBadge status={document.status}/>
                  <Button variant="icon" className="delete-button" aria-label={t('documents.deleteAria', { name: document.filename })} onClick={(event) => { event.stopPropagation(); setDeleting(document) }}><Icon name="trash" size={17}/></Button>
                </div>
              ))}
            </div>
            <div className="table-footer">{t('documents.footer', { count: shownDocuments.length })}</div>
          </section>
        )}
      </main>
      <DocumentDetails document={selected} onClose={() => setSelected(null)}/>
      {deleting && (
        <div className="modal-backdrop" role="presentation" onMouseDown={() => setDeleting(null)}>
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="delete-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className="modal-icon"><Icon name="trash" size={22}/></div>
            <h2 id="delete-title">{t('documents.deleteTitle')}</h2>
            <p>{t('documents.deleteBody', { name: deleting.filename })}</p>
            <div className="modal-actions"><Button onClick={() => setDeleting(null)}>{t('common.cancel')}</Button><Button variant="danger" onClick={confirmDelete}>{t('common.confirmDelete')}</Button></div>
          </div>
        </div>
      )}
    </>
  )
}

function CitationMarker({ id, onSelect }: { id: number; onSelect: (id: number) => void }) {
  return <Button variant="ghost" className="citation-marker" onClick={() => onSelect(id)}>[{id}]</Button>
}

function CitationPanel({
  selectedId,
  onSelect,
  responseStatus,
  onOpenDocuments,
  items = [],
}: {
  selectedId: number
  onSelect: (id: number) => void
  responseStatus?: ResponseStatus
  onOpenDocuments: () => void
  items?: Citation[]
}) {
  const { t } = useI18n()

  // Find the selected citation from the provided data.
  const citation =
    items.find((item) => item.id === selectedId) ?? items[0]

  // Display an empty state for non-answered responses.
  if (responseStatus === 'INSUFFICIENT_EVIDENCE' || responseStatus === 'NO_READY_DOCUMENTS' || responseStatus === 'SYSTEM_ERROR') {
    const emptyMessages: Record<
      'INSUFFICIENT_EVIDENCE' | 'NO_READY_DOCUMENTS' | 'SYSTEM_ERROR',
      string
    > = {
      INSUFFICIENT_EVIDENCE: t('citations.empty.insufficient'),
      NO_READY_DOCUMENTS: t('citations.empty.noReady'),
      SYSTEM_ERROR: t('citations.empty.system'),
    }

    return (
      <aside className="details-panel citation-panel">
        <div className="details-head">
          <div>
            <span className="eyebrow">
              {t('citations.eyebrow')}
            </span>
            <div className="panel-title">
              {t('citations.title')}
            </div>
          </div>
          <span className="source-count">
            {t('citations.count', { count: 0 })}
          </span>
        </div>

        <div className="blank-panel citation-empty">
          <div className="blank-icon">
            <Icon
              name={responseStatus === 'SYSTEM_ERROR' ? 'warning' : 'info'}
              size={22}
            />
          </div>

          <p>{emptyMessages[responseStatus]}</p>

          {responseStatus === 'NO_READY_DOCUMENTS' && (
            <Button variant="default" onClick={onOpenDocuments}>
              {t('chat.goDocuments')}
            </Button>
          )}
        </div>
      </aside>
    )
  }

  // Display available citation data.
  return (
    <aside className="details-panel citation-panel">
      <div className="details-head">
        <div>
          <span className="eyebrow">
            {t('citations.eyebrow')}
          </span>
          <div className="panel-title">
            {t('citations.title')}
          </div>
        </div>
        <span className="source-count">
          {t('citations.count', { count: items.length })}
        </span>
      </div>

      <div className="citation-tabs">
        {items.map((item) => (
          <Button
            key={item.id}
            variant="ghost"
            className={selectedId === item.id ? 'active' : ''}
            onClick={() => onSelect(item.id)}
          >
            [{item.id}]
          </Button>
        ))}
      </div>

      {citation ? (
        <div className="citation-card">
          <div className="citation-file">
            <span className="pdf-icon large">
              <Icon name="file" size={19} />
            </span>
            <div>
              <strong>{citation.filename}</strong>
              <span>{t('citations.sourcePdf')}</span>
            </div>
          </div>

          <div className="page-number">
            <span>{t('citations.reference')}</span>
            <strong>{citation.reference}</strong>
          </div>

          <div className="evidence-label">
            <span>{t('citations.original')}</span>
            <span>{t('citations.verbatim')}{citation.quotePage && ` · ${citation.quotePage}`}</span>
          </div>

          <blockquote>{citation.quote}</blockquote>


        </div>
      ) : (
        <div className="blank-panel citation-empty">
          <div className="blank-icon">
            <Icon name="info" size={22} />
          </div>
          <p>{t('citations.empty.insufficient')}</p>
        </div>
      )}

      <div className="citation-guide">
        <strong>{t('citations.guideTitle')}</strong>
        <p>{t('citations.guideBody')}</p>
      </div>
    </aside>
  )
}

function MessageAuthor({ message }: { message: Message }) {
  const { locale, t } = useI18n()
  const isAssistant = message.role === 'assistant'
  const modelName = isAssistant ? message.apiResponse?.model_name?.trim() : undefined
  const showDocumentLabel = isAssistant
    && message.responseStatus !== 'NO_READY_DOCUMENTS'
    && message.responseStatus !== 'SYSTEM_ERROR'

  return (
    <div className="message-author">
      {isAssistant ? 'Policy AI' : t('chat.consultant')}
      {modelName && <span className="message-model">{t('chat.modelName', { name: modelName })}</span>}
      {showDocumentLabel && <span>{mockChatEnabled ? previewMessages[locale].based : t('chat.basedOnDocuments')}</span>}
    </div>
  )
}

function ChatWelcome({ visible, readyDocumentCount, loading, onSubmit, onOpenDocuments }: {
  visible: boolean
  readyDocumentCount: number
  loading: boolean
  onSubmit: (question: string) => void
  onOpenDocuments: () => void
}) {
  const { t } = useI18n()
  if (!visible) return null
  const exampleQuestions = [
    t('chat.example1'),
    t('chat.example2'),
    t('chat.example3'),
    t('chat.example4'),
  ]
  return (
    <div className="chat-welcome">
      <div className="welcome-mark"><Icon name="spark" size={23}/></div>
      <h2>{t('chat.welcomeTitle')}</h2>
      <p>{t('chat.welcomeBody')}</p>
      <div className="example-questions">
          {exampleQuestions.map((question) => (
            <Button variant="ghost" className="example-question" key={question} onClick={() => onSubmit(question)} disabled={loading}>
              <span>{question}</span><Icon name="chevron" size={14}/>
            </Button>
          ))}
      </div>
      {readyDocumentCount === 0 && !mockChatEnabled && (
        <div className="no-documents-notice">
          <span className="notice-icon"><Icon name="files" size={18}/></span>
          <div><strong>{t('chat.noDocumentsTitle')}</strong><p>{t('chat.noDocumentsBody')}</p></div>
          <Button variant="default" onClick={onOpenDocuments}>{t('chat.goDocuments')}</Button>
        </div>
      )}
    </div>
  )
}

function MessageAvatar({ role }: { role: Message['role'] }) {
  const { t } = useI18n()
  if (role === 'assistant') return <div className="ai-avatar"><Icon name="spark" size={17}/></div>
  return <div className="user-avatar">{t('chat.userAvatar')}</div>
}

function MessageText({ message, fallback }: { message: Message; fallback: { body: string } | null }) {
  const body = message.role === 'assistant'
    ? (message.body || fallback?.body || '').replace(/\[E\d+\]/gi, '').trim()
    : message.body
  return <div className="message-text">{body}</div>
}

function ChatMockBanner() {
  const { locale } = useI18n()
  if (!mockChatEnabled) return null
  return <div className="chat-mock-banner">{previewMessages[locale].preview}<div className="chat-mock-links">
          <a href="?mock=1&scenario=clarify">{previewMessages[locale].clarify}</a>
          <a href="?mock=1&scenario=page-range">{previewMessages[locale].pageRange}</a>
          <a href="?mock=1&scenario=multi">{previewMessages[locale].multi}</a>
          <a href="?mock=1&scenario=conflict">{previewMessages[locale].conflict}</a>
          <a href="?mock=1&scenario=clarify&fail-once=1">{previewMessages[locale].failOnce}</a>
          <a href="?mock=1&scenario=invalid">{previewMessages[locale].malformed}</a>
        </div></div>
}

function ChatPage({
  workspaceCode,
  conversation,
  visible,
  onNewConversation,
  onSetMessages,
  readyDocumentCount,
  onOpenDocuments,
}: {
  workspaceCode?: string
  conversation: Conversation | null
  visible: boolean
  onNewConversation: () => void
  onSetMessages: (conversationId: number, update: Message[] | ((messages: Message[]) => Message[])) => void
  readyDocumentCount: number
  onOpenDocuments: () => void
}) {
  const { t, locale } = useI18n()
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [restoreError, setRestoreError] = useState(false)
  const [restoring, setRestoring] = useState(false)
  const requestVersion = useRef(0)
  const cancellation = useRef<Promise<boolean> | null>(null)
  const activeChatRequest = useRef<AbortController | null>(null)
  useEffect(() => () => { activeChatRequest.current?.abort() }, [])
  const [selectedCitation, setSelectedCitation] = useState(1)
  const [citationMessageId, setCitationMessageId] = useState<number | null>(null)
  const conversationScroll = useRef<HTMLElement>(null)
  const messages = conversation?.messages ?? []
  const latestAssistantMessage = [...messages].reverse().find((message) => message.role === 'assistant')
  const citationMessage = messages.find((message) => message.id === citationMessageId && message.role === 'assistant') ?? latestAssistantMessage
  const citationPanelStatus = citationMessage?.responseStatus
    ?? (citationMessage?.citations?.length ? 'ANSWER' : undefined)
  const currentCitations = citationPanelItems(citationMessage)

  const automaticResponseContent: Record<'INSUFFICIENT_EVIDENCE' | 'NO_READY_DOCUMENTS' | 'SYSTEM_ERROR', { title: string; body: string; action: string }> = {
    INSUFFICIENT_EVIDENCE: {
      title: t('exception.insufficient.title'),
      body: t('exception.insufficient.body'),
      action: t('exception.insufficient.action'),
    },
    NO_READY_DOCUMENTS: {
      title: t('response.noReady.title'),
      body: t('response.noReady.body'),
      action: t('response.noReady.action'),
    },
    SYSTEM_ERROR: {
      title: t('exception.system.title'),
      body: t('exception.system.body'),
      action: t('exception.system.action'),
    },
  }

  useEffect(() => {
    const container = conversationScroll.current
    if (visible && container) {
      container.scrollTop = container.scrollHeight
    }
  }, [visible, messages.length, loading])

  const sessionId = conversation?.session_id
  const persisted = conversation?.persisted
  const conversationId = conversation?.id
  useEffect(() => {
    if (!visible || !persisted || !sessionId || conversationId === undefined || mockChatEnabled) return
    let stopped = false
    let timer: number | undefined
    const restore = async (initial: boolean) => {
      if (activeChatRequest.current) return
      const version = requestVersion.current
      if (initial) setRestoring(true)
      try {
        const detail = await getChatSession(sessionId, workspaceCode)
        const rows = await Promise.all(detail.questions.map(async (question, index): Promise<Message[]> => {
          const execution = await getChatExecution(sessionId, question.question_id, workspaceCode)
          const pending = ['RUNNING', 'CANCELLING'].includes(execution.execution_status)
          if (pending && !stopped && timer === undefined) {
            timer = window.setTimeout(() => { timer = undefined; void restore(false) }, 1000)
          }
          const result = execution.response
          const response = result && convertC5ChatResponse(result)
          return [
            { id: -(index * 2 + 1), role: 'user', body: question.message },
            { id: -(index * 2 + 2), role: 'assistant', request: question.message,
              body: response?.answer ?? response?.message ?? restoredAnswerPlaceholder(execution.execution_status, Boolean(result), t),
              apiResponse: result ?? undefined, question_id: question.question_id,
              citations: response?.citations, citationDetails: response?.citationDetails,
              clarification: response?.clarification ?? question.clarification,
              responseStatus: response?.status ?? (question.clarification ? 'NEEDS_CLARIFICATION' : undefined),
              executionLocked: pending || (execution.execution_status === 'CANCELLED' && execution.retryable !== true),
              followupValues: question.conditions },
          ]
        }))
        if (!stopped && !activeChatRequest.current && requestVersion.current === version) {
          const restored = rows.flat()
          onSetMessages(conversationId, current => {
            if (restored.length === 0 && current.length > 0) return current
            return restored.map(message => {
              if (!message.question_id || message.executionLocked || message.followupValues) return message
              const existing = current.find(item => item.question_id === message.question_id && item.clarification)
              return existing ? { ...message, followupValues: existing.followupValues } : message
            })
          })
          setRestoreError(false)
        }
      } catch {
        if (!stopped) setRestoreError(true)
      } finally {
        if (!stopped && initial) setRestoring(false)
      }
    }
    void restore(true)
    return () => { stopped = true; window.clearTimeout(timer); setRestoring(false) }
  }, [visible, persisted, sessionId, conversationId, t])

  function cancelFollowup(sessionId: string, questionId: string) {
    const controller = activeChatRequest.current
    const confirm = async () => {
      let execution = await cancelChatExecution(sessionId, questionId, workspaceCode)
      while (execution.execution_status === 'CANCELLING' && !controller?.signal.aborted) {
        await new Promise(resolve => window.setTimeout(resolve, 500))
        if (!controller?.signal.aborted) execution = await getChatExecution(sessionId, questionId, workspaceCode)
      }
      if (execution.execution_status !== 'CANCELLED' || execution.retryable !== true) return false
      controller?.abort()
      return true
    }
    const pending = confirm().catch(() => false).finally(() => {
      if (cancellation.current === pending) cancellation.current = null
    })
    cancellation.current = pending
    return pending
  }

  const requestResponse = async (
    conversationId: number, question: string,
    followup?: FollowupRequest, pendingId?: number, signal?: AbortSignal,
  ) => {
    if (activeChatRequest.current) return
    signal?.throwIfAborted()
    requestVersion.current += 1
    const controller = new AbortController()
    const abort = () => controller.abort()
    signal?.addEventListener('abort', abort, { once: true })
    activeChatRequest.current = controller
    setLoading(true); setCitationMessageId(null); setSelectedCitation(1)
    try {
      const result = await sendChatMessage(followup ?? { message: question, session_id: conversation!.session_id }, controller.signal, workspaceCode)
      await cancellation.current
      if (controller.signal.aborted) return
      const response = convertC5ChatResponse(result)
      if (pendingId && response.status === 'SYSTEM_ERROR') throw new Error('FOLLOWUP_FAILED')
      const body = response.answer?.trim() || response.message?.trim() || ''
      onSetMessages(conversationId, current => [
        ...current.map(message => message.id === pendingId ? { ...message, followupResolved: true } : message),
        { id: Date.now(), role: 'assistant', body, citations: response.citations,
          citationDetails: response.citationDetails, responseStatus: response.status,
          request: question, apiResponse: result, question_id: response.question_id, clarification: response.clarification },
      ])
    } catch (error) {
      await cancellation.current
      if (controller.signal.aborted) return
      if (pendingId) throw error // Form owns errors so selections and IDs survive retry.
      onSetMessages(conversationId, current => [...current, {
        id: Date.now(), role: 'assistant', body: getErrorMessage(getApiErrorData(error), locale) ?? automaticResponseContent.SYSTEM_ERROR.body,
        responseStatus: 'SYSTEM_ERROR', request: question,
      }])
    } finally {
      signal?.removeEventListener('abort', abort)
      if (activeChatRequest.current === controller) { activeChatRequest.current = null; setLoading(false) }
    }
  }

  const submitQuestion = (question: string) => {
    const trimmed = question.trim()
    if (!trimmed || loading || restoring || activeChatRequest.current || !conversation) return
    const conversationId = conversation.id
    onSetMessages(conversationId, (current) => [...current, { id: Date.now(), role: 'user', body: trimmed }])
    setInput('')
    requestResponse(conversationId, trimmed)
  }
const sendMessage = () => submitQuestion(input)
  const retryRequest = (question?: string) => {
  if (!conversation || !question || loading) return
  requestResponse(conversation.id, question)
}

  return (
    <>
      <main className="main-column chat-main">
        <header className="page-header chat-header">
          <div><div className="title-row"><h1>Chat</h1><span className="online-dot"/><span className="online-text">{t('chat.ready')}</span></div><p>{t('chat.subtitle', { count: readyDocumentCount, title: conversation ? (conversation.isUntitled ? t('history.untitled') : conversation.title) : t('chat.current') })}</p></div>
          <div className="header-actions"><Button variant="default" onClick={onNewConversation}>{t('history.new')}</Button><LanguageSwitcher/></div>
        </header>
        <ChatMockBanner/>
        <section className="conversation" ref={conversationScroll}>
          <div className="conversation-inner">
            <ChatWelcome visible={messages.length === 0} readyDocumentCount={readyDocumentCount} loading={loading} onSubmit={submitQuestion} onOpenDocuments={onOpenDocuments}/>
            {messages.map((message) => {
              const responseState = message.responseStatus && message.responseStatus in automaticResponseContent
                ? automaticResponseContent[message.responseStatus as keyof typeof automaticResponseContent]
                : null
              const renderedState = responseState
              const stateCode = responseState ? message.responseStatus : null
              return (
                <div className={`message-row ${message.role}`} key={message.id}>
                  <MessageAvatar role={message.role}/>
                  <div className="message-wrap">
                    <MessageAuthor message={message}/>
                    <div className={`message-bubble ${renderedState && stateCode ? `exception ${stateCode.toLowerCase()}` : ''}`}>
                      {renderedState && stateCode && <div className="exception-title"><span className="exception-symbol"><Icon name={stateCode === 'SYSTEM_ERROR' ? 'warning' : 'info'} size={17}/></span><strong>{renderedState.title}</strong><span className="exception-code">{stateCode}</span></div>}
                      <MessageText message={message} fallback={renderedState}/>
                      {message.responseStatus === 'NEEDS_CLARIFICATION' && message.clarification && <ClarificationForm
                        clarification={message.clarification} resolved={message.followupResolved} busy={loading || restoring || !!message.executionLocked}
                        values={message.followupValues}
                        onCancel={mockChatEnabled ? undefined : () => cancelFollowup(conversation!.session_id, message.question_id!)}
                        onChange={(field, value) => onSetMessages(conversation!.id, current => current.map(item =>
                          item.id === message.id ? { ...item, followupValues: { ...item.followupValues, [field]: value } } : item
                        ))}
                        onSubmit={(conditions, signal) => requestResponse(conversation!.id, message.request!, {
                          session_id: conversation!.session_id, question_id: message.question_id!, message: message.request!, conditions,
                        }, message.id, signal)}/>}
                      {message.responseStatus === 'CONFLICTING_EVIDENCE' && message.apiResponse && <ConflictEvidence response={message.apiResponse} onSelect={citation => {
                        setCitationMessageId(message.id)
                        setSelectedCitation(message.citationDetails?.find(item => item.evidence_id === citation.evidence_id)?.display_id ?? 1)
                      }}/>}
                      {message.citations && <div className="message-citations">{message.citations.map((id) => <CitationMarker id={id} onSelect={(citationId) => { setCitationMessageId(message.id); setSelectedCitation(citationId) }} key={id}/>)}</div>}
                      {renderedState && <div className="exception-action">{renderedState.action}</div>}
                      {stateCode === 'NO_READY_DOCUMENTS' && <Button variant="default" className="retry-button" onClick={onOpenDocuments}><Icon name="files" size={16}/>{t('chat.goDocuments')}</Button>}
                      {stateCode === 'SYSTEM_ERROR' && <Button variant="default" className="retry-button" onClick={() => retryRequest(message.request)}><Icon name="retry" size={16}/>{t('chat.retry')}</Button>}
                    </div>
                  </div>
                </div>
              )
            })}
            {restoreError && <p role="alert">{t('exception.system.body')}</p>}
            {loading && <div className="message-row assistant"><div className="ai-avatar"><Icon name="spark" size={17}/></div><div className="message-wrap"><div className="message-author">Policy AI <span>{t('chat.searching')}</span></div><div className="typing"><i/><i/><i/><span>{t('chat.searchingBody')}</span></div></div></div>}
          </div>
        </section>
        <div className="composer-area">
          <div className="composer-disclaimer"><Disclaimer/></div>
          <div className="composer">
            <textarea value={input} onChange={(event) => setInput(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); sendMessage() } }} placeholder={t('chat.input')} rows={1}/>
            <div className="composer-bottom"><div><Icon name="globe" size={15}/>{t('chat.languages')}</div><Button variant="primary" className="send-button" aria-label={t('chat.sendAria')} onClick={sendMessage} disabled={!input.trim() || loading}><Icon name="send" size={17}/></Button></div>
          </div>
          <div className="ai-note">{t('chat.aiNote')}</div>
        </div>
      </main>
      <CitationPanel
  selectedId={selectedCitation}
  onSelect={setSelectedCitation}
  responseStatus={citationPanelStatus}
  onOpenDocuments={onOpenDocuments}
  items={currentCitations}
/>
</>
)
}

function createSessionId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80

  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

const workspacePreviewEnabled = mockChatEnabled && import.meta.env.VITE_WORKSPACE_PREVIEW === 'true'
const workspaceStorageKey = 'policy-ai.workspace-code'

const workspaceFormat = /^[a-z0-9][a-z0-9_-]{0,31}$/

function WorkspaceEntry() {
  const { locale } = useI18n()
  const [workspace, setWorkspace] = useState(() => {
    const saved = window.sessionStorage.getItem(workspaceStorageKey)?.trim().toLowerCase() ?? ''
    return workspaceFormat.test(saved) ? saved : ''
  })
  const [input, setInput] = useState(workspace)
  const [editing, setEditing] = useState(!workspace)
  const [entryError, setEntryError] = useState<'required' | 'invalid' | 'failed' | null>(null)
  const [pending, setPending] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const labels = locale === 'ko-KR'
    ? {
        title: '작업 공간 코드', entry: '작업 공간에 들어가기', enter: '들어가기',
        change: '작업 공간 전환', cancel: '취소', required: '작업 공간 코드를 입력해 주세요.',
        placeholder: '예: demo 또는 team-01', preview: '미리보기 · 예시 데이터',
        guide: '팀에서 받은 코드를 입력하세요. 예시 문서를 보려면 demo를 사용하세요.',
        invalid: '영문 또는 숫자로 시작하며, 영문·숫자·하이픈·밑줄을 최대 32자까지 사용할 수 있습니다.',
        access: '별도 비밀번호는 설정하지 않습니다. 같은 코드를 아는 사람은 문서와 대화를 공유합니다.',
        confirmTitle: '새 작업 공간을 만들까요?',
        enterHint: '이 코드의 작업 공간이 없습니다. 새로 만들어 들어갈까요?',
        busy: '처리 중…', failed: '작업 공간을 확인할 수 없습니다. 다시 시도해 주세요.',
        confirm: '만들고 들어가기', back: '돌아가서 수정',
      }
    : {
        title: '工作区代码', entry: '进入工作区', enter: '进入',
        change: '切换工作区', cancel: '取消', required: '请输入工作区代码。',
        placeholder: '例如 demo 或 team-01', preview: '预览 · 示例数据',
        guide: '输入团队提供的代码。想查看示例文档，可以输入 demo。',
        invalid: '工作区代码须以字母或数字开头，最多 32 位，可包含字母、数字、连字符和下划线。',
        access: '无需设置密码。知道同一代码的人会共享该工作区的文档和会话。',
        confirmTitle: '是否新建工作区？',
        enterHint: '这个代码还没有对应的工作区。是否新建并进入？',
        busy: '处理中…', failed: '暂时无法确认工作区，请重试。',
        confirm: '新建并进入', back: '返回修改',
      }

  const enterWorkspace = (code: string) => {
    window.sessionStorage.setItem(workspaceStorageKey, code)
    setWorkspace(code)
    setPending(null)
    setEditing(false)
  }

  const submitWorkspace = async (create: boolean) => {
    const code = create ? pending ?? '' : input.trim().toLowerCase()
    if (!workspaceFormat.test(code)) {
      setEntryError(code ? 'invalid' : 'required')
      return
    }
    setBusy(true)
    setEntryError(null)
    try {
      if (create) {
        await createWorkspace(code)
        enterWorkspace(code)
      } else if (await workspaceExists(code)) {
        enterWorkspace(code)
      } else {
        setPending(code)
      }
    } catch {
      setEntryError('failed')
    } finally {
      setBusy(false)
    }
  }

  const entryForm = editing && (
    <main className="workspace-entry">
      <div className="workspace-entry-language"><LanguageSwitcher /></div>
      <section className="workspace-entry-card" aria-labelledby="workspace-entry-title">
        <header className="workspace-entry-heading">
          <span className="workspace-entry-icon" aria-hidden="true"><Icon name="files" size={34} /></span>
          <h1 id="workspace-entry-title">{pending
            ? labels.confirmTitle
            : (workspace ? labels.change : labels.entry)}</h1>
          {mockChatEnabled && <p>{labels.preview}</p>}
        </header>
        {pending ? (
          <div className="workspace-entry-form">
            <p className="workspace-entry-code">{pending}</p>
            <p>{labels.enterHint}</p>
            {entryError && <p role="alert">{labels[entryError]}</p>}
            <div className="workspace-entry-actions">
              <Button type="button" disabled={busy} onClick={() => {
                setPending(null)
                setEntryError(null)
              }}>{labels.back}</Button>
              <Button type="button" variant="primary" disabled={busy} onClick={() => void submitWorkspace(true)}>
                {busy ? labels.busy : labels.confirm}
              </Button>
            </div>
          </div>
        ) : (
          <form className="workspace-entry-form" noValidate onSubmit={(event) => {
            event.preventDefault()
            void submitWorkspace(false)
          }}>
            <label htmlFor="workspace-code">{labels.title}</label>
            <input
              id="workspace-code"
              className="workspace-entry-input"
              value={input}
              placeholder={labels.placeholder}
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              required
              disabled={busy}
              aria-invalid={entryError !== null}
              aria-describedby={entryError ? 'workspace-code-guide workspace-code-error' : 'workspace-code-guide'}
              onChange={(event) => {
                setInput(event.target.value)
                setEntryError(null)
              }}
            />
            <p id="workspace-code-guide">{labels.guide}</p>
            {entryError && <p id="workspace-code-error" role="alert">{labels[entryError]}</p>}
            <p className="workspace-entry-note">{labels.access}</p>
            <div className="workspace-entry-actions">
              {workspace && <Button type="button" variant="ghost" disabled={busy} onClick={() => setEditing(false)}>{labels.cancel}</Button>}
              <Button type="submit" variant="primary" disabled={busy}>{busy ? labels.busy : labels.enter}</Button>
            </div>
          </form>
        )}
      </section>
    </main>
  )

  return (
    <>
      {entryForm}
      {workspace && (
        <div style={{ display: editing ? 'none' : 'contents' }}>
          <PolicyApp key={workspace} workspaceCode={workspace} workspaceControls={(
            <div className="nav-section">
              {mockChatEnabled && <p className="nav-label">{labels.preview}</p>}
              <p className="break-all">{labels.title} · {workspace}</p>
              <Button type="button" onClick={() => {
                setInput(workspace)
                setEntryError(null)
                setEditing(true)
              }}>{labels.change}</Button>
            </div>
          )} />
        </div>
      )}
    </>
  )
}

export default function App() {
  return mockChatEnabled && !workspacePreviewEnabled ? <PolicyApp /> : <WorkspaceEntry />
}

function PolicyApp({ workspaceCode, workspaceControls }: { workspaceCode?: string; workspaceControls?: React.ReactNode }) {
  const { t } = useI18n()
  const [page, setPage] = useState<Page>(mockChatEnabled ? 'chat' : 'documents')
  const [documents, setDocuments] = useState<DocumentItem[]>([])
  const [documentsError, setDocumentsError] = useState(false)
  const [selectedId, setSelectedId] = useState<number | null>(2)
  const documentsVersion = useRef(0)
  const documentsRequest = useRef(0)
  const updateDocuments: typeof setDocuments = (update) => {
    documentsVersion.current += 1
    setDocuments(update)
  }
  const loadDocuments = async () => {
  const request = ++documentsRequest.current
  const version = documentsVersion.current
  try {
    const apiDocuments = await getDocuments(workspaceCode)

    const converted = apiDocuments.map((doc) =>
  convertC1Document(
    doc,
    Array.from(doc.document_id).reduce(
      (hash, char) => (Math.imul(hash, 31) + char.charCodeAt(0)) | 0,
      0
    ),
    '-'
  )
)

    if (request !== documentsRequest.current || version !== documentsVersion.current) return
    setDocuments(converted)
    setDocumentsError(false)
  } catch (error) {
    if (request !== documentsRequest.current || version !== documentsVersion.current) return
    console.error('Failed to load documents:', error)
    setDocumentsError(true)
  }
}
useEffect(() => {
  void loadDocuments()

  const timer = window.setInterval(() => {
    void loadDocuments()
  }, 3000)

  return () => { window.clearInterval(timer); documentsRequest.current += 1 }
}, [])
  const [conversations, setConversations] = useState<Conversation[]>(() => [{ id: 1, session_id: createSessionId(), title: '', updatedAt: '', messages: [], isUntitled: true }])
  const [selectedConversationId, setSelectedConversationId] = useState<number | null>(1)
  const [sessionListError, setSessionListError] = useState(false)
  useEffect(() => {
    if (mockChatEnabled) return
    let stopped = false
    getChatSessions(workspaceCode).then(sessions => {
      if (stopped || !sessions.length) return
      const restored = sessions.map((session, index): Conversation => ({
        id: -(index + 1), session_id: session.session_id, title: session.title ?? '',
        updatedAt: session.updated_at ?? '', messages: [], persisted: true, isUntitled: !session.title,
      }))
      setConversations(current => [...current, ...restored])
      setSelectedConversationId(current => current === 1 ? restored[0].id : current)
    }).catch(() => { if (!stopped) setSessionListError(true) })
    return () => { stopped = true }
  }, [])
  const selected = useMemo(() => documents.find((document) => document.id === selectedId) ?? null, [documents, selectedId])
  const selectedConversation = useMemo(() => conversations.find((conversation) => conversation.id === selectedConversationId) ?? conversations[0] ?? null, [conversations, selectedConversationId])

  const newConversation = () => {
    const conversation: Conversation = { id: Date.now(), session_id: createSessionId(), title: '', updatedAt: t('common.justNow'), messages: [], isUntitled: true }
    setConversations((current) => [conversation, ...current])
    setSelectedConversationId(conversation.id)
    setPage('chat')
  }

  const setConversationMessages = (conversationId: number, update: Message[] | ((messages: Message[]) => Message[])) => {
    setConversations((current) => current.map((conversation) => {
      if (conversation.id !== conversationId) return conversation
      const messages = typeof update === 'function' ? update(conversation.messages) : update
      const firstUserMessage = messages.find((message) => message.role === 'user')?.body
      const title = firstUserMessage ? `${firstUserMessage.slice(0, 18)}${firstUserMessage.length > 18 ? '…' : ''}` : ''
      return { ...conversation, messages, title, updatedAt: t('common.justNow'), isUntitled: !firstUserMessage,
        persisted: conversation.persisted || messages.some(message => !!message.question_id) }
    }))
  }

  const deleteConversation = async (target: Conversation) => {
    const conversationId = target.id
    if (!mockChatEnabled && (target.persisted || target.messages.length)) {
      await deleteChatSession(target.session_id, workspaceCode)
    }
    const replacement: Conversation = { id: Date.now(), session_id: createSessionId(), title: '', updatedAt: '', messages: [], isUntitled: true }
    setConversations(current => {
      const remaining = current.filter(conversation => conversation.id !== conversationId)
      return remaining.length ? remaining : [replacement]
    })
    setSelectedConversationId(current => current === conversationId ? null : current)
  }


  return (
    <div className="app-shell">
      <Sidebar
        page={page}
        onNavigate={setPage}
        documents={documents}
        conversations={conversations}
        selectedConversationId={selectedConversation?.id ?? null}
        sessionListError={sessionListError}
        onSelectConversation={setSelectedConversationId}
        onNewConversation={newConversation}
        onDeleteConversation={deleteConversation}
        workspaceControls={workspaceControls}
      />

      {page === 'documents' && (
        <DocumentsPage
          workspaceCode={workspaceCode}
          documentsError={documentsError}
          documents={documents}
          setDocuments={updateDocuments}
          selected={selected}
          setSelected={(document) => setSelectedId(document?.id ?? null)}
        />
      )}
      {conversations.map((conversation) => {
        const visible = page === 'chat' && conversation.id === selectedConversation?.id
        return (
          <div key={conversation.id} style={{ display: visible ? 'contents' : 'none' }}>
            <ChatPage
              workspaceCode={workspaceCode}
              conversation={conversation}
              visible={visible}
              onNewConversation={newConversation}
              onSetMessages={setConversationMessages}
              readyDocumentCount={documents.filter((document) => document.status === 'Ready').length}
              onOpenDocuments={() => setPage('documents')}
            />
          </div>
        )
      })}
    </div>
  )
}
