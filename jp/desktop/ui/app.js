'use strict'
// The page only draws and asks: every action is a method of jp/desktop/api.py. All data goes in as text, never as HTML.

const $ = (s) => document.querySelector(s)
const app = $('#app'), dialog = $('#dialog')
let S = null            // last state()
let view = 'jobs'
let filter = { status: 'open', text: '' }
let selected = null
let settingsPage = ''

function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag)
  let value
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue
    if (k === 'class') el.className = v
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v)
    else if (k === 'value' && tag !== 'button' && tag !== 'option') value = v
    else if (k === 'checked' || k === 'disabled') el[k] = v
    else el.setAttribute(k, v === true ? '' : v)
  }
  el.append(...kids.flat(Infinity).filter((k) => k != null && k !== false))
  if (value !== undefined) el.value = value
  return el
}

let toastTimer
function toast(text, bad = false) {
  const t = $('#toast')
  t.textContent = text; t.className = bad ? 'bad' : ''; t.hidden = false
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true }, bad ? 12000 : 4500)
}

async function call(name, ...args) {
  const r = await window.pywebview.api[name](...args)
  if (!r.ok) { toast(r.error, true); throw new Error(r.error) }
  return r.data
}
/** a handler that disables its button while it works; errors are already shown by call() */
const act = (fn) => async (e) => {
  const b = e?.submitter ?? (e?.currentTarget?.tagName === 'BUTTON' ? e.currentTarget : null)
  if (b) b.disabled = true
  try { await fn(e) } catch (err) { console.warn(err) } finally { if (b) b.disabled = false }
}
const money = (n) => `$${n.toFixed(2)}`
const LABEL = { new: 'New', review: 'Worth a look', apply: 'Strong fit', prepped: 'CV ready', applied: 'Applied', interview: 'Interview', offer: 'Offer',
  rejected: 'Rejected', withdrawn: 'Withdrawn', skip: 'Skipped' }
const field = (label, input, help) => h('label', { class: 'field' }, label, help && h('span', { class: 'dim small' }, help), input)

// ------------------------------------------------------------------ dialogs
/** resolves with the pressed button's value, or '' when dismissed. The first button gets the focus. */
function ask(title, body, buttons) {
  dialog.replaceChildren(h('form', { method: 'dialog', class: 'stack' }, h('h1', { id: 'dialog-title' }, title), body,
    h('div', { class: 'row' }, buttons.map(([value, label, cls], i) => h('button', { value, class: cls, autofocus: i === 0, formnovalidate: value !== 'go' }, label)))))
  dialog.returnValue = ''
  dialog.showModal()
  return new Promise((res) => dialog.addEventListener('close', () => { const v = dialog.returnValue; dialog.returnValue = ''; res(v) }, { once: true }))
}

// ------------------------------------------------------------------ setup
const STEPS = [['key', 'Connect Claude'], ['cv', 'Your CV'], ['preferences', 'What you want']]
function setupPage(step, ...body) {
  app.replaceChildren(h('main', { class: 'setup' },
    h('ol', { class: 'steps' }, STEPS.map(([id, label], i) => h('li', { 'aria-current': id === step ? 'step' : null }, `${i + 1}. ${label}`))),
    h('div', { class: 'stack' }, body)))
  scrollTo(0, 0)
}

function keyForm(done) {
  const key = h('input', { type: 'password', required: true, autocomplete: 'off', spellcheck: 'false', placeholder: 'sk-ant-…', 'aria-describedby': 'key-help' })
  return h('form', { class: 'panel stack', onsubmit: act(async (e) => { e.preventDefault(); await call('set_key', key.value); key.value = ''; await done() }) },
    field('Anthropic API key', key),
    h('p', { id: 'key-help', class: 'dim small' }, 'Stored encrypted for your Windows account on this PC, and sent only to Anthropic.'),
    h('div', { class: 'row' }, h('button', { class: 'go' }, 'Connect'),
      h('button', { type: 'button', onclick: act(() => call('open_console')) }, 'Get a key in the Anthropic Console')))
}

function keyStep() {
  setupPage('key',
    h('h1', {}, 'Find jobs that fit, with a CV made for each one'),
    h('p', {}, 'JP looks through job boards for you, tells you honestly which jobs fit, and builds a tailored CV from facts you confirmed. You press Submit yourself, always.'),
    h('p', {}, `The reading and writing is done by Claude, through your own Anthropic account. You pay Anthropic directly: roughly ${money(S.usage.each.score)} to score a job and ${money(S.usage.each.prep)} for a tailored CV with a company brief. Add a few dollars of credit there first.`),
    keyForm(refresh),
    h('p', { class: 'dim small' }, 'What leaves this PC: your CV, preferences and the job posts you score go to Anthropic to be processed. Requests for jobs go to public job boards without your name. JP has no server and collects nothing.'))
}

function cvStep() {
  setupPage('cv', h('h1', {}, 'Add your CV'),
    h('p', {}, 'JP splits it into single statements. You then tick the ones that are true, and only those can ever appear in an application.'),
    h('div', { class: 'panel stack' },
      h('div', { class: 'row' }, h('button', { class: 'go', disabled: !!S.task?.running, onclick: act(pickCv) }, 'Choose a file…'),
        h('span', { class: 'dim' }, 'PDF, Word or text, in English or Polish')),
      h('p', { class: 'dim small' }, `The text is sent to Anthropic once, for about ${money(S.usage.each.import)}.`)))
}
async function pickCv() { if (await call('import_cv')) await poll() }

function claimRow(line, box) {
  const ok = h('input', { type: 'checkbox', checked: line.ok ?? !line.warn, 'aria-label': 'This is true' })
  const text = h('textarea', { rows: 1, value: line.text, 'aria-label': 'Statement' })
  box.push(() => ({ text: text.value, warn: line.warn, ok: ok.checked && !!text.value.trim() }))
  return h('div', { class: 'claim' }, ok, text, line.warn && h('span', { class: 'warn' }, line.warn))
}

function claimList(lines, box) {
  const wrap = h('div', { class: 'stack tight' }, lines.map((l) => claimRow(l, box)))
  return h('div', { class: 'stack tight' }, wrap, h('div', {}, h('button', { type: 'button', class: 'link small', onclick: () => {
    wrap.append(claimRow({ text: '', ok: true }, box)); wrap.lastChild.querySelector('textarea').focus() } }, 'Add a line')))
}

/** the review form, or null when no CV was read yet */
async function cvForm(after) {
  const cv = await call('get_cv')
  if (!cv) return null
  const get = {}, one = {}
  cv.last_name ||= (cv.name || '').trim().split(/\s+/).slice(1).at(-1) || ''
  const text = (k, label, props = {}) => { one[k] = h('input', { value: cv[k] || '', ...props }); return field(label, one[k]) }
  const single = (k) => { const box = []; get[k] = () => box[0](); return claimRow(cv[k] || { text: '' }, box) }
  const many = (k) => { const box = []; get[k] = () => box.map((f) => f()).filter((l) => l.text.trim()); return claimList(cv[k] || [], box) }
  const links = h('input', { value: (cv.links || []).join(' ') })
  const jobs = (cv.jobs || []).map((j) => {
    const box = [], f = {}
    const inp = (k, label, props) => { f[k] = h('input', { value: j[k] || '', ...props }); return field(label, f[k]) }
    const keep = h('input', { type: 'checkbox', checked: true })
    const el = h('section', { class: 'panel stack' },
      h('label', { class: 'check' }, keep, h('h2', {}, `${j.title || 'Job'}, ${j.company || ''}`)),
      h('div', { class: 'two' }, inp('title', 'Job title', { required: true }), inp('company', 'Company', { required: true }),
        inp('start', 'From (YYYY-MM)', { pattern: '\\d{4}(-\\d{1,2})?' }), inp('end', 'To (YYYY-MM, or present)', { pattern: '\\d{4}(-\\d{1,2})?|present' }), inp('location', 'Place')),
      claimList(j.bullets || [], box))
    return { el, keep, value: () => ({ ...j, ...Object.fromEntries(Object.entries(f).map(([k, i]) => [k, i.value.trim()])), bullets: box.map((b) => b()).filter((l) => l.text.trim()) }) }
  })
  return h('form', { class: 'stack', onsubmit: act(async (e) => {
    e.preventDefault()
    const n = await call('save_cv', { ...cv, ...Object.fromEntries(Object.entries(one).map(([k, i]) => [k, i.value.trim()])),
      ...Object.fromEntries(Object.entries(get).map(([k, f]) => [k, f()])), links: links.value.split(/\s+/).filter(Boolean), jobs: jobs.filter((j) => j.keep.checked).map((j) => j.value()) })
    toast(`Saved. ${n.confirmed} statements confirmed.`)
    await after()
  }) },
    h('h1', {}, 'Is this true?'),
    h('p', {}, 'Tick what is correct, fix what is not, and untick anything you would not say in an interview. JP may shorten or reorder these lines for a job, and it blocks any number or name that is not here.'),
    h('section', { class: 'panel stack' }, h('div', { class: 'two' }, text('name', 'Name on the CV', { required: true, autocomplete: 'name' }), text('email', 'Email', { type: 'email', autocomplete: 'email' }),
      text('last_name', 'Family name, as forms ask for it', { autocomplete: 'family-name' }), text('city', 'City'), text('phone', 'Phone', { autocomplete: 'tel' })), field('Links', links, 'LinkedIn, GitHub, portfolio; separate with spaces')),
    h('section', { class: 'panel stack' }, h('h2', {}, 'Title and summary'), single('headline'), single('summary')),
    h('section', { class: 'panel stack' }, h('h2', {}, 'Skills'), many('skills')),
    jobs.map((j) => j.el),
    h('section', { class: 'panel stack' }, h('h2', {}, 'Projects'), many('projects')),
    h('section', { class: 'panel stack' }, h('h2', {}, 'Education and certificates'), many('education')),
    h('section', { class: 'panel stack' }, h('h2', {}, 'Languages'), single('languages')),
    h('div', { class: 'sticky row' }, h('button', { class: 'go' }, 'Save'), h('button', { type: 'button', onclick: act(pickCv) }, 'Use another file…')))
}

const REGIONS = ('AD AE AL AM AR AT AU AZ BA BD BE BG BH BR BY CA CH CL CN CO CR CY CZ DE DK DO DZ EC EE EG ES ET FI FR GB GE GH GR GT HK HR HU ID IE IL IN IQ IS IT ' +
  'JM JO JP KE KH KR KW KZ LB LK LT LU LV MA MD ME MK MT MX MY NG NL NO NP NZ OM PA PE PH PK PL PT PY QA RO RS SA SE SG SI SK SN TH TN TR TW TZ UA UG US UY UZ VE VN ZA').split(' ')

async function preferencesForm(after) {
  const p = await call('get_preferences')
  const names = new Intl.DisplayNames(['en'], { type: 'region' })
  const country = h('select', { required: true, value: (p.country_code || '').toUpperCase() }, h('option', { value: '' }, 'Choose…'),
    REGIONS.map((c) => [c, names.of(c)]).sort((a, b) => a[1].localeCompare(b[1])).map(([c, n]) => h('option', { value: c }, n)))
  const input = (k, props = {}) => h('input', { value: p[k] ?? '', ...props })
  const titles = input('titles', { required: true }), avoid = input('avoid'), places = input('places')
  const availability = input('availability', { placeholder: 'I can start one month after signing.' })
  const pay = input('pay_amount', { inputmode: 'decimal', pattern: '[\\d ,.]*', 'aria-label': 'Amount' })
  const pick = (k, label, list, d, show = (x) => x) => h('select', { 'aria-label': label, value: p[k] || d }, list.map((x) => h('option', { value: x }, show(x))))
  const currency = pick('pay_currency', 'Currency', ['EUR', 'USD', 'GBP', 'PLN', 'CHF'], 'EUR')
  const per = pick('pay_per', 'Per', ['year', 'month', 'day', 'hour'], 'year', (x) => `per ${x}`)
  const checks = (k, list) => {
    const boxes = list.map(([v, l]) => [v, h('input', { type: 'checkbox', checked: (p[k] || []).includes(v) }), l])
    return { el: h('div', { class: 'row' }, boxes.map(([, b, l]) => h('label', { class: 'check' }, b, l))), value: () => boxes.filter(([, b]) => b.checked).map(([v]) => v) }
  }
  const modes = checks('modes', [['remote', 'Remote'], ['hybrid', 'Hybrid'], ['on-site', 'On site']])
  const rights = checks('work_rights', [['EU', 'European Union'], ['UK', 'United Kingdom'], ['US', 'United States']])
  const flag = (k, label) => { const b = h('input', { type: 'checkbox', checked: !!p[k] }); return { b, el: h('label', { class: 'check' }, b, label) } }
  const travel = flag('travel', 'I take jobs with a lot of travel'), relocate = flag('relocate', 'I would relocate'), degree = flag('has_degree', 'I have a university degree')
  const about = h('textarea', { rows: 5, value: p.about || '' }), wishes = h('textarea', { rows: 3, value: p.wishes || '' })
  return h('form', { class: 'stack', onsubmit: act(async (e) => {
    e.preventDefault()
    await call('save_preferences', { titles: titles.value, avoid: avoid.value, places: places.value, country_code: country.value, country: country.selectedOptions[0].text,
      availability: availability.value, pay_amount: pay.value.trim(), pay_currency: currency.value, pay_per: per.value, modes: modes.value(), work_rights: rights.value(),
      travel: travel.b.checked, relocate: relocate.b.checked, has_degree: degree.b.checked, about: about.value, wishes: wishes.value })
    toast('Saved.')
    await after()
  }) },
    h('h1', {}, 'What are you looking for?'),
    h('section', { class: 'panel stack' },
      field('Job titles', titles, 'Separate with commas. JP keeps postings whose title contains one of these.'),
      field('Never show titles with', avoid, 'For example: intern, sales'),
      h('div', { class: 'two' }, field('Country you live in', country), field('Other places you would work', places, 'Cities or countries, with commas')),
      h('fieldset', {}, h('legend', {}, 'Work mode'), modes.el),
      h('fieldset', {}, h('legend', {}, 'I can work without a visa sponsor in'), rights.el),
      h('div', { class: 'stack tight' }, travel.el, relocate.el, degree.el)),
    h('section', { class: 'panel stack' },
      h('fieldset', { class: 'stack tight' }, h('legend', {}, 'Lowest pay you accept, before tax'),
        h('div', { class: 'row' }, h('div', { class: 'grow' }, pay), h('div', {}, currency), h('div', {}, per)),
        h('p', { class: 'dim small' }, 'Optional. Jobs that state less are skipped. JP never puts this number in an application.')),
      field('When you can start', availability, 'Used word for word in letters and forms')),
    h('section', { class: 'panel stack' },
      field('About you', about, 'What Claude reads when judging fit. Correct it freely.'),
      field('What matters to you', wishes, 'Dealbreakers, industries you like or avoid, team size, anything')),
    h('div', { class: 'sticky row' }, h('button', { class: 'go' }, 'Save')))
}

// ------------------------------------------------------------------ main frame
const NAV = [['jobs', 'Jobs'], ['interviews', 'Interviews'], ['settings', 'Settings']]
function frame(...body) {
  const key = view + settingsPage, old = $('.main')?.scrollTop ?? 0, same = $('.frame')?.dataset.view === key
  app.replaceChildren(h('div', { class: 'frame', 'data-view': key },
    h('nav', { class: 'side', 'aria-label': 'Main' }, h('div', { class: 'mark' }, 'JP'),
      NAV.map(([id, label]) => h('button', { 'aria-current': view === id ? 'page' : null, onclick: act(() => { view = id; settingsPage = ''; return refresh() }) }, label)),
      h('div', { class: 'foot' }, 'Claude this month', h('br'), `about ${money(S.usage.month)}`)),
    h('main', { class: 'main' }, body)))
  if (same) $('.main').scrollTop = old
}

async function jobsView() {
  const d = await call('jobs', filter.status, filter.text)
  const opts = [['open', 'Open'], ['', 'All'], ...Object.entries(LABEL)]
  const status = h('select', { 'aria-label': 'Show', value: filter.status, onchange: act((e) => { filter.status = e.target.value; return draw() }) },
    opts.map(([v, l]) => h('option', { value: v }, d.counts[v] != null ? `${l} (${d.counts[v]})` : l)))
  const search = h('input', { type: 'search', placeholder: 'Search title, company, place', 'aria-label': 'Search', value: filter.text,
    onchange: act((e) => { filter.text = e.target.value; return draw() }) })
  const total = Object.values(d.counts).reduce((a, b) => a + b, 0)
  const row = (j) => h('button', { class: 'job', 'aria-pressed': String(j.job_id === selected), onclick: act(() => { selected = j.job_id; return draw() }) },
    h('span', { class: `score ${j.score == null ? 'none' : j.score >= 70 ? 'high' : ''}`, title: j.score == null ? 'Not scored yet' : 'Fit out of 100' }, String(j.score ?? '–')),
    h('span', {}, h('b', {}, j.role || 'Untitled'), h('span', { class: 'dim small' }, [j.company, j.location].filter(Boolean).join(' · ')),
      h('span', { class: 'small' }, LABEL[j.status] + (d.due.includes(j.job_id) ? ' · follow up now' : ''))))
  const list = d.jobs.length ? h('div', { class: 'list' }, d.jobs.map(row))
    : h('div', { class: 'empty stack' }, total ? h('p', {}, 'No jobs match this filter.')
      : [h('h2', {}, 'No jobs yet'), h('p', {}, 'Search the job boards for your titles, or paste a posting you found yourself. Searching is free; scoring uses your Anthropic credit.')])
  const side = await detail()
  frame(h('div', { class: 'stack' },
    h('div', { class: 'row' }, h('h1', { class: 'grow' }, 'Jobs'),
      h('button', { class: total ? '' : 'go', onclick: act(async () => { await call('find_jobs'); await poll() }) }, 'Find new jobs'),
      h('button', { class: d.unscored ? 'go' : '', disabled: !d.unscored, onclick: act(() => scoreDialog(d.unscored)) }, d.unscored ? `Score ${d.unscored} new…` : 'All scored'),
      h('button', { onclick: act(() => addDialog()) }, 'Add a job…')),
    h('div', { class: 'row' }, h('div', { class: 'grow' }, search), h('div', {}, status)),
    h('div', { class: 'jobs' }, list, side)))
}

async function scoreDialog(n) {
  const count = h('input', { type: 'number', min: 1, max: Math.min(100, n), value: Math.min(25, n), required: true })
  const cost = h('p', { class: 'dim' })
  const show = () => { cost.textContent = `About ${money((+count.value || 0) * S.usage.each.score)} from your Anthropic credit. Jobs ruled out by your own limits cost nothing.` }
  count.addEventListener('input', show); show()
  if (await ask('Score new jobs', h('div', { class: 'stack' }, field(`How many of the ${n}?`, count), cost), [['go', 'Score them', 'go'], ['', 'Cancel']]) === 'go') {
    await call('score_jobs', null, +count.value); await poll()
  }
}

async function addDialog(fill = {}) {
  const role = h('input', { value: fill.role || '' }), company = h('input', { value: fill.company || '' })
  const url = h('input', { type: 'url', value: fill.url || '', placeholder: 'https://' }), text = h('textarea', { rows: 9, value: fill.text || '' })
  const r = await ask('Add a job', h('div', { class: 'stack' },
    h('p', { class: 'dim' }, 'Open the posting in your browser and copy its text. For LinkedIn this is the only way: JP never opens LinkedIn.'),
    h('div', { class: 'two' }, field('Job title', role), field('Company', company)), field('Link', url), field('Job description', text)),
    [['go', 'Add', 'go'], ['file', 'From a file or alert email…'], ['', 'Cancel']])
  const now = { role: role.value, company: company.value, url: url.value, text: text.value }
  if (r === 'go') {
    const res = await window.pywebview.api.add_job(now)
    if (!res.ok) { toast(res.error, true); return addDialog(now) }
    selected = res.data.job_id; filter = { status: '', text: '' }
    toast(res.data.created ? 'Added.' : res.data.changed ? 'JP already had this job. The new text replaced the old one; score it again.' : 'JP already had this job with this text.')
    await draw()
  } else if (r === 'file') {
    const got = await call('import_job_file')
    if (got?.fill) return addDialog(got.fill)
    if (got) { toast(`${got.cards} jobs in the email, ${got.new} new.`); await draw() }
  }
}

const bullets = (title, items) => items?.length ? h('div', {}, h('h3', {}, title), h('ul', { class: 'reasons' }, items.map((x) => h('li', {}, x)))) : null
const FILES = { 'company_brief.md': 'Company brief', 'cover_letter.md': 'Cover letter (text)', 'answers.md': 'Draft answers for the form' }

async function detail() {
  if (!selected) return h('div', { class: 'empty dim' }, 'Pick a job to see why it fits, prepare a CV, or fill its form.')
  let j
  try { j = await call('job', selected) } catch { selected = null; return h('div') }
  const status = h('select', { 'aria-label': 'Status', value: j.status, onchange: act(async (e) => { await call('set_status', j.job_id, e.target.value); await draw() }) },
    Object.entries(LABEL).map(([v, l]) => h('option', { value: v }, l)))
  const cv = j.files.some((f) => f.startsWith('CV - ')), w = j.why
  return h('article', { class: 'detail stack' },
    h('div', {}, h('h2', {}, j.role), h('p', { class: 'dim' }, [j.company, j.location, j.pay].filter(Boolean).join(' · ')),
      j.posted_at && h('p', { class: 'dim small' }, `First published ${j.posted_at}`), j.source === 'himalayas' && h('p', { class: 'dim small' }, 'Found on Himalayas (himalayas.app)')),
    h('div', { class: 'row' }, j.score != null && h('span', { class: `score ${j.score >= 70 ? 'high' : ''}` }, `${j.score}/100`), h('div', {}, status),
      j.url && h('button', { onclick: act(() => call('open_url', j.url)) }, 'Open posting')),
    !j.full_text && h('div', { class: 'note stack tight' }, 'Only the alert email is known. Open the posting and paste its text to score it properly.',
      h('div', {}, h('button', { onclick: act(() => addDialog({ role: j.role, company: j.company, url: j.url })) }, 'Paste the description…'))),
    h('div', { class: 'row' },
      j.score == null && h('button', { class: 'go', onclick: act(async () => { await call('score_jobs', [j.job_id]); await poll() }) }, `Score it (about ${money(S.usage.each.score)})`),
      h('button', { class: j.score != null && !cv ? 'go' : '', disabled: !j.full_text, onclick: act(() => prepDialog(j, cv)) }, cv ? 'Make the CV again…' : 'Prepare my CV…'),
      cv && h('button', { class: 'go', onclick: act(() => formDialog(j)) }, 'Fill the form…'),
      cv && h('button', { disabled: !['new', 'skip', 'review', 'apply', 'prepped'].includes(j.status), onclick: act(async () => { await call('set_status', j.job_id, 'applied'); toast('Marked as applied. JP reminds you to follow up in 7 days.'); await draw() }) }, 'I applied')),
    j.follow_up_on && h('p', { class: 'dim' }, `Applied ${j.applied_on}. Follow up on ${j.follow_up_on}.`),
    j.files.length > 0 && h('div', { class: 'stack tight' }, h('h3', {}, 'Files'),
      j.files.map((f) => h('div', {}, h('button', { class: 'link', onclick: act(() => f.endsWith('.md') ? readDialog(j.job_id, f) : call('open_file', j.job_id, f)) }, FILES[f] || f))),
      h('div', {}, h('button', { class: 'small', onclick: act(() => call('open_folder', j.job_id)) }, 'Open folder'))),
    bullets('Ruled out because', j.why_rules),
    w && h('div', { class: 'stack' }, h('p', {}, w.reasoning), bullets('You match', w.matched), bullets('You are missing', w.missing_must_haves), bullets('Check first', w.flags)),
    h('details', { open: !w }, h('summary', {}, 'Job description'), h('div', { class: 'posting' }, j.posting_text || 'No text.')))
}

async function readDialog(id, name) {
  await ask(FILES[name] || name, h('div', { class: 'posting', tabindex: 0 }, await call('read_file', id, name)), [['', 'Close']])
}

async function prepDialog(j, again) {
  const letter = h('input', { type: 'checkbox', checked: !!j.why?.cover_letter_requested })
  const r = await ask(`Prepare for ${j.company}`, h('div', { class: 'stack' },
    h('p', {}, `JP reads up on the company and makes a CV of at most two pages that leads with what this job asks for. Every line comes from what you confirmed.${again ? ' The current PDF is replaced.' : ''}`),
    h('label', { class: 'check' }, letter, 'Write a cover letter too'),
    h('p', { class: 'dim' }, `About ${money(S.usage.each.prep)} from your Anthropic credit; takes a few minutes.`)), [['go', 'Prepare', 'go'], ['', 'Cancel']])
  if (r === 'go') { await call('prepare', j.job_id, letter.checked); await poll() }
}

async function formDialog(j) {
  const must = ['himalayas', 'rwfa', 'linkedin', ''].includes(j.form)
  const url = h('input', { type: 'url', placeholder: 'https://', required: must })
  const r = await ask('Fill the application form', h('div', { class: 'stack' },
    h('p', {}, 'JP opens the employer\'s form in Microsoft Edge, fills your details, attaches the CV and drafts answers. Yellow fields are drafts to check, orange ones are yours to answer. JP cannot press Submit.'),
    (must || j.form === 'unknown') && field('Address of the form', url, 'This posting does not lead straight to a known form. Open it, click Apply, and copy the address of the page that opens.')),
    [['go', 'Open the form', 'go'], ['', 'Cancel']])
  if (r === 'go') { await call('fill_form', j.job_id, url.value); await poll() }
}

// ------------------------------------------------------------------ interviews
async function interviewsView() {
  const d = await call('meetings')
  const row = (m) => h('div', { class: 'row' }, h('div', { class: 'grow' }, h('b', {}, m.title), h('div', { class: 'dim small' }, [m.date, m.time].filter(Boolean).join(' '))),
    h('div', { class: 'grow' }, h('select', { 'aria-label': `Job for ${m.title}`, value: m.job_id ?? '', onchange: act(async (e) => {
      if (e.target.value) { await call('link_meeting', m.file, +e.target.value); toast('Saved with the job.'); await draw() } }) },
      h('option', { value: '' }, 'Belongs to…'), d.jobs.map((j) => h('option', { value: j.job_id }, `${j.company}: ${j.role}`)))))
  frame(h('div', { class: 'stack narrow' },
    h('div', { class: 'row' }, h('h1', { class: 'grow' }, 'Interviews'), S.notes.installed && h('button', { class: 'go', onclick: act(startNotes) }, 'Open JP Notes')),
    S.notes.installed ? h('p', {}, 'JP Notes records a call and writes the transcript and a summary on this PC; nothing is uploaded. Its first start downloads speech and notes models (5 to 12 GB). Finished meetings appear here about a minute after they end.')
      : h('p', { class: 'note' }, 'JP Notes is not installed. Run the JP installer again and tick "Meeting notes".'),
    d.meetings.length ? h('div', { class: 'panel stack' }, d.meetings.map(row)) : h('div', { class: 'empty dim' }, 'No meetings yet.')))
}

async function startNotes() {
  if (!S.notes.consented) {
    const box = h('input', { type: 'checkbox', required: true })
    const r = await ask('Before you record anyone', h('div', { class: 'stack' },
      h('p', {}, 'In many countries, and in several US states, recording a call without everyone\'s agreement is illegal. Employers may also forbid it. Nobody on the call sees that JP Notes is recording.'),
      h('p', {}, 'Ask at the start, for example: "Do you mind if I record this for my own notes?" If anyone says no, do not record.'),
      h('label', { class: 'check' }, box, 'I will ask everyone on the call before I record, and I am responsible for following the law where we are.')),
      [['go', 'Agree and open', 'go'], ['', 'Cancel']])
    if (r !== 'go') return
    await call('confirm_recording')
  }
  await call('start_notes')
  toast('JP Notes is opening.')
  await refresh()
}

// ------------------------------------------------------------------ settings
async function settingsView() {
  const back = async () => { settingsPage = ''; await refresh() }
  const cancel = h('div', {}, h('button', { class: 'link', onclick: act(async () => { await call('discard_draft'); await back() }) }, 'Back to settings'))
  if (settingsPage === 'cv') return frame(h('div', { class: 'stack narrow' }, cancel, await cvForm(back)))
  if (settingsPage === 'preferences') return frame(h('div', { class: 'stack narrow' }, cancel, await preferencesForm(back)))
  const list = await call('companies')
  const name = h('input', {}), url = h('input', { type: 'url', required: true, placeholder: 'https://job-boards.greenhouse.io/company' })
  const go = (p) => act(() => { settingsPage = p; return draw() })
  frame(h('div', { class: 'stack narrow' }, h('h1', {}, 'Settings'),
    h('section', { class: 'panel row' }, h('div', { class: 'grow' }, h('h2', {}, 'You'), h('p', { class: 'dim' }, 'The facts JP may use, and what you are looking for')),
      h('button', { onclick: go('cv') }, 'My CV'), h('button', { onclick: go('preferences') }, 'What I want')),
    h('section', { class: 'panel stack' }, h('h2', {}, 'Employers JP follows'), h('p', { class: 'dim' }, list.map((c) => c.name).join(', ')),
      h('form', { class: 'stack', onsubmit: act(async (e) => { e.preventDefault(); toast(await call('add_company', name.value, url.value)); await draw() }) },
        h('div', { class: 'two' }, field('Company', name), field('Address of its job list', url)), h('div', {}, h('button', {}, 'Add employer')))),
    h('h2', {}, 'Claude'),
    h('p', { class: 'dim' }, `A key is saved. About ${money(S.usage.month)} used this month, estimated from list prices; the Anthropic Console has the exact amount.`),
    keyForm(async () => { toast('New key saved.'); await refresh() }),
    h('div', {}, h('button', { onclick: act(async () => {
      if (await ask('Remove the API key?', h('p', {}, 'JP cannot score or write until you add one again.'), [['', 'Keep it'], ['go', 'Remove']]) === 'go') { await call('forget_key'); await refresh() } }) }, 'Remove the key from this PC')),
    h('section', { class: 'panel stack' }, h('h2', {}, 'Privacy'),
      h('p', {}, 'Everything is in one folder on this PC. Your CV, preferences and the jobs you score are sent to Anthropic under your own account. Job boards see ordinary requests without your name. Forms go to the employer only when you press Submit. JP has no server and no tracking.'),
      h('div', { class: 'row' }, h('button', { onclick: act(() => call('open_data_folder')) }, 'Open JP\'s folder'), S.links.privacy && h('button', { onclick: act(() => call('open_link', 'privacy')) }, 'Privacy policy'),
        S.links.support && h('button', { onclick: act(() => call('open_link', 'support')) }, 'Report a problem or bad AI content'), h('span', { class: 'dim small' }, 'The log for support is data\\app.log'))),
    h('p', { class: 'dim small' }, `JP ${S.version}. Not made or endorsed by Anthropic. JP Notes is a modified version of Yogurt, © 2026 Frigade, MIT licence, and is not affiliated with Frigade. All licences are in the program folder.`)))
}

// ------------------------------------------------------------------ running work
function drawTask() {
  const t = S.task, el = $('#task')
  if (!t) { el.hidden = true; return }
  const r = t.result, form = t.kind === 'form'
  const lists = form && r ? h('div', { class: 'stack tight small' }, bullets('Yours to answer', r.left), bullets('Drafted, check these', r.drafted), bullets('Filled', r.filled), bullets('Attached', r.attached)) : null
  const end = t.error || (form ? 'The form window is closed. If you sent it, press "I applied".' : typeof r === 'string' && r !== 'cv' ? r : 'Done.')
  el.replaceChildren(...[h('div', { class: 'row' }, h('b', { class: 'grow' }, t.title),
      t.running ? (!form && h('button', { class: 'small', onclick: act(() => call('stop_task')) }, 'Stop'))
        : h('button', { class: 'small', onclick: act(async () => { await call('dismiss_task'); await refresh(false) }) }, 'Close')),
    t.running && !form && h('progress', { max: t.total || null, value: t.total ? Math.min(t.done, t.total) : undefined, 'aria-label': t.title }),
    h('p', { class: t.error ? 'warn' : 'dim small' }, t.running ? t.line : end),
    form && t.running && t.done ? h('div', { class: 'row' }, h('button', { onclick: act(() => call('form_action', 'next')) }, 'Fill the page I am on now'),
      h('button', { class: 'go', onclick: act(() => call('form_action', 'done')) }, 'I am finished')) : null, lists].filter(Boolean))
  el.hidden = false
}

let polling = false
async function poll() {
  if (polling) return
  polling = true
  try {
    for (;;) {
      const before = JSON.stringify(S?.task)
      S = await call('state')
      if (JSON.stringify(S.task) !== before) drawTask()
      if (!S.task?.running) break
      await new Promise((r) => setTimeout(r, 700))
    }
  } finally { polling = false }
  const cvRead = S.task && !S.task.error && S.task.result === 'cv'
  if (cvRead) {
    await call('dismiss_task'); S.task = null
    if (S.step === 'ready') { view = 'settings'; settingsPage = 'cv' }
  }
  drawTask()
  // drawing again would empty what the person is typing: Settings and the setup steps are left alone, unless a CV was just read
  if (cvRead || (!dialog.open && S.step === 'ready' && view !== 'settings' && document.activeElement?.type !== 'search')) await draw()
}

async function draw() {
  app.removeAttribute('aria-busy')
  if (S.step === 'key') return keyStep()
  if (S.step === 'cv') { const f = await cvForm(refresh); return f ? setupPage('cv', f) : cvStep() }
  if (S.step === 'preferences') return setupPage('preferences', await preferencesForm(refresh))
  if (view === 'interviews') return interviewsView()
  if (view === 'settings') return settingsView()
  return jobsView()
}

async function refresh(redraw = true) {
  S = await call('state')
  drawTask()
  if (redraw) await draw()
  if (S.task?.running) poll()
}

if (window.pywebview?.api?.state) refresh()
else window.addEventListener('pywebviewready', () => refresh())
