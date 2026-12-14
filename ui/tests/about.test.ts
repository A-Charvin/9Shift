// About/version/credits definitions.
import { describe, expect, test } from 'bun:test'
import {
  APP_NAME,
  APP_VERSION,
  AUTHOR_NAME,
  AUTHOR_URL,
  PROJECT_REPO_URL,
} from '../src/workflow/about'

describe('about', () => {
  test('name and version are set and semver-shaped', () => {
    expect(APP_NAME).toBe('9Shift')
    expect(APP_VERSION).toMatch(/^\d+\.\d+\.\d+$/)
  })

  test('credits point at the author GitHub', () => {
    expect(AUTHOR_NAME).toBe('Anand Charvin G.')
    expect(AUTHOR_URL).toBe('https://github.com/A-Charvin')
    expect(PROJECT_REPO_URL).toBe('https://github.com/A-Charvin/9Shift')
  })
})
