import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { I18nProvider } from '../src/i18n/I18nContext'

vi.mock('../src/chat/mock-mode', () => ({ mockChatEnabled: true }))

it('requires a workspace code, retains it on reload, and resets chat when switching', async () => {
  vi.stubEnv('VITE_WORKSPACE_PREVIEW', 'true')
  const key = 'policy-ai.workspace-code'
  window.sessionStorage.removeItem(key)
  try {
    const { default: App } = await import('../src/App')
    const user = userEvent.setup()
    const app = () => <I18nProvider><App /></I18nProvider>
    const initial = render(app())
    await user.click(screen.getByRole('button', { name: '中文' }))
    await user.click(screen.getByRole('button', { name: '进入' }))
    expect(screen.getByRole('alert')).toHaveTextContent('请输入工作区代码')

    await user.type(screen.getByLabelText('工作区代码'), ' test1 ')
    await user.click(screen.getByRole('button', { name: '进入' }))
    await user.click(screen.getByRole('button', { name: '使用此代码' }))
    expect(screen.getByText('工作区代码 · test1')).toBeVisible()
    expect(window.sessionStorage.getItem(key)).toBe('test1')

    initial.unmount()
    render(app())
    expect(screen.getByText('工作区代码 · test1')).toBeVisible()
    const chatInput = screen.getByRole('textbox')
    await user.type(chatInput, 'first workspace draft')
    await user.click(screen.getByRole('button', { name: '切换工作区' }))
    const workspaceInput = screen.getByLabelText('工作区代码')
    expect(workspaceInput).toHaveValue('test1')
    await user.click(screen.getByRole('button', { name: '取消' }))
    expect(chatInput).toHaveValue('first workspace draft')

    await user.click(screen.getByRole('button', { name: '切换工作区' }))
    const newWorkspaceInput = screen.getByLabelText('工作区代码')
    await user.clear(newWorkspaceInput)
    await user.type(newWorkspaceInput, 'test2')
    await user.click(screen.getByRole('button', { name: '新建工作区' }))
    expect(screen.getByRole('heading', { name: '确认新工作区代码' })).toBeVisible()
    await user.click(screen.getByRole('button', { name: '返回修改' }))
    expect(screen.getByLabelText('工作区代码')).toHaveValue('test2')
    expect(window.sessionStorage.getItem(key)).toBe('test1')
    await user.click(screen.getByRole('button', { name: '新建工作区' }))
    await user.click(screen.getByRole('button', { name: '使用此代码' }))
    expect(screen.getByText('工作区代码 · test2')).toBeVisible()
    expect(screen.getByRole('textbox')).toHaveValue('')
    expect(window.sessionStorage.getItem(key)).toBe('test2')
  } finally {
    window.sessionStorage.removeItem(key)
    vi.unstubAllEnvs()
  }
})
