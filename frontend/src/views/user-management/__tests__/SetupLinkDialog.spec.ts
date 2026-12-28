import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import SetupLinkDialog from '../SetupLinkDialog.vue'
import { usersApi } from '@/api/users'

const showSnackbar = vi.hoisted(() => vi.fn())
vi.mock('@/composables/useNotifications', () => ({ showSnackbar }))
vi.mock('@/api/users', () => ({ usersApi: { issueSetupLink: vi.fn() } }))
const issue = vi.mocked(usersApi.issueSetupLink)

const URL = 'https://curator.test/setup-password?token=abc'
const user = { id: 'u1', name: 'Test User' } as never
let wrapper: VueWrapper

const button = (text: string) =>
  [...document.querySelectorAll('button')].find(b => b.textContent?.trim() === text)
const shownLink = () => document.querySelector<HTMLInputElement>('input')?.value

async function click(text: string) {
  button(text)!.click()
  await flushPromises()
}

describe('SetupLinkDialog', () => {
  const writeText = vi.fn()

  beforeEach(async () => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    issue.mockResolvedValue({ setup_url: URL, expires_at: '2026-01-08T00:00:00Z' })
    wrapper = mount(SetupLinkDialog, {
      attachTo: document.body,
      props: { user, modelValue: true }
    })
    await flushPromises()
  })
  afterEach(() => wrapper.unmount())

  it('creates a link only on request, copies it and forgets it on close', async () => {
    expect(issue).not.toHaveBeenCalled()
    await click('Create link')
    expect(issue).toHaveBeenCalledWith('u1')
    expect(shownLink()).toBe(URL)
    expect(button('Create link')).toBeUndefined()

    await click('Copy link')
    expect(writeText).toHaveBeenCalledWith(URL)
    expect(showSnackbar).toHaveBeenCalledWith('Setup link copied', 'success')

    await click('Done')
    expect(wrapper.emitted('update:modelValue')).toEqual([[false]])
    await wrapper.setProps({ modelValue: false })
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(shownLink()).toBeUndefined()
  })

  it('says so when copying fails', async () => {
    writeText.mockRejectedValueOnce(new Error('denied'))
    await click('Create link')
    await click('Copy link')
    expect(showSnackbar).toHaveBeenCalledWith(expect.stringContaining('manually'), 'error')
  })

  it('shows no link when the request fails', async () => {
    issue.mockRejectedValueOnce(new Error('no'))
    await click('Create link')
    expect(shownLink()).toBeUndefined()
    expect(button('Create link')).toBeDefined()
  })
})
