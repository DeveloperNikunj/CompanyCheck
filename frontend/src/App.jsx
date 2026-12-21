import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  ArrowDownRight, ArrowRight, ArrowUpRight, BadgeCheck, Building2,
  Check, ChevronDown, CircleAlert, Clock3, ExternalLink, FileCheck2,
  Fingerprint, Landmark, LoaderCircle, LockKeyhole, Moon,
  Search, ShieldCheck, Sun, Users, X,
} from 'lucide-react'

const API = '/api'

async function request(path, options = {}) {
  const response = await fetch(`${API}${path}`, {
    credentials: 'same-origin',
    ...options,
    headers: { Accept: 'application/json', ...(options.headers || {}) },
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`)
  return data
}

function csrfToken() {
  return document.cookie.split('; ').find((item) => item.startsWith('csrftoken='))?.split('=').slice(1).join('=') || ''
}

async function postJson(path, payload) {
  await request('/csrf')
  return request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': decodeURIComponent(csrfToken()) },
    body: JSON.stringify(payload),
  })
}

const tabs = [
  { id: 'company', label: 'Company', icon: Building2 },
  { id: 'director', label: 'Director', icon: Users },
  { id: 'startup', label: 'DPIIT check', icon: FileCheck2 },
]

function readSearchFromUrl() {
  const params = new URLSearchParams(window.location.search)
  const requestedMode = params.get('mode')
  const mode = tabs.some((tab) => tab.id === requestedMode) ? requestedMode : 'company'
  return {
    mode,
    query: params.get('q') || '',
    din: params.get('din') || '',
    certificateNumber: params.get('certificate') || '',
    certificateType: params.get('certificateType') === 'eighty-iac' ? 'eighty-iac' : 'recognition',
  }
}

function writeSearchToUrl(mode, query, extras = {}) {
  const params = new URLSearchParams()
  if (mode && (query || extras.certificateNumber)) params.set('mode', mode)
  if (query) params.set('q', query)
  if (extras.din) params.set('din', extras.din)
  if (extras.certificateNumber) params.set('certificate', extras.certificateNumber)
  if (mode === 'startup') params.set('certificateType', extras.certificateType || 'recognition')

  const search = params.toString()
  const nextUrl = `${window.location.pathname}${search ? `?${search}` : ''}${window.location.hash}`
  const currentUrl = `${window.location.pathname}${window.location.search}${window.location.hash}`
  if (nextUrl !== currentUrl) window.history.pushState({}, '', nextUrl)
}

const fadeUp = {
  initial: { opacity: 0, y: 14 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -8 },
  transition: { duration: 0.28, ease: 'easeOut' },
}

function App() {
  const initialUrlState = useRef(readSearchFromUrl())
  const [mode, setMode] = useState(initialUrlState.current.mode)
  const [dark, setDark] = useState(() => localStorage.getItem('company-check-theme') !== 'light')
  const [health, setHealth] = useState(null)
  const [query, setQuery] = useState(initialUrlState.current.query)
  const [suggestions, setSuggestions] = useState([])
  const [suggesting, setSuggesting] = useState(false)
  const [result, setResult] = useState(null)
  const [resultMode, setResultMode] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [startupType, setStartupType] = useState(initialUrlState.current.certificateType)
  const [certificateNumber, setCertificateNumber] = useState(initialUrlState.current.certificateNumber)
  const inputRef = useRef(null)

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    localStorage.setItem('company-check-theme', dark ? 'dark' : 'light')
  }, [dark])

  useEffect(() => {
    request('/health').then(setHealth).catch(() => setHealth(null))
  }, [])

  useEffect(() => {
    let active = true
    const restoreSearch = (state) => {
      setMode(state.mode)
      setQuery(state.query)
      setCertificateNumber(state.certificateNumber)
      setStartupType(state.certificateType)
      setSuggestions([])
      setResult(null)
      setResultMode(null)
      setError('')
      if (state.mode === 'company' && state.query.length >= 2) {
        searchCompanies(state.query, { updateUrl: false })
      } else if (state.mode === 'director' && (state.query || state.din)) {
        searchDirector(state.query, state.din, { updateUrl: false })
      } else if (state.mode === 'startup' && (state.query.length >= 2 || state.certificateNumber)) {
        validateStartup({
          query: state.query,
          certificateNumber: state.certificateNumber,
          certificateType: state.certificateType,
          updateUrl: false,
        })
      }
    }

    restoreSearch(initialUrlState.current)
    const handlePopState = () => {
      if (active) restoreSearch(readSearchFromUrl())
    }
    window.addEventListener('popstate', handlePopState)
    return () => {
      active = false
      window.removeEventListener('popstate', handlePopState)
    }
  }, [])

  useEffect(() => {
    if (query.trim().length < 2 || !['company', 'director'].includes(mode)) {
      setSuggestions([])
      setSuggesting(false)
      return undefined
    }
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      setSuggesting(true)
      try {
        const endpoint = mode === 'company' ? '/company/suggest' : '/director/suggest'
        const data = await request(`${endpoint}?q=${encodeURIComponent(query.trim())}`, { signal: controller.signal })
        setSuggestions(data.items || [])
      } catch (reason) {
        if (reason.name !== 'AbortError') setSuggestions([])
      } finally {
        if (!controller.signal.aborted) setSuggesting(false)
      }
    }, 320)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [query, mode])

  function chooseMode(nextMode) {
    setMode(nextMode)
    setQuery('')
    setSuggestions([])
    setResult(null)
    setResultMode(null)
    setError('')
    writeSearchToUrl('', '')
  }

  async function searchCompanies(searchTerm = query, { updateUrl = true } = {}) {
    const term = searchTerm.trim()
    if (term.length < 2) {
      setError('Enter at least 2 characters to search.')
      return
    }
    setQuery(term)
    if (updateUrl) writeSearchToUrl('company', term)
    setLoading(true)
    setError('')
    setSuggestions([])
    setResult(null)
    try {
      const data = await request(`/company?q=${encodeURIComponent(term)}`)
      setResult(data)
      setResultMode('company')
      if (!data.found) setError(data.live_error ? `No local match, and the live lookup failed (${data.live_error}). Try again shortly.` : (data.error || 'No company matched this search.'))
    } catch (reason) {
      setError(reason.message)
    } finally {
      setLoading(false)
    }
  }

  async function searchDirector(searchTerm = query, din = '', { updateUrl = true } = {}) {
    const term = searchTerm.trim()
    if (!term && !din) {
      setError('Enter a director name or DIN to search.')
      return
    }
    const directorDin = din || (/^\d{8}$/.test(term) ? term : '')
    setQuery(term || directorDin)
    if (updateUrl) writeSearchToUrl('director', term, { din: directorDin })
    setLoading(true)
    setError('')
    setSuggestions([])
    setResult(null)
    try {
      const params = new URLSearchParams()
      if (directorDin) params.set('din', directorDin)
      else params.set('name', term)
      const data = await request(`/director/companies?${params.toString()}`)
      setResult(data)
      setResultMode('director')
      if (!data.found) setError(data.live_error ? `No linked companies were found locally, and the live lookup failed (${data.live_error}). Try again shortly.` : 'No linked companies were found. Try the full legal name or DIN.')
    } catch (reason) {
      setError(reason.message)
    } finally {
      setLoading(false)
    }
  }

  function submitSearch(event) {
    event.preventDefault()
    if (mode === 'company') searchCompanies()
    else if (mode === 'director') searchDirector()
    else validateStartup()
  }

  async function validateStartup({
    query: entityName = query,
    certificateNumber: number = certificateNumber,
    certificateType = startupType,
    updateUrl = true,
  } = {}) {
    if (entityName.trim().length < 2 && !number.trim()) {
      setError('Enter an entity name or certificate number.')
      return
    }
    if (updateUrl) {
      writeSearchToUrl('startup', entityName.trim(), {
        certificateNumber: number.trim(),
        certificateType,
      })
    }
    setLoading(true)
    setError('')
    setResult(null)
    try {
      const data = await postJson('/startup/validate', {
        entity_name: entityName.trim(),
        certificate_number: number.trim(),
        certificate_type: certificateType,
      })
      setResult(data)
      setResultMode('startup')
    } catch (reason) {
      setError(reason.message)
    } finally {
      setLoading(false)
    }
  }

  function openDirector(director) {
    chooseMode('director')
    setQuery(director.name || director.din || '')
    window.setTimeout(() => searchDirector(director.name || '', director.din || ''), 0)
  }

  function openCompany(name) {
    chooseMode('company')
    setQuery(name || '')
    window.setTimeout(() => searchCompanies(name || ''), 0)
  }

  const isPending = loading
  const placeholder = {
    company: 'Company name, CIN or LLPIN',
    director: 'Director / owner name or DIN',
    startup: 'Startup or entity name',
  }[mode]
  const loadingMessage = {
    company: 'Searching company records…',
    director: 'Searching director connections…',
    startup: 'Checking Startup India records…',
  }[mode] || 'Searching records…'

  return (
    <div className="app-shell min-h-screen overflow-hidden">
      <div className="ambient-layer" aria-hidden="true">
        <div className="aurora aurora-one" />
        <div className="aurora aurora-two" />
        <div className="grid-overlay absolute inset-0" />
      </div>
      <header className="relative z-10 mx-auto flex w-full max-w-[1440px] items-center justify-between px-5 py-5 sm:px-8 lg:px-12">
        <button className="brand-lockup" onClick={() => chooseMode('company')} aria-label="Company Check home">
          <span className="brand-mark"><Landmark size={19} strokeWidth={2.2} /></span>
          <span className="text-left"><span className="brand-name">Company<span>Check</span></span><span className="brand-caption">CORPORATE INTELLIGENCE</span></span>
        </button>
        <div className="flex items-center gap-3">
          <div className="source-status hidden sm:flex">
            <span className={`status-dot ${health ? 'is-online' : ''}`} />
            {health?.falconebiz_client ? 'Live search enabled' : 'Local data ready'}
          </div>
          <button className="icon-button" onClick={() => setDark(!dark)} aria-label={`Switch to ${dark ? 'light' : 'dark'} theme`}>
            {dark ? <Sun size={18} /> : <Moon size={18} />}
          </button>
        </div>
      </header>

      <main className="relative z-10 mx-auto w-full max-w-[1440px] px-5 pb-20 sm:px-8 lg:px-12">
        <section className="hero-section">
          <motion.div {...fadeUp} className="hero-copy">
            <div className="eyebrow"><span className="eyebrow-icon"><Search size={13} /></span> COMPANY RESEARCH, MADE CLEAR</div>
            <h1>Know the business<br className="hidden sm:block" /> behind <span className="text-gradient">the name.</span></h1>
            <p className="hero-subtitle">Explore company records, director connections and real-world business activity — all in one place.</p>
            <div className="hero-proof">
              <span><ShieldCheck size={15} /> No account required</span>
              <i />
              <span><LockKeyhole size={14} /> Private by design</span>
            </div>
          </motion.div>

          <motion.div {...fadeUp} transition={{ ...fadeUp.transition, delay: 0.08 }} className="search-panel glass">
            <div className="panel-topline">
              <div><p className="panel-kicker">RESEARCH WORKSPACE</p><p className="panel-title">What are you looking for?</p></div>
              <div className="secure-label"><LockKeyhole size={13} /> Secure lookup</div>
            </div>
            <div className="mode-tabs" role="tablist" aria-label="Search type">
              {tabs.map(({ id, label, icon: Icon }) => (
                <button key={id} role="tab" aria-selected={mode === id} className={`mode-tab ${mode === id ? 'active' : ''}`} onClick={() => chooseMode(id)}>
                  <Icon size={15} /><span>{label}</span>
                </button>
              ))}
            </div>
            <form onSubmit={submitSearch} className="search-form">
              <div className="search-input-wrap">
                <Search size={19} className="search-input-icon" />
                <input
                  ref={inputRef}
                  value={query}
                  onChange={(event) => { setQuery(event.target.value); setError('') }}
                  placeholder={placeholder}
                  autoComplete="off"
                  aria-label={placeholder}
                />
                {(loading || suggesting) && (
                  <span className="search-input-status" role="status" aria-label={loading ? loadingMessage : 'Loading suggestions'}>
                    <LoaderCircle size={16} className="spin" />
                  </span>
                )}
                {query && !loading && !suggesting && <button className="clear-input" type="button" onClick={() => { setQuery(''); setSuggestions([]); inputRef.current?.focus() }} aria-label="Clear search"><X size={15} /></button>}
                <AnimatePresence>
                  {suggestions.length > 0 && ['company', 'director'].includes(mode) && (
                    <motion.div className="suggestion-menu" initial={{ opacity: 0, y: 5 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 5 }}>
                      {suggestions.map((item, index) => (
                        <button key={`${item.value || item.din || item.label}-${index}`} type="button" className="suggestion-row" onClick={() => mode === 'company' ? searchCompanies(item.value || item.label) : searchDirector(item.name || item.label, item.din)}>
                          <span className="suggestion-icon">{mode === 'company' ? <Building2 size={16} /> : <Fingerprint size={16} />}</span>
                          <span className="suggestion-copy"><strong>{item.label || item.name}</strong><small>{mode === 'company' ? item.value || item.source : [item.din && `DIN ${item.din}`, item.company_name].filter(Boolean).join(' · ') || item.source}</small></span>
                          <ArrowUpRight size={15} className="suggestion-arrow" />
                        </button>
                      ))}
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
              {mode === 'startup' && (
                <div className="startup-controls">
                  <label className="select-wrap">
                    <span className="sr-only">Certificate type</span>
                    <select value={startupType} onChange={(event) => setStartupType(event.target.value)}>
                      <option value="recognition">DPIIT Recognition</option>
                      <option value="eighty-iac">80-IAC Certificate</option>
                    </select><ChevronDown size={15} />
                  </label>
                  <input value={certificateNumber} onChange={(event) => setCertificateNumber(event.target.value)} placeholder="Certificate no. (optional)" aria-label="Certificate number" />
                </div>
              )}
              <button className="search-button" type="submit" disabled={isPending}>
                {mode === 'startup' ? <BadgeCheck size={17} /> : <Search size={17} />}
                <span>{mode === 'startup' ? 'Check certificate' : 'Search records'}</span><ArrowRight size={16} />
              </button>
            </form>
            <div className="search-footnote"><span><span className="tiny-live-dot" /> Live data when available</span><span>Encrypted in transit</span></div>
          </motion.div>
        </section>

        <AnimatePresence mode="wait">
          {error && <motion.div key="error" {...fadeUp} className="notice notice-error"><CircleAlert size={17} /><span>{error}</span><button onClick={() => setError('')} aria-label="Dismiss error"><X size={16} /></button></motion.div>}
          {result && resultMode === 'company' && result.found && <CompanyResult key="company-result" data={result} onDirector={openDirector} />}
          {!loading && result && resultMode === 'director' && result.found && <DirectorResult key="director-result" data={result} onCompany={openCompany} />}
          {!loading && result && resultMode === 'startup' && <StartupResult key="startup-result" data={result} />}
        </AnimatePresence>

        {!result && !error && !isPending && <DiscoverySection onCompany={openCompany} onDirector={openDirector} />}

        <footer className="page-footer">
          <div className="footer-brand"><span className="footer-mark"><Landmark size={14} /></span><span>CompanyCheck</span><span className="footer-separator">/</span><span>Research with confidence</span></div>
          <div className="footer-note">Data can change. Confirm important decisions with official records.</div>
        </footer>
      </main>
    </div>
  )
}

function SourcePill({ source }) {
  const value = String(source || '')
  const isLive = ['live', 'live+local', 'startupindia.gov.in'].includes(value)
  const label = {
    live: 'Live data',
    'live+local': 'Live + local',
    'startupindia.gov.in': 'Startup India',
    none: 'Unavailable',
  }[value] || 'Local dataset'
  return <span className={`source-pill ${isLive ? 'source-live' : 'source-local'}`}><span />{label}</span>
}

function SectionTitle({ eyebrow, title, action }) {
  return <div className="section-heading"><div><p className="section-eyebrow">{eyebrow}</p><h2>{title}</h2></div>{action}</div>
}

function CompanyResult({ data, onDirector }) {
  const [certificateChecks, setCertificateChecks] = useState(null)
  const [certificateCheckError, setCertificateCheckError] = useState('')
  const companyName = data.company_name || data.query
  const directorTotal = data.directors?.length || data.director_count
  const metrics = [
    { label: 'Company status', value: data.company_status || 'Not listed', icon: ShieldCheck, positive: /active/i.test(data.company_status || '') },
    { label: 'Incorporated', value: data.incorporation_date || 'Not listed', icon: Clock3 },
    { label: 'Company age', value: data.company_age || 'Not listed', icon: ArrowDownRight },
    { label: 'Directors', value: directorTotal ?? 'Not listed', icon: Users },
  ]
  const fields = [
    ['Legal entity type', data.company_type],
    ['Company class', data.company_class],
    ['Category', data.company_category],
    ['ROC jurisdiction', data.roc],
    ['Registration number', data.registration_number],
    ['Last financials filed', data.financials_filed_date],
    ['Last AGM', data.last_agm_date],
    ['Last balance sheet', data.last_balance_sheet_date],
    ['Authorized capital', formatMoney(data.authorized_capital)],
    ['Paid-up capital', formatMoney(data.paid_up_capital)],
    ['Active charges', data.active_charges],
    ['Postal code', data.postal_code],
  ]

  useEffect(() => {
    let active = true
    setCertificateChecks(null)
    setCertificateCheckError('')
    postJson('/company/certificates', { company_name: companyName })
      .then((response) => {
        if (active) setCertificateChecks(response.certificates)
      })
      .catch((reason) => {
        if (active) setCertificateCheckError(reason.message)
      })
    return () => { active = false }
  }, [companyName])

  return (
    <motion.section {...fadeUp} className="results-section">
      <div className="result-toolbar"><div className="result-breadcrumb"><span>Search results</span><span>/</span><span>Company profile</span></div><SourcePill source={data.source} /></div>
      <div className="company-heading glass">
        <div className="company-avatar"><Building2 size={25} /></div>
        <div className="company-heading-copy"><div className="company-label">CORPORATE PROFILE</div><h2>{data.company_name || data.query}</h2><div className="company-ids"><span>{data.cin || data.llpin || 'Identifier unavailable'}</span>{data.identifier && <button onClick={() => navigator.clipboard?.writeText(data.identifier)} title="Copy identifier"><Fingerprint size={13} /> Copy ID</button>}</div></div>
        <div className="company-heading-actions">
          {data.profile_url && <a className="outline-button" href={data.profile_url} target="_blank" rel="noopener noreferrer"><ExternalLink size={15} /> Source profile</a>}
        </div>
      </div>

      <div className="metrics-grid">
        {metrics.map(({ label, value, icon: Icon, positive }, index) => <motion.div key={label} className="metric-card glass" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: index * 0.06 }}><span className="metric-icon"><Icon size={17} /></span><span className="metric-label">{label}</span><strong className={positive ? 'metric-positive' : ''}>{value}</strong></motion.div>)}
      </div>

      <div className="result-columns">
        <div className="result-main">
          <section className="content-card glass">
            <SectionTitle eyebrow="AT A GLANCE" title="Company details" />
            <div className="details-grid">{fields.filter(([, value]) => value !== null && value !== undefined && value !== '').map(([label, value]) => <div className="detail-item" key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>
          </section>
          <CompanyCertificateStatus
            data={data}
            checks={certificateChecks}
            error={certificateCheckError}
          />
          <section className="content-card glass">
            <SectionTitle eyebrow="WHAT THEY DO" title="Business activity" />
            <p className="activity-copy">{data.business_activity || 'Business activity details are not available in the current record.'}</p>
          </section>
          <section className="content-card glass">
            <SectionTitle eyebrow="REGISTERED ADDRESS" title="Office location" />
            <div className="address-block"><span className="address-icon"><Landmark size={17} /></span><p>{data.registered_office_address || 'Registered office address not available.'}</p></div>
          </section>
        </div>
        <aside className="result-aside">
          <section className="content-card glass">
            <SectionTitle eyebrow="PEOPLE & GOVERNANCE" title={`Directors${data.directors?.length ? ` · ${data.directors.length}` : ''}`} />
            {data.directors?.length ? <div className="director-list">{data.directors.map((person, index) => <button className="director-row" key={`${person.din || person.name}-${index}`} onClick={() => onDirector(person)}><span className="person-avatar">{initials(person.name)}</span><span className="director-copy"><strong>{person.name || 'Director name unavailable'}</strong><small>{[person.designation, person.din && `DIN ${person.din}`].filter(Boolean).join(' · ')}</small></span><ArrowUpRight size={15} /></button>)}</div> : <p className="muted-copy">No director records are included in this result.</p>}
            <p className="legal-note">A directorship is not proof of share ownership or beneficial control.</p>
          </section>
          {data.gst_details?.length > 0 && <section className="content-card glass">
            <SectionTitle eyebrow="TAX REGISTRATIONS" title={`GST records · ${data.gst_details.length}`} />
            <div className="gst-list">{data.gst_details.slice(0, 8).map((gst, index) => <div className="gst-row" key={`${gst.gst_number}-${index}`}><div><strong>{gst.state || 'State not listed'}</strong><small>{gst.gst_number || 'GSTIN unavailable'}</small></div><span>{gst.registration_date || '—'}</span></div>)}</div>
          </section>}
          <div className="aside-disclaimer"><ShieldCheck size={15} /><span>Information is provided for research, not legal or financial advice.</span></div>
        </aside>
      </div>
    </motion.section>
  )
}

function CompanyCertificateStatus({ data, checks, error }) {
  const incorporationRecordAvailable = Boolean(
    (data.cin || data.llpin) && data.incorporation_date,
  )
  const rows = [
    {
      id: 'cof',
      title: 'COF / Certificate of Incorporation',
      status: incorporationRecordAvailable ? 'record' : 'missing',
      detail: incorporationRecordAvailable
        ? `Company ID and incorporation date (${data.incorporation_date}) appear in the company profile. The certificate file itself is not provided.`
        : 'No incorporation ID and date combination is available in this profile.',
    },
    ...[
      ['recognition', 'Startup India recognition (COR)'],
      ['eighty_iac', '80-IAC certificate'],
    ].map(([id, title]) => {
      const result = checks?.[id]
      return {
        id,
        title,
        status: !checks ? (error ? 'unknown' : 'checking') : !result?.ok ? 'unknown' : result.found ? 'yes' : 'no',
        detail: !checks
          ? error || 'Checking the Startup India validation service…'
          : result?.ok
            ? result.found
              ? result.message || 'A matching record was found in the Startup India validation service.'
              : result.message || 'No matching record was found for this company name.'
            : result?.message || 'The Startup India validation service could not verify this certificate.',
        url: result?.certificate_available ? result.certificate_url : null,
      }
    }),
  ]

  return (
    <section className="content-card glass certificate-card">
      <SectionTitle eyebrow="CERTIFICATE STATUS" title="Incorporation & startup certificates" />
      <div className="certificate-status-list">
        {rows.map((row) => (
          <div className="certificate-status-row" key={row.id}>
            <span className={`certificate-status-icon status-${row.status}`}>
              {row.status === 'checking' ? <LoaderCircle size={17} className="spin" /> : row.status === 'yes' || row.status === 'record' ? <Check size={17} /> : row.status === 'no' || row.status === 'missing' ? <X size={17} /> : <CircleAlert size={17} />}
            </span>
            <span className="certificate-status-copy">
              <strong>{row.title}</strong>
              <small>{row.detail}</small>
            </span>
            <span className={`certificate-status-label status-label-${row.status}`}>
              {row.status === 'checking' ? 'Checking' : row.status === 'yes' ? 'Found' : row.status === 'no' ? 'Not found' : row.status === 'record' ? 'Record shown' : row.status === 'missing' ? 'Not shown' : 'Unverified'}
            </span>
            {row.url && <a className="certificate-download" href={row.url} target="_blank" rel="noopener noreferrer" aria-label={`Open ${row.title}`}><ExternalLink size={16} /></a>}
          </div>
        ))}
      </div>
      <p className="certificate-footnote">Startup India results are name-based validation responses. “Not found” is not proof that no certificate exists. COF status reflects profile registration details, not a verified certificate copy.</p>
    </section>
  )
}

function DirectorResult({ data, onCompany }) {
  return (
    <motion.section {...fadeUp} className="results-section">
      <div className="result-toolbar"><div className="result-breadcrumb"><span>Search results</span><span>/</span><span>Director connections</span></div><SourcePill source={data.source} /></div>
      <div className="director-banner glass"><div className="large-person-avatar">{initials(data.name)}</div><div className="director-banner-copy"><p className="company-label">DIRECTOR CONNECTIONS</p><h2>{data.name || 'Director'}</h2><p>{data.din ? `Director Identification Number · ${data.din}` : 'Company associations found in available records'}</p></div><div className="company-count"><strong>{data.count || 0}</strong><span>linked {data.count === 1 ? 'company' : 'companies'}</span></div></div>
      <div className="result-section-top"><SectionTitle eyebrow="ASSOCIATED ENTITIES" title="Company connections" /><span className="subtle-count">{data.count || 0} records</span></div>
      {data.companies?.length ? <div className="companies-grid">{data.companies.map((company, index) => <motion.button key={company.identifier || company.company_name} className="connection-card glass" onClick={() => onCompany(company.cin || company.identifier || company.company_name)} initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(index * 0.045, 0.36) }}><div className="connection-card-top"><span className="company-avatar small"><Building2 size={17} /></span><span className="connection-status">{company.company_status || 'Status unknown'}</span></div><h3>{company.company_name || 'Company name unavailable'}</h3><span className="connection-id">{company.cin || company.identifier || 'Identifier unavailable'}</span><p className="connection-role">{[company.designation, company.appointment_date && `Since ${company.appointment_date}`].filter(Boolean).join(' · ') || 'Associated company record'}</p><div className="connection-bottom"><span>View company profile</span><ArrowUpRight size={15} /></div></motion.button>)}</div> : <div className="empty-card glass"><Search size={22} /><strong>No associated companies found</strong><span>Try a full director name or an 8-digit DIN.</span></div>}
      <p className="legal-note director-caveat">These results reflect directorship or company association records, not necessarily equity ownership.</p>
    </motion.section>
  )
}

function StartupResult({ data }) {
  const found = data.found && data.ok
  return (
    <motion.section {...fadeUp} className="startup-result glass">
      <div className={`startup-result-icon ${found ? 'is-found' : ''}`}>{found ? <Check size={24} /> : <FileCheck2 size={24} />}</div>
      <div className="startup-result-content"><p className="section-eyebrow">STARTUP INDIA · DPIIT VALIDATION</p><h2>{found ? 'Certificate record found' : data.ok ? 'No matching record found' : 'Validation service unavailable'}</h2><p>{data.message || 'The source did not return a result.'}</p>{data.certificate_type_label && <span className="startup-type">{data.certificate_type_label}</span>}{data.certificate_available && data.certificate_url && <a className="outline-button certificate-link" href={data.certificate_url} target="_blank" rel="noopener noreferrer"><FileCheck2 size={15} /> Open certificate <ExternalLink size={13} /></a>}<p className="disclaimer">Validation result from the Startup India service. Confirm the details with the issuing authority before relying on them.</p></div>
      <SourcePill source={data.source} />
    </motion.section>
  )
}

function DiscoverySection({ onCompany, onDirector }) {
  const examples = [
    { title: 'Search a company', text: 'Start with an official name or CIN.', icon: Building2, action: () => onCompany('INFOSYS BPM LIMITED'), label: 'Try Infosys BPM' },
    { title: 'Trace a director', text: 'See linked entities for a director.', icon: Users, action: () => onDirector({ name: 'ANANTHARAMAN RADHAKRISHNAN', din: '07516278' }), label: 'Try a sample director' },
  ]
  return (
    <motion.section {...fadeUp} className="discovery-section">
      <div className="discovery-intro"><div className="discovery-symbol"><Search size={17} /></div><div><span className="section-eyebrow">START EXPLORING</span><h2>One search. A clearer picture.</h2><p>Search live public company records or explore the included sample dataset.</p></div></div>
      <div className="discovery-grid">{examples.map(({ title, text, icon: Icon, action, label }, index) => <motion.button key={title} className="discovery-card glass" onClick={action} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.08 + index * 0.08 }}><span className="discovery-card-icon"><Icon size={18} /></span><strong>{title}</strong><span className="discovery-text">{text}</span><span className="discovery-action">{label}<ArrowRight size={14} /></span></motion.button>)}</div>
      <div className="discovery-bottom"><div className="bottom-feature"><span className="feature-icon"><Building2 size={16} /></span><span><strong>Public company records</strong><small>Search live sources and included sample records.</small></span></div><div className="bottom-feature"><span className="feature-icon"><LockKeyhole size={16} /></span><span><strong>No database, no profile</strong><small>Searches are not saved to a user account.</small></span></div></div>
    </motion.section>
  )
}

function formatMoney(value) {
  if (value === null || value === undefined || value === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? `₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 }).format(number)}` : String(value)
}

function initials(name = '') {
  return String(name).trim().split(/\s+/).slice(0, 2).map((part) => part[0] || '').join('').toUpperCase() || '—'
}

export default App
