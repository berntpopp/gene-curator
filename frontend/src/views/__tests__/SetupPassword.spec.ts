import { describe, expect, it, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createVuetify } from 'vuetify'
import * as components from 'vuetify/components'
import * as directives from 'vuetify/directives'
import SetupPassword from '../SetupPassword.vue'

const mockPost = vi.fn()
const mockQuery: Record<string, string> = { token: 'valid-setup-token-123456' }

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: mockQuery })
}))

vi.mock('@/api/client', () => ({
  default: { post: (...args: unknown[]) => mockPost(...args) }
}))

const vuetify = createVuetify({ components, directives })

function mountView() {
  return mount(SetupPassword, {
    global: {
      plugins: [vuetify],
      stubs: { RouterLink: true }
    }
  })
}

describe('SetupPassword.vue', () => {
  beforeEach(() => {
    mockPost.mockReset()
    mockQuery.token = 'valid-setup-token-123456'
  })

  it('shows missing token error when query token is absent', () => {
    mockQuery.token = ''
    const wrapper = mountView()
    expect(wrapper.find('[data-test="setup-missing-token"]').exists()).toBe(true)
  })

  it('submits token and new password and shows success link', async () => {
    mockPost.mockResolvedValueOnce({ data: { message: 'Password set successfully' } })
    const wrapper = mountView()

    await wrapper.find('[data-test="setup-password"] input').setValue('StrongPass!2026')
    await wrapper.find('[data-test="setup-confirm"] input').setValue('StrongPass!2026')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(mockPost).toHaveBeenCalledWith('/auth/setup-password', {
      token: 'valid-setup-token-123456',
      new_password: 'StrongPass!2026'
    })
    expect(wrapper.find('[data-test="setup-success"]').exists()).toBe(true)
  })

  it('displays API error when setup link is invalid or expired', async () => {
    mockPost.mockRejectedValueOnce({
      response: { data: { detail: 'Invalid or expired password setup token' } }
    })
    const wrapper = mountView()

    await wrapper.find('[data-test="setup-password"] input').setValue('StrongPass!2026')
    await wrapper.find('[data-test="setup-confirm"] input').setValue('StrongPass!2026')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[data-test="setup-error"]').text()).toContain(
      'Invalid or expired password setup token'
    )
  })

  it('validates minimum length and password confirmation match before posting', async () => {
    const wrapper = mountView()
    await wrapper.find('[data-test="setup-password"] input').setValue('short')
    await wrapper.find('[data-test="setup-confirm"] input').setValue('short')
    await wrapper.find('form').trigger('submit')
    expect(wrapper.find('[data-test="setup-error"]').text()).toContain('at least 8 characters')

    await wrapper.find('[data-test="setup-password"] input').setValue('StrongPass!2026')
    await wrapper.find('[data-test="setup-confirm"] input').setValue('DifferentPass!2026')
    await wrapper.find('form').trigger('submit')
    expect(wrapper.find('[data-test="setup-error"]').text()).toContain('do not match')
    expect(mockPost).not.toHaveBeenCalled()
  })
})
