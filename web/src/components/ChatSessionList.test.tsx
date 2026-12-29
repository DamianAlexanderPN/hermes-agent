// @vitest-environment jsdom

import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useSearchParams } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ChatSessionList } from './ChatSessionList'

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const { getSessions } = vi.hoisted(() => ({ getSessions: vi.fn() }))

vi.mock('@nous-research/ui/ui/components/button', () => ({
  Button: ({
    children,
    ghost,
    onClick,
    outlined,
    prefix,
    size,
    ...props
  }: React.ButtonHTMLAttributes<HTMLButtonElement> & { ghost?: boolean; outlined?: boolean; size?: string }) => {
    void ghost
    void outlined
    void prefix
    void size
    return (
      <button type="button" onClick={onClick} {...props}>
        {children}
      </button>
    )
  }
}))

vi.mock('@nous-research/ui/ui/components/list-item', () => ({
  ListItem: ({ children, onClick, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button type="button" onClick={onClick} {...props}>
      {children}
    </button>
  )
}))

vi.mock('@nous-research/ui/ui/components/spinner', () => ({
  Spinner: () => <span>Loading</span>
}))

vi.mock('@/i18n', () => ({
  useI18n: () => ({
    t: {
      common: { loading: 'Loading', refresh: 'Refresh', retry: 'Retry' },
      sessions: {
        newChat: 'New chat',
        noSessions: 'No sessions',
        title: 'Sessions',
        untitledSession: 'Untitled session',
        allProfiles: 'All profiles',
        currentProfileSessions: 'This profile',
        clusterSessions: '{count} sessions',
        expandCluster: 'Expand cluster',
        collapseCluster: 'Collapse cluster',
        pauseSession: 'Pause',
        resumeSession: 'Resume',
        sessionRunning: 'Running',
        sessionPaused: 'Paused'
      }
    }
  })
}))

vi.mock('@/lib/api', () => ({ api: { getSessions } }))

const runControl = vi.hoisted(() => ({
  pauseSession: vi.fn(async () => ({ ok: true })),
  resumeSession: vi.fn(async () => ({ ok: true }))
}))

vi.mock('@/lib/session-run-control', () => runControl)

const profileScope = vi.hoisted(() => ({
  currentProfile: 'default',
  profiles: [] as string[],
  setProfile: vi.fn()
}))

vi.mock('@/contexts/useProfileScope', () => ({
  useProfileScope: () => profileScope
}))

vi.mock('@/lib/utils', () => ({
  cn: (...classes: Array<string | false | null | undefined>) => classes.filter(Boolean).join(' '),
  timeAgo: () => 'just now'
}))

function session(id: string, title: string) {
  return {
    id,
    source: 'cli',
    model: null,
    title,
    started_at: 0,
    ended_at: null,
    last_active: 0,
    is_active: false,
    message_count: 0,
    tool_call_count: 0,
    input_tokens: 0,
    output_tokens: 0,
    preview: null
  }
}

function response(id: string, title: string) {
  return { sessions: [session(id, title)], total: 1, limit: 30, offset: 0 }
}

describe('ChatSessionList', () => {
  let container: HTMLDivElement
  let root: Root

  beforeEach(() => {
    vi.useFakeTimers()
    getSessions.mockReset()
    profileScope.profiles = []
    profileScope.setProfile.mockReset()
    runControl.pauseSession.mockClear()
    runControl.resumeSession.mockClear()
    window.localStorage?.clear()
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: 'visible'
    })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    vi.useRealTimers()
  })

  it('renders sessions returned by an automatic refresh', async () => {
    getSessions
      .mockResolvedValueOnce(response('first', 'First session'))
      .mockResolvedValueOnce(response('second', 'Newly created session'))

    await act(async () => {
      root.render(
        <MemoryRouter>
          <ChatSessionList activeSessionId={null} />
        </MemoryRouter>
      )
    })

    expect(container.textContent).toContain('First session')
    expect(getSessions).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000)
    })

    expect(getSessions).toHaveBeenCalledTimes(2)
    expect(container.textContent).toContain('Newly created session')
  })

  it('refreshes immediately when the tab becomes visible', async () => {
    getSessions
      .mockResolvedValueOnce(response('first', 'First session'))
      .mockResolvedValueOnce(response('second', 'Newly created session'))

    await act(async () => {
      root.render(
        <MemoryRouter>
          <ChatSessionList activeSessionId={null} />
        </MemoryRouter>
      )
    })

    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: 'visible'
    })
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'))
    })

    expect(getSessions).toHaveBeenCalledTimes(2)
    expect(container.textContent).toContain('Newly created session')
  })

  it('waits for the Chat tab to become active before loading or polling', async () => {
    getSessions
      .mockResolvedValueOnce(response('first', 'First session'))
      .mockResolvedValueOnce(response('second', 'Newly created session'))

    await act(async () => {
      root.render(
        <MemoryRouter>
          <ChatSessionList activeSessionId={null} isActive={false} />
        </MemoryRouter>
      )
    })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000)
    })
    expect(getSessions).not.toHaveBeenCalled()

    await act(async () => {
      root.render(
        <MemoryRouter>
          <ChatSessionList activeSessionId={null} isActive />
        </MemoryRouter>
      )
    })

    expect(getSessions).toHaveBeenCalledTimes(1)
    expect(container.textContent).toContain('First session')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000)
    })

    expect(getSessions).toHaveBeenCalledTimes(2)
    expect(container.textContent).toContain('Newly created session')
  })

  it('lists every profile and badges rows when All profiles is selected', async () => {
    profileScope.profiles = ['default', 'tim']
    getSessions.mockResolvedValue({
      sessions: [
        {
          ...session('tim-1', 'Tim work'),
          profile: 'tim',
          last_active: 2
        },
        {
          ...session('default-1', 'Default work'),
          profile: 'default',
          last_active: 1
        }
      ],
      total: 2,
      limit: 30,
      offset: 0
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <ChatSessionList activeSessionId={null} />
        </MemoryRouter>
      )
    })

    expect(getSessions).toHaveBeenCalledWith(30, 0, 'all', 'recent')
    expect(container.textContent).toContain('All profiles')
    expect(container.textContent).toContain('tim')
    expect(container.textContent).toContain('Tim work')
  })

  it('groups clustered sessions and expands them on click', async () => {
    getSessions.mockResolvedValue({
      sessions: [
        {
          ...session('finish', 'VPIM PR #591 Finish'),
          cluster_key: 'pr:591',
          cluster_title: 'PR #591',
          profile: 'tim'
        },
        {
          ...session('review', 'VPIM PR #591 Dev-Review'),
          cluster_key: 'pr:591',
          cluster_title: 'PR #591',
          profile: 'devin'
        }
      ],
      total: 2,
      limit: 30,
      offset: 0
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <ChatSessionList activeSessionId={null} />
        </MemoryRouter>
      )
    })

    expect(container.textContent).toContain('PR #591')
    expect(container.textContent).not.toContain('VPIM PR #591 Finish')

    const cluster = Array.from(container.querySelectorAll('button')).find((button) =>
      button.textContent?.includes('PR #591')
    )
    expect(cluster).toBeTruthy()
    await act(async () => {
      cluster?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(container.textContent).toContain('VPIM PR #591 Finish')
    expect(container.textContent).toContain('VPIM PR #591 Dev-Review')
  })

  it('switches profile when a foreign-profile session is picked', async () => {
    profileScope.profiles = ['default', 'tim']
    getSessions.mockResolvedValue({
      sessions: [{ ...session('tim-1', 'Tim work'), profile: 'tim' }],
      total: 1,
      limit: 30,
      offset: 0
    })

    function SearchProbe() {
      const [params] = useSearchParams()
      return <div data-testid="search">{params.toString()}</div>
    }

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/chat']}>
          <ChatSessionList activeSessionId={null} profile="" />
          <SearchProbe />
        </MemoryRouter>
      )
    })

    const row = Array.from(container.querySelectorAll('button')).find((button) =>
      button.textContent?.includes('Tim work')
    )
    await act(async () => {
      row?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    const search = container.querySelector('[data-testid="search"]')?.textContent ?? ''
    expect(search).toContain('profile=tim')
    expect(search).toContain('resume=tim-1')
  })

  it('keeps the resume target after a cross-profile pick', async () => {
    profileScope.profiles = ['default', 'tim']
    getSessions.mockResolvedValue({
      sessions: [{ ...session('tim-1', 'Tim work'), profile: 'tim' }],
      total: 1,
      limit: 30,
      offset: 0
    })

    function SearchProbe() {
      const [params] = useSearchParams()
      return <div data-testid="search">{params.toString()}</div>
    }

    function Harness() {
      const [profile, setProfile] = useState('')
      profileScope.setProfile.mockImplementation((name: string) => setProfile(name))
      return (
        <>
          <ChatSessionList activeSessionId={null} profile={profile} />
          <SearchProbe />
        </>
      )
    }
    // mockImplementation is assigned during Harness render so the click can
    // update the same mounted list the way ChatPage does after setProfile.

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/chat']}>
          <Harness />
        </MemoryRouter>
      )
    })

    const row = Array.from(container.querySelectorAll('button')).find((button) =>
      button.textContent?.includes('Tim work')
    )
    await act(async () => {
      row?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(container.querySelector('[data-testid="search"]')?.textContent).toContain('resume=tim-1')
  })

  it('shows a running dot on the cluster header and pauses without navigating', async () => {
    getSessions.mockResolvedValue({
      sessions: [
        {
          ...session('finish', 'VPIM PR #591 Finish'),
          cluster_key: 'pr:591',
          cluster_title: 'PR #591',
          profile: 'tim',
          run_state: 'running'
        },
        {
          ...session('review', 'VPIM PR #591 Dev-Review'),
          cluster_key: 'pr:591',
          cluster_title: 'PR #591',
          profile: 'devin',
          run_state: 'idle'
        }
      ],
      total: 2,
      limit: 30,
      offset: 0
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <ChatSessionList activeSessionId={null} />
        </MemoryRouter>
      )
    })

    expect(container.querySelector('[aria-label="Running"]')).toBeTruthy()

    const cluster = Array.from(container.querySelectorAll('button')).find((button) =>
      button.textContent?.includes('PR #591')
    )
    await act(async () => {
      cluster?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })

    const pause = container.querySelector('[aria-label="Pause"]') as HTMLButtonElement | null
    expect(pause).toBeTruthy()
    await act(async () => {
      pause?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(runControl.pauseSession).toHaveBeenCalledWith('finish', 'tim')
  })
})
