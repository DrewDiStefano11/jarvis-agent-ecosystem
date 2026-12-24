import assert from 'node:assert/strict'
import { randomInt } from 'node:crypto'
import { chromium } from 'playwright'

// Run only against the isolated acceptance listener and its disposable database.
const frontend = 'http://127.0.0.1:5517'
const backend = 'http://127.0.0.1:8517'
const browser = await chromium.launch({
  channel: process.env.JARVIS_BROWSER_CHANNEL || undefined,
})
try {
  const page = await browser.newPage()
  const taskCount = async () => {
    const result = await page.request.get(backend + '/api/tasks', { headers: { Origin: frontend } })
    assert.ok(result.ok(), 'Could not read isolated task records')
    return (await result.json()).data.length
  }
  const before = await taskCount()
  await page.goto(frontend)
  const composer = page.getByLabel('Describe your goal')
  await composer.waitFor()
  await page.getByRole('note').filter({ hasText: 'Isolated development preview' }).waitFor()
  const first = ['Amber', 'Cedar', 'Copper', 'Jade', 'Maple', 'Silver', 'Violet']
  const second = ['Beacon', 'Compass', 'Harbor', 'Lantern', 'Orchard', 'Sparrow', 'Summit']
  const label = first[randomInt(first.length)] + ' ' + second[randomInt(second.length)]
  const prompts = [
    'Hello, JARVIS.',
    'What are you currently working on?',
    'What capabilities do you have?',
    'Which AI models are available to you?',
    'What is preventing you from developing autonomously?',
    'What should we work on next?',
    'For this conversation, my project nickname is ' + label + '.',
    'What exact project nickname did I give you? Reply with the nickname only.',
  ]
  let thread
  const results = []
  for (const text of prompts) {
    await composer.fill(text)
    const result = page.waitForResponse(
      response => response.url() === backend + '/api/conversations/turns'
        && response.request().method() === 'POST',
      { timeout: 95000 },
    )
    await page.getByRole('button', { name: 'Send message', exact: true }).click()
    await page.getByRole('status').filter({ hasText: 'Jarvis is preparing a local reply' }).waitFor()
    const response = await result
    assert.ok(response.ok(), await response.text())
    const view = (await response.json()).data
    thread ??= view.id
    assert.equal(view.id, thread)
    assert.equal(view.completedTurns, results.length + 1)
    const reply = view.turns.at(-1)
    assert.equal(reply.text, text)
    assert.ok(reply.reply.trim().length > 0)
    await page.getByRole('article', { name: 'Jarvis reply' }).nth(results.length).waitFor()
    results.push({ text, reply: reply.reply, model: reply.model })
    console.log(JSON.stringify(results.at(-1)))
  }
  const statusRequest = await page.request.get(backend + '/api/system/status', { headers: { Origin: frontend } })
  assert.ok(statusRequest.ok())
  const { data: status } = await statusRequest.json()
  assert.equal(status.autonomousWorker.activeExecutionCount, 0)
  assert.equal(status.autonomousWorker.enabled, false)
  assert.match(results[1].reply, /No native model work is currently executing/)
  assert.match(results[2].reply, /local Ollama/)
  assert.ok(results[3].reply.includes(results[3].model))
  assert.match(results[4].reply, /autonomous worker is disabled/)
  assert.ok(results.at(-1).reply.toLowerCase().includes(label.toLowerCase()), 'The local model lost the previous turn')
  await page.reload()
  await page.getByRole('button', { name: /Hello, JARVIS\..*Conversation/ }).first().click()
  await page.getByRole('article', { name: 'Jarvis reply' }).last().waitFor()
  assert.equal(await page.getByRole('article', { name: 'Jarvis reply' }).count(), prompts.length)
  assert.equal(await taskCount(), before, 'Chat changed the task inventory')
  console.log(JSON.stringify({ thread, turns: results, taskCount: before }, null, 2))
} finally {
  await browser.close()
}
