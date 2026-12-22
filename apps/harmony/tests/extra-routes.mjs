// Exact upstream paths. Distinguish typed IDs without normalizing unrelated changes.
import {readFileSync} from 'node:fs'
import assert from 'node:assert/strict'

export const business = Array.from(readFileSync(new URL('../../web/src/features/business-pages.tsx',import.meta.url),'utf8')
  .matchAll(/name: '([^']+)', to: '([^']+)'/g),m=>m[2])
assert.equal(new Set(business).size,11)
export function canonical(k) {
  return k.replace(/(\/vendor\/bundles)\/\d+\.\d+\.\d+$/,'$1/{version}')
    .replace(/(\/(?:customer-prices\/customers|retail\/points))\/\d+$/,'$1/{party}')
    .replace(/(\/customer-prices\/tiers)\/\d+\//,'$1/{tier}/')
    .replace(/(\/items)\/\d+$/,'$1/{product}')
    .replace(/\/\d+/g,k.includes('/members/')?'/{account}':'/{ref}')
}
