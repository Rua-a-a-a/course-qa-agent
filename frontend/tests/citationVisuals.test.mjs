import test from 'node:test'
import assert from 'node:assert/strict'
import { selectCitationVisuals } from '../src/utils/citationVisuals.js'
import { fetchCitationImage } from '../src/api/sessions.js'
import api from '../src/api/client.js'

const visual = (id, path = `visual_assets/${id}.png`) => ({
  chunk_type: 'visual_asset', chunk_id: id, image_path: path, printed_pages: [4],
})

test('select cited images, not body text; deduplicate in citation order and cap at three', () => {
  const citations = [{chunk_type: 'body_text', image_path: 'fake.png'}, visual('a'),
    visual('duplicate', 'visual_assets/a.png'), visual('b'), visual('c'), visual('d')]
  const selected = selectCitationVisuals(citations)
  assert.deepEqual(selected.map(x => x.citationIndex), [1,3,4])
  assert.deepEqual(selected[0].citation.printed_pages, [4])
})

test('legacy, missing, blank or malformed visual citations are not displayed', () => {
  assert.deepEqual(selectCitationVisuals(null), [])
  assert.deepEqual(selectCitationVisuals([null, {}, visual(''), visual('a', '')]), [])
})

test('image fetch uses persisted IDs, bearer authorization, blob and abort signal', async () => {
  globalThis.window = {localStorage: {getItem: () => 'test-token'}}
  const old = api.defaults.adapter
  const controller = new AbortController()
  const blob = new Blob(['png'], {type: 'image/png'})
  api.defaults.adapter = async config => {
    assert.equal(config.url, '/sessions/session%201/messages/42/visuals/2')
    assert.equal(config.headers.get('Authorization'), 'Bearer test-token')
    assert.equal(config.responseType, 'blob')
    assert.equal(config.signal, controller.signal)
    return {data: blob, status: 200, statusText: 'OK', headers: {}, config}
  }
  try {
    assert.equal(await fetchCitationImage('session 1', 42, 2, controller.signal), blob)
  } finally {
    api.defaults.adapter = old
    delete globalThis.window
  }
})
