import { act, render, screen } from '@testing-library/react'
import { Provider } from 'react-redux'
import { MemoryRouter } from 'react-router-dom'
import { makeStore } from '../../app/store'
import { statusChanged } from '../../features/call/slice'
import CallControls, { WAKE_HINT, WAKE_HINT_AFTER_MS } from './CallControls'

vi.mock('../../features/call/CallProvider', () => ({
    useCall: () => ({ client: null, start: vi.fn(), end: vi.fn(), setMuted: vi.fn() }),
}))

function renderControls() {
    const store = makeStore()
    render(
        <Provider store={store}>
            <MemoryRouter>
                <CallControls backTo="/agent/u1" />
            </MemoryRouter>
        </Provider>,
    )
    return store
}

describe('waking-up hint', () => {
    beforeEach(() => vi.useFakeTimers())
    afterEach(() => vi.useRealTimers())

    test('appears only after the agent has kept the caller waiting for a while', () => {
        const store = renderControls()
        act(() => void store.dispatch(statusChanged('waiting_for_agent')))
        expect(screen.getByText('Waiting for the agent…')).toBeInTheDocument()
        act(() => void vi.advanceTimersByTime(WAKE_HINT_AFTER_MS - 1))
        expect(screen.queryByText(WAKE_HINT)).not.toBeInTheDocument()
        act(() => void vi.advanceTimersByTime(1))
        expect(screen.getByText(WAKE_HINT)).toBeInTheDocument()
    })

    test('goes away as soon as the agent joins', () => {
        const store = renderControls()
        act(() => void store.dispatch(statusChanged('waiting_for_agent')))
        act(() => void vi.advanceTimersByTime(WAKE_HINT_AFTER_MS))
        act(() => void store.dispatch(statusChanged('connected')))
        expect(screen.queryByText(WAKE_HINT)).not.toBeInTheDocument()
        expect(screen.getByText('Connected')).toBeInTheDocument()
    })

    test('never shows while connecting or on a call', () => {
        const store = renderControls()
        act(() => void store.dispatch(statusChanged('connecting')))
        act(() => void vi.advanceTimersByTime(WAKE_HINT_AFTER_MS * 3))
        expect(screen.queryByText(WAKE_HINT)).not.toBeInTheDocument()
    })
})
