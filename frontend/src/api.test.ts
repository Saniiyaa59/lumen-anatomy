import { afterEach, expect, it, vi } from 'vitest'
import { nextPart } from './api.ts'

afterEach(() => vi.unstubAllGlobals())

it('asks again for a part while the backend says it is still being built', async () => {
  const replies = [{ part: null, pending: true }, { part: null, pending: true }, { part: { id: 'p1' }, pending: false }]
  const fetch = vi.fn(async (_url: string, _init: RequestInit) => new Response(JSON.stringify(replies.shift())))
  vi.stubGlobal('fetch', fetch)
  expect(await nextPart('s', 2)).toMatchObject({ part: { id: 'p1' } })
  expect(fetch).toHaveBeenCalledTimes(3)
  expect(JSON.parse(fetch.mock.calls[2][1].body as string)).toEqual({ have: 2, poll: true })
})
