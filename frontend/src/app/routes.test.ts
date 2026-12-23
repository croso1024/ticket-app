import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { matchRoutes, type RouteObject } from 'react-router'
import { expect, test } from 'vitest'

import { routes } from './routes'

function topLevelPaths(items: RouteObject[]): string[] {
  return items.flatMap(({ path, children = [] }) => {
    const segment = path?.split('/')[1]
    return [...(segment ? [segment] : []), ...topLevelPaths(children)]
  })
}

test('Gateway 對每個第一層路徑都回傳 index.html', () => {
  const config = readFileSync(join(process.cwd(), '../infra/gateway/nginx.conf'), 'utf8')
  const [, prefixes] = /location ~ \^\/\(([a-z|]+)\)\(\/\|\$\)/.exec(config) ?? []
  expect(prefixes?.split('|').sort()).toEqual([...new Set(topLevelPaths(routes))].sort())
})

test.each([
  ['/events/new', '/events/new'],
  ['/events/12', '/events/:eventId'],
  ['/events/12/manage', '/events/:eventId/manage'],
])('%s 對應到 %s', (path, expected) => {
  expect(matchRoutes(routes, path)?.at(-1)?.route.path).toBe(expected)
})
