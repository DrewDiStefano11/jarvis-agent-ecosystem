import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { resolve } from 'node:path'
import { setTimeout as pause } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const web = fileURLToPath(new URL('../', import.meta.url))
const api = resolve(web, '../api')
const work = await mkdtemp(resolve(web, '../../.local/home-documents-'))
async function freePort() {
  const server = createServer()
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const { port } = server.address()
  await new Promise(resolve => server.close(resolve))
  return port
}

const frontendPort = await freePort()
const backendPort = await freePort()
const frontend = `http://127.0.0.1:${frontendPort}`
const backend = `http://127.0.0.1:${backendPort}`
const requests = []
const modelName = 'fixture:local'
const fixture = createServer(async (request, response) => {
  response.setHeader('Content-Type', 'application/json')
  if (request.url === '/api/tags') {
    response.end(JSON.stringify({ models: [{ name: modelName, digest: 'a'.repeat(64) }] }))
    return
  }
  let raw = ''
  for await (const chunk of request) raw += chunk
  const { messages, tools } = JSON.parse(raw)
  assert.equal(request.url, '/api/chat')
  assert.equal(tools, undefined)
  const payload = JSON.parse(messages.at(-1).content)
  requests.push(payload)
  if (payload.question === 'Cancel this local answer') return
  response.end(JSON.stringify({
    model: modelName, done: true, done_reason: 'stop',
    message: { role: 'assistant', content: JSON.stringify({
      blocks: [{ text: 'Fixture answer from the supplied documents.', citations: payload.sources.length > 1 ? [1, 2] : [1] }],
    }) },
  }))
})

function launch(program, args, cwd, env) {
  return spawn(program, args, { cwd, env: { ...process.env, ...env }, stdio: 'inherit' })
}

async function ready(url, child) {
  for (let attempt = 0; attempt < 200 && child.exitCode === null; attempt++) {
    if (await fetch(url).then(response => response.ok).catch(() => false)) return
    await pause(150)
  }
  throw new Error(`Could not start ${url}`)
}

async function stop(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return
  const exited = once(child, 'exit')
  child.kill()
  await exited
}

let browser, server, dashboard
try {
  fixture.listen(0, '127.0.0.1')
  await once(fixture, 'listening')
  const env = {
    JARVIS_DATABASE_URL: `sqlite:///${resolve(work, 'acceptance.db').replaceAll('\\', '/')}`,
    JARVIS_DATA_DIRECTORY: work, JARVIS_AUTO_MIGRATE: 'true',
    WEB_ORIGIN: frontend, JARVIS_MODEL_EXECUTION_MODE: 'local_only',
    JARVIS_MODEL_OLLAMA_ENABLED: 'true', JARVIS_MODEL_OLLAMA_MODEL: modelName,
    JARVIS_MODEL_OLLAMA_BASE_URL: `http://127.0.0.1:${fixture.address().port}`,
    JARVIS_MODEL_ALLOW_REMOTE: 'false', JARVIS_MODEL_VERIFIED_CLOUD_ENABLED: 'false',
    JARVIS_AUTONOMOUS_WORKER_ENABLED: 'false', JARVIS_TOOL_EXECUTION_ENABLED: 'false',
    // Cancellation quarantines the occupied native slot. A second bounded
    // fixture slot lets the next request prove conversation cleanup.
    JARVIS_MODEL_INFERENCE_MAX_CONCURRENCY: '2',
  }
  const startApi = () => launch(process.env.JARVIS_PYTHON ?? resolve(api, '.venv/bin/python'),
    ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(backendPort)], api, env)
  server = startApi()
  dashboard = launch(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1',
    '--port', String(frontendPort), '--strictPort'], web, {
    VITE_API_BASE_URL: backend, VITE_WS_URL: `ws://127.0.0.1:${backendPort}/ws/events`,
  })
  await Promise.all([ready(backend + '/api/health', server), ready(frontend, dashboard)])
  browser = await chromium.launch({ executablePath: process.env.JARVIS_CHROMIUM })
  const page = await browser.newPage({ viewport: { width: 1100, height: 900 }, reducedMotion: 'reduce' })
  page.setDefaultTimeout(75_000)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto(frontend)
  const composer = page.getByLabel('Describe your goal')
  const sandbox = page.locator('#goal-form')
  await composer.waitFor()
  await sandbox.locator('input[type=file][multiple]').setInputFiles([
    { name: 'field-notes.md', mimeType: 'text/markdown', buffer: Buffer.from('# Findings\nThe survey started in June.') },
    { name: 'totals.csv', mimeType: 'text/csv', buffer: Buffer.from('Item,Count\nBicycles,12') },
  ])
  const attachments = page.getByRole('list', { name: 'Attachments' })
  await attachments.getByText('field-notes.md · MD · Ready', { exact: true }).waitFor()
  await attachments.getByText('totals.csv · CSV · Ready', { exact: true }).waitFor()

  const interruptedUpload = '**/api/documents?name=interrupted.txt'
  let interrupt = true
  await page.route(interruptedUpload, route => {
    if (!interrupt || route.request().method() !== 'POST') return route.continue()
    interrupt = false
    return route.abort()
  })
  await sandbox.locator('input[type=file][multiple]').setInputFiles({
    name: 'interrupted.txt', mimeType: 'text/plain', buffer: Buffer.from('Synthetic upload retry.'),
  })
  await attachments.getByText('interrupted.txt · Upload failed', { exact: true }).waitFor()
  const processed = () => page.waitForResponse(response =>
    response.url().startsWith(backend + '/api/documents/') && response.url().endsWith('/process')
      && response.request().method() === 'POST')
  const [retried] = await Promise.all([processed(), attachments.getByRole('button', { name: 'Retry upload' }).click()])
  let retriedDocument = (await retried.json()).data
  assert.equal(retriedDocument.name, 'interrupted.txt')
  if (retriedDocument.status === 'failed' && retriedDocument.issue?.includes('time limit')) {
    const [processedAgain] = await Promise.all([
      processed(), attachments.getByRole('button', { name: 'Retry processing' }).click(),
    ])
    retriedDocument = (await processedAgain.json()).data
  }
  assert.equal(retriedDocument.status, 'ready', retriedDocument.issue)
  await attachments.getByText('interrupted.txt · TXT · Ready', { exact: true }).waitFor()
  await attachments.getByRole('button', { name: 'Remove interrupted.txt' }).click()

  const dataTransfer = await page.evaluateHandle(() => {
    const transfer = new DataTransfer()
    transfer.items.add(new File(['{broken data'], 'broken.json', { type: 'application/json' }))
    return transfer
  })
  await sandbox.dispatchEvent('drop', { dataTransfer })
  await attachments.getByText('broken.json · JSON · Processing failed', { exact: true }).waitFor()
  await attachments.getByRole('button', { name: 'Retry processing' }).click()
  await attachments.getByText('broken.json · JSON · Processing failed', { exact: true }).waitFor()
  await attachments.getByRole('button', { name: 'Remove broken.json' }).click()

  async function ask(question) {
    await composer.fill(question)
    const [reply] = await Promise.all([
      page.waitForResponse(response => response.url() === backend + '/api/conversations/turns'
        && response.request().method() === 'POST'),
      page.getByRole('button', { name: 'Send message', exact: true }).click(),
    ])
    assert.ok(reply.ok(), await reply.text())
    return (await reply.json()).data
  }

  await page.getByRole('button', { name: 'Choose from Library' }).click()
  await page.getByRole('button', { name: 'Attach field-notes.md' }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Attach field-notes.md' }).isDisabled(), true)
  await page.getByRole('button', { name: 'Choose from Library' }).click()
  const thread = await ask('Compare the field notes and totals')
  await page.getByRole('link', { name: 'field-notes.md · Findings' }).waitFor()
  await page.getByRole('link', { name: /totals\.csv/ }).waitFor()
  assert.deepEqual(new Set(requests[0].sources.map(source => source.file)), new Set(['field-notes.md', 'totals.csv']))
  assert.equal((await ask('When did it start?')).completedTurns, 2)
  assert.equal(requests.at(-1).previousQuestion, 'Compare the field notes and totals')

  await composer.fill('Cancel this local answer')
  await page.getByRole('button', { name: 'Send message', exact: true }).click()
  for (let i = 0; i < 100 && requests.at(-1)?.question !== 'Cancel this local answer'; i++) await pause(100)
  assert.equal(requests.at(-1)?.question, 'Cancel this local answer')
  await page.getByRole('button', { name: 'Cancel document answer' }).click()
  await page.getByRole('alert').filter({ hasText: 'document request was cancelled' }).waitFor()
  assert.equal((await ask('Which items were counted?')).completedTurns, 3)

  async function reopen() {
    await page.reload()
    const entry = page.getByRole('button', { name: /Compare the field notes and totals.*Conversation/ })
    if (!(await entry.isVisible()) && await page.getByRole('button', { name: /Threads/ }).isVisible()) {
      await page.getByRole('button', { name: /Threads/ }).click()
    }
    await entry.click()
    await attachments.getByText('field-notes.md · MD · Ready', { exact: true }).waitFor()
  }

  await reopen()
  await stop(server)
  server = startApi()
  await ready(backend + '/api/health', server)
  await reopen()
  await page.setViewportSize({ width: 390, height: 844 })
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
  await page.getByRole('link', { name: 'field-notes.md · Findings' }).first().click()
  await page.getByRole('complementary', { name: 'Document preview' })
    .getByText(/The survey started in June/).waitFor()
  await page.goto(frontend)
  await page.setViewportSize({ width: 1100, height: 900 })
  await reopen()
  const deleted = thread.documents.find(document => document.name === 'totals.csv')
  assert.equal((await page.request.delete(backend + '/api/documents/' + deleted.id, { headers: { Origin: frontend } })).status(), 204)
  await reopen()
  assert.equal(await attachments.getByText(/totals\.csv/).count(), 0)
  await page.getByText(/reply is unavailable because its document sources/).first().waitFor()
  assert.equal((await ask('Summarize the remaining file')).completedTurns, 4)
  assert.deepEqual(requests.at(-1).sources.map(source => source.file), ['field-notes.md'])
  assert.deepEqual(errors, [])
  console.log('Home document Chromium acceptance passed with disposable SQLite and intercepted loopback Ollama.')
} finally {
  await browser?.close()
  await Promise.all([stop(server), stop(dashboard)])
  fixture.closeAllConnections()
  fixture.close()
  await rm(work, { force: true, recursive: true })
}
